"""Verification pipeline: decrypt artifacts -> document + face -> liveness result -> fraud checks
-> decision -> auto-approve gate -> persist."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import date

from sqlalchemy import or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Artifact, Tenant, VerificationSession, utcnow
from ..mrz import MRZResult
from . import audit, events, lifecycle, vault
from .autoapprove import auto_approve_enabled
from .decision import Decision, DecisionInput, decide
from .doc_checks import country_checks, document_fingerprint, mrz_logic_checks, pinfl_checks
from ..api.schemas import BACK_REQUIRED
from .document import analyze_document, front_matches_mrz
from .face import FaceResult, get_face_engine
from .images import to_bgr
from .liveness import bound_status
from .storage import LocalStorage

log = logging.getLogger("veriq.pipeline")


def _read(images: dict[str, bytes], declared_type: str | None) -> tuple[MRZResult | None, FaceResult, bool | None]:
    """The slow, CPU-bound part: OCR the document and compare faces. Runs in a thread.

    Returns (mrz, face, sides_match). sides_match is None for single-sided documents, else
    whether the front shows the number or PINFL from the MRZ (audit V1).
    """
    settings = get_settings()
    bgr = {k: to_bgr(v) for k, v in images.items()}
    two_sided = declared_type in BACK_REQUIRED
    # A passport carries photo and MRZ on one page: never take the MRZ from another image.
    doc_imgs = [bgr[k] for k in (("document_back", "document_front") if two_sided else ("document_front",)) if k in bgr]
    doc = analyze_document(doc_imgs)
    sides = front_matches_mrz(bgr["document_front"], doc.mrz) if two_sided and doc.mrz else None
    face = get_face_engine(settings.models_dir).compare(bgr["document_front"], bgr["selfie"])
    return doc.mrz, face, sides


def _liveness_status(s: VerificationSession, selfie_sha256: str | None) -> tuple[str, dict]:
    """The result stored by POST /client/liveness, valid only for the selfie it produced.
    Without a provider: not_configured."""
    if get_settings().liveness_provider == "none":
        return "not_configured", {}
    result = (s.liveness_state or {}).get("result") or {}
    return bound_status(s.liveness_state, selfie_sha256), result


async def _fraud_reasons(db: AsyncSession, s: VerificationSession, m: MRZResult | None,
                         tenant_settings: dict | None = None) -> list[str]:
    if m is None:
        return []
    accepted = (tenant_settings or {}).get("accepted_countries")
    reasons = country_checks(m, accepted, s.document_type) + pinfl_checks(m) + mrz_logic_checks(m, date.today())
    fp = document_fingerprint(m, get_settings().api_key_pepper_bytes)
    s.doc_fingerprint = fp
    if fp:
        # The same document already approved for a different user of this tenant, in this mode.
        other = await db.scalar(
            select(VerificationSession.id).where(
                VerificationSession.tenant_id == s.tenant_id,
                VerificationSession.env == s.env,
                VerificationSession.doc_fingerprint == fp,
                VerificationSession.id != s.id,
                VerificationSession.status == "approved",
                # Without an external_ref we can't tell users apart: treat as a different user.
                true() if s.external_ref is None else or_(
                    VerificationSession.external_ref.is_(None),
                    VerificationSession.external_ref != s.external_ref,
                ),
            ).limit(1)
        )
        if other is not None:
            reasons.append("document_used_by_other_user")
    return reasons


async def process_session(db: AsyncSession, session_id: uuid.UUID) -> None:
    s = await db.get(VerificationSession, session_id)
    if s is None or s.status != "processing":
        return
    tenant = await db.get(Tenant, s.tenant_id)
    settings = get_settings()
    tenant_settings = tenant.settings or {}
    storage = LocalStorage(settings.storage_dir)
    arts = (
        await db.execute(select(Artifact).where(Artifact.session_id == s.id, Artifact.deleted_at.is_(None)))
    ).scalars()
    images: dict[str, bytes] = {}
    selfie_sha256 = None
    for a in arts:
        images[a.kind] = vault.open_(tenant, storage.get(a.storage_key), f"artifact:{a.id}")
        if a.kind == "selfie":
            selfie_sha256 = a.sha256

    m, face, sides_match = await asyncio.to_thread(_read, images, s.document_type)
    liveness, live_result = _liveness_status(s, selfie_sha256)
    fraud = await _fraud_reasons(db, s, m, tenant_settings)
    if sides_match is False:
        fraud.append("document_sides_mismatch")

    d = decide(
        DecisionInput(
            mrz_found=m is not None,
            mrz_valid=bool(m and m.valid),
            expiry_date=m.expiry_date if m else None,
            birth_date=m.birth_date if m else None,
            doc_face_found=face.doc_face_found,
            selfie_face_found=face.selfie_face_count > 0,
            selfie_face_count=face.selfie_face_count,
            face_score=face.score,
            liveness=liveness,
            phone_required=s.require_phone,
            phone_verified=s.phone_verified_at is not None,
            declared_type=s.document_type,
            mrz_document_type=m.document_type if m else None,
            fraud_reasons=fraud,
        ),
        today=date.today(),
        min_age=int(tenant_settings.get("min_age", 18)),
        match_threshold=float(tenant_settings.get("face_match_threshold", settings.face_match_threshold)),
        decline_threshold=float(tenant_settings.get("face_decline_threshold", settings.face_decline_threshold)),
    )
    if d.decision == "approved" and not auto_approve_enabled(tenant_settings, s.env):
        d = Decision("review", ["auto_approve_disabled"])

    # Compare-and-set: a duplicate job for the same session records nothing.
    if not await lifecycle.move(db, s, d.decision, decision=d.decision, reasons=d.reasons,
                                completed_at=utcnow() if d.decision != "review" else None):
        await db.rollback()
        return
    s.scores = {
        "face_match": round(face.score, 4) if face.score is not None else None,
        "selfie_faces": face.selfie_face_count,
        "liveness": liveness,
        "liveness_provider": live_result.get("provider", settings.liveness_provider),
        "liveness_reasons": live_result.get("reasons", []),
        "mrz_valid": bool(m and m.valid),
        "fraud_reasons": fraud,
    }
    s.result_enc = vault.seal_json(tenant, {"document": m.to_dict() if m else None}, f"result:{s.id}")
    await audit.record(
        db, actor="system", action="session.decided", tenant_id=s.tenant_id, target=str(s.id),
        data={"decision": d.decision, "reasons": d.reasons},
    )
    await events.emit(db, s, "verification.review_required" if d.decision == "review" else "verification.completed")
    await db.commit()
    log.info("session %s -> %s %s", s.id, d.decision, d.reasons)

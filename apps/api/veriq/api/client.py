"""End-user flow API, used by the hosted page / SDKs with the short-lived client token."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from sqlalchemy import or_, select, update

from ..models import Artifact, VerificationSession, as_utc, utcnow
from ..security import otp
from ..security.ratelimit import RateLimiter
from ..services import audit, events, jobs, lifecycle, vault
from ..services.images import ImageRejected, sanitize_image, to_bgr
from ..services.liveness import MAX_FRAMES, bound_status, get_liveness_provider
from ..services.sms import SmsError, get_sms_provider
from ..services.storage import LocalStorage
from .deps import DB, ClientCtx, SettingsDep, require_editable
from .schemas import BACK_REQUIRED, DocumentTypeIn, PhoneSend, PhoneVerify

router = APIRouter(prefix="/client", tags=["end-user flow"])
log = logging.getLogger("veriq.client")

OTP_TTL = timedelta(minutes=5)
OTP_RESEND_COOLDOWN = timedelta(seconds=60)
OTP_MAX_SENDS = 3
OTP_MAX_ATTEMPTS = 5
SANDBOX_OTP = "000000"
LIVENESS_TTL = timedelta(seconds=90)
LIVENESS_MAX_ATTEMPTS = 3
LIVENESS_FRAME_MAX = 2 * 1024 * 1024  # the page sends ~960 px JPEGs (~100 KB)
# Per-number limit across sessions (stops SMS pumping through many sessions).
phone_limiter = RateLimiter(limit=5, window_seconds=3600)
_decode_slots = asyncio.Semaphore(2)


async def _artifacts(db, s: VerificationSession) -> dict[str, Artifact]:  # noqa: ANN001
    rows = (
        await db.execute(select(Artifact).where(Artifact.session_id == s.id, Artifact.deleted_at.is_(None)))
    ).scalars()
    return {a.kind: a for a in rows}


async def _started(db, s: VerificationSession) -> None:  # noqa: ANN001
    """created -> in_progress on the first step. Never an unconditional write: a request that
    checked "editable" a moment ago must not reopen a session that was submitted meanwhile."""
    if s.status == "created":
        await lifecycle.move(db, s, "in_progress")


@router.get("/session")
async def get_state(ctx: ClientCtx, db: DB, settings: SettingsDep) -> dict:
    s = ctx.session
    arts = await _artifacts(db, s)
    selfie = arts.get("selfie")
    live_status = bound_status(s.liveness_state, selfie.sha256 if selfie else None)
    return {
        "id": str(s.id),
        "status": s.status,
        "env": s.env,
        "company": ctx.tenant.name,
        "require_phone": s.require_phone,
        "document_type": s.document_type,
        "back_required": s.document_type in BACK_REQUIRED,
        "liveness": settings.liveness_provider != "none",
        "steps": {
            "document_front": "document_front" in arts,
            "document_back": "document_back" in arts,
            "selfie": "selfie" in arts,
            "liveness": live_status == "passed",
            "phone": s.phone_verified_at is not None,
        },
        "redirect_url": s.redirect_url if s.status not in ("created", "in_progress") else None,
    }


async def _store(ctx, db, settings, kind: str, file: UploadFile) -> dict:  # noqa: ANN001
    require_editable(ctx)
    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    try:
        # Off the event loop and at most a few at a time (audit V6): decoding is CPU- and
        # memory-heavy, and on the loop it froze every other request.
        async with _decode_slots:
            clean = await asyncio.to_thread(sanitize_image, data, max_bytes=max_bytes)
    except ImageRejected as e:
        raise HTTPException(422, f"image_rejected:{e}") from None
    return await _store_bytes(ctx, db, settings, kind, clean)


async def _store_bytes(ctx, db, settings, kind: str, clean: bytes) -> dict:  # noqa: ANN001
    """Encrypt and save an already sanitised image, replacing any earlier one of this kind."""
    s = require_editable(ctx)
    storage = LocalStorage(settings.storage_dir)
    old = (await _artifacts(db, s)).get(kind)
    if old:
        storage.delete(old.storage_key)
        old.deleted_at = utcnow()
    art = Artifact(id=uuid.uuid4(), tenant_id=s.tenant_id, session_id=s.id, kind=kind,
                   sha256=hashlib.sha256(clean).hexdigest(), size=len(clean), storage_key="")
    art.storage_key = storage.put(vault.seal(ctx.tenant, clean, f"artifact:{art.id}"))
    db.add(art)
    await _started(db, s)
    await db.commit()
    return {"id": str(art.id), "kind": kind, "sha256": art.sha256}


@router.post("/document-type")
async def set_document_type(body: DocumentTypeIn, ctx: ClientCtx, db: DB, settings: SettingsDep) -> dict:
    s = require_editable(ctx)
    s.document_type = body.type
    await _started(db, s)
    if body.type not in BACK_REQUIRED:
        # A back stored for an earlier choice must not supply the MRZ now (audit V1).
        back = (await _artifacts(db, s)).get("document_back")
        if back:
            LocalStorage(settings.storage_dir).delete(back.storage_key)
            back.deleted_at = utcnow()
    await db.commit()
    return {"document_type": s.document_type, "back_required": s.document_type in BACK_REQUIRED}


@router.post("/document")
async def upload_document(
    ctx: ClientCtx, db: DB, settings: SettingsDep, file: UploadFile, side: Literal["front", "back"] = "front"
) -> dict:
    if side == "back" and ctx.session.document_type not in BACK_REQUIRED:
        raise HTTPException(422, "back_side_not_expected")
    return await _store(ctx, db, settings, f"document_{side}", file)


@router.post("/selfie")
async def upload_selfie(ctx: ClientCtx, db: DB, settings: SettingsDep, file: UploadFile) -> dict:
    # A plain photo never carries a liveness pass: the pass is bound to the sha256 of the
    # live frame (liveness.bound_status), so replacing the selfie supersedes it, while a
    # failed result stays and still declines.
    return await _store(ctx, db, settings, "selfie", file)


async def _update_liveness(db, s: VerificationSession, mutate) -> dict:  # noqa: ANN001
    """Compare-and-set write of liveness_state.

    Re-reads the row, applies mutate(state) (which may raise HTTPException), and writes only
    if nobody else wrote in between (liveness_version unchanged). Stops concurrent requests
    from rolling back the attempt counter or replaying a challenge.
    """
    for _ in range(5):
        await db.refresh(s, ["liveness_state", "liveness_version", "status"])
        if s.status not in ("created", "in_progress"):
            raise HTTPException(409, f"session_{s.status}")
        version = s.liveness_version or 0
        new = mutate(dict(s.liveness_state or {}))
        res = await db.execute(
            update(VerificationSession)
            .where(VerificationSession.id == s.id, VerificationSession.liveness_version == version)
            .values(liveness_state=new, liveness_version=version + 1)
            .execution_options(synchronize_session=False)
        )
        if res.rowcount == 1:
            await db.commit()
            await db.refresh(s, ["liveness_state", "liveness_version"])
            return new
        await db.rollback()
    raise HTTPException(409, "liveness_busy")


@router.post("/liveness/start")
async def liveness_start(ctx: ClientCtx, db: DB, settings: SettingsDep) -> dict:
    s = require_editable(ctx)
    if settings.liveness_provider == "none":
        raise HTTPException(409, "liveness_not_enabled")
    turns = ["left", "right", "up"]
    secrets.SystemRandom().shuffle(turns)
    steps = ["center", *turns]

    def new_challenge(state: dict) -> dict:
        attempts = int(state.get("attempts", 0))
        if attempts >= LIVENESS_MAX_ATTEMPTS:
            raise HTTPException(429, "liveness_attempts_exceeded")
        state.update(challenge_id=secrets.token_urlsafe(16), steps=steps, issued_at=utcnow().isoformat(),
                     used=False, attempts=attempts + 1)
        return state

    state = await _update_liveness(db, s, new_challenge)
    if s.status == "created":
        await _started(db, s)
        await db.commit()
    return {"challenge_id": state["challenge_id"], "steps": steps, "expires_in": int(LIVENESS_TTL.total_seconds())}


async def _decline_for_liveness(db, s: VerificationSession, result: dict) -> None:  # noqa: ANN001
    """Last attempt failed: finish the session now, so the integrator gets a decision."""
    moved = await lifecycle.move(
        db, s, "declined", decision="declined", reasons=["liveness_failed"], completed_at=utcnow(),
        scores={"liveness": "failed", "liveness_provider": result.get("provider"),
                "liveness_reasons": result.get("reasons", [])},
    )
    if not moved:  # canceled or expired meanwhile: no second outcome
        await db.commit()
        return
    await audit.record(db, actor="system", action="session.decided", tenant_id=s.tenant_id, target=str(s.id),
                       data={"decision": "declined", "reasons": s.reasons})
    await events.emit(db, s, "verification.completed")
    await db.commit()


@router.post("/liveness")
async def liveness_submit(
    ctx: ClientCtx, db: DB, settings: SettingsDep,
    frames: list[UploadFile] = File(...), challenge_id: str = Form(...), labels: str = Form(...),
) -> dict:
    s = require_editable(ctx)
    if settings.liveness_provider == "none":
        raise HTTPException(409, "liveness_not_enabled")
    try:
        label_list = json.loads(labels)
    except ValueError:
        raise HTTPException(422, "labels_invalid") from None
    if not isinstance(label_list, list) or len(label_list) != len(frames) or not 2 <= len(frames) <= MAX_FRAMES:
        raise HTTPException(422, "labels_invalid")

    def claim(state: dict) -> dict:
        # Mark the challenge used before the slow part (atomically), so it can't be replayed.
        if not state.get("challenge_id") or not secrets.compare_digest(state["challenge_id"], challenge_id):
            raise HTTPException(409, "challenge_mismatch")
        if state.get("used"):
            raise HTTPException(409, "challenge_used")
        if utcnow() - datetime.fromisoformat(state["issued_at"]) > LIVENESS_TTL:
            raise HTTPException(410, "challenge_expired")
        if any(lb not in state["steps"] for lb in label_list):
            raise HTTPException(422, "labels_invalid")
        state["used"] = True
        return state

    claimed = await _update_liveness(db, s, claim)

    raw = [await f.read(LIVENESS_FRAME_MAX + 1) for f in frames]

    def prepare() -> tuple[list[bytes], list]:
        clean = [sanitize_image(b, max_bytes=LIVENESS_FRAME_MAX) for b in raw]
        return clean, [(lb, to_bgr(b)) for lb, b in zip(label_list, clean, strict=True)]

    try:
        clean, labelled = await asyncio.to_thread(prepare)
    except ImageRejected as e:
        raise HTTPException(422, f"image_rejected:{e}") from None

    provider = get_liveness_provider(settings.liveness_provider)
    result = await asyncio.to_thread(provider.evaluate, claimed["steps"], labelled)
    stored = None
    if result.status in ("passed", "inconclusive"):
        img = await asyncio.to_thread(provider.pick_selfie, labelled)
        selfie_bytes = next((b for (_, im), b in zip(labelled, clean, strict=True) if im is img), None)
        if selfie_bytes is not None:
            stored = await _store_bytes(ctx, db, settings, "selfie", selfie_bytes)
    record = {**result.to_dict(), "provider": provider.name,
              "selfie_sha256": stored["sha256"] if stored else None}

    def save_result(state: dict) -> dict:
        state["result"] = record  # only the result: keep a concurrent /start's attempts and challenge
        return state

    final = await _update_liveness(db, s, save_result)
    await audit.record(db, actor=f"client:{s.id}", action="session.liveness", tenant_id=s.tenant_id,
                       target=str(s.id), data={"status": result.status, "reasons": result.reasons})
    await db.commit()
    attempts_left = int(final.get("attempts", 0)) < LIVENESS_MAX_ATTEMPTS
    if result.status == "failed" and not attempts_left:
        await _decline_for_liveness(db, s, record)
    retry = result.status != "passed" and attempts_left
    return {"status": result.status, "reasons": result.reasons, "retry": retry}


@router.post("/phone/send")
async def send_otp(body: PhoneSend, ctx: ClientCtx, db: DB, settings: SettingsDep) -> dict:
    s = require_editable(ctx)
    now = utcnow()
    if s.otp_sends >= OTP_MAX_SENDS:
        raise HTTPException(429, "otp_send_limit")
    if s.otp_last_sent_at and now - as_utc(s.otp_last_sent_at) < OTP_RESEND_COOLDOWN:
        raise HTTPException(429, "otp_cooldown")
    sandbox = s.env == "test"
    if not sandbox and not phone_limiter.allow(body.phone):
        raise HTTPException(429, "phone_rate_limited")
    # Claim the send slot atomically before sending (audit V3): checking the counters in
    # Python let parallel requests all pass the cooldown and the send limit.
    slot = await db.execute(
        update(VerificationSession)
        .where(
            VerificationSession.id == s.id,
            VerificationSession.otp_sends < OTP_MAX_SENDS,
            or_(VerificationSession.otp_last_sent_at.is_(None),
                VerificationSession.otp_last_sent_at < now - OTP_RESEND_COOLDOWN),
        )
        .values(otp_sends=VerificationSession.otp_sends + 1, otp_last_sent_at=now)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    if slot.rowcount != 1:
        raise HTTPException(429, "otp_cooldown")
    await db.refresh(s)
    code = SANDBOX_OTP if sandbox else otp.generate_code()
    if not sandbox:
        try:
            await get_sms_provider(settings).send(body.phone, f"VERIQ: tasdiqlash kodi {code}. Hech kimga bermang.")
        except SmsError:
            log.exception("sms send failed")
            raise HTTPException(502, "sms_failed") from None
    s.phone_enc = vault.seal(ctx.tenant, body.phone.encode(), f"phone:{s.id}")
    s.phone_verified_at = None
    s.otp_hash = otp.hash_code(code, key=settings.otp_key_bytes, context=str(s.id))
    s.otp_expires_at = now + OTP_TTL
    s.otp_attempts = 0
    await _started(db, s)
    await db.commit()
    return {"sent": True, "expires_in": int(OTP_TTL.total_seconds()), "sandbox": sandbox}


@router.post("/phone/verify")
async def verify_otp(body: PhoneVerify, ctx: ClientCtx, db: DB, settings: SettingsDep) -> dict:
    s = require_editable(ctx)
    if not s.otp_hash or not s.otp_expires_at or as_utc(s.otp_expires_at) < utcnow():
        raise HTTPException(400, "otp_expired")
    digest = s.otp_hash
    # Take one attempt atomically (audit V3): a read-then-write counter let parallel guesses
    # all see attempts=0. The row only matches while attempts remain for this same code.
    taken = await db.execute(
        update(VerificationSession)
        .where(VerificationSession.id == s.id, VerificationSession.otp_hash == digest,
               VerificationSession.otp_attempts < OTP_MAX_ATTEMPTS)
        .values(otp_attempts=VerificationSession.otp_attempts + 1)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    if taken.rowcount != 1:
        raise HTTPException(429, "otp_attempts_exceeded")
    if not otp.verify_code(body.code, digest, key=settings.otp_key_bytes, context=str(s.id)):
        raise HTTPException(400, "otp_invalid")
    done = await db.execute(
        update(VerificationSession)
        .where(VerificationSession.id == s.id, VerificationSession.otp_hash == digest)
        .values(phone_verified_at=utcnow(), otp_hash=None)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    if done.rowcount != 1:  # a new code was sent meanwhile; this one no longer counts
        raise HTTPException(400, "otp_expired")
    return {"verified": True}


@router.post("/submit")
async def submit(ctx: ClientCtx, db: DB) -> dict:
    s = require_editable(ctx)
    arts = await _artifacts(db, s)
    missing = [k for k in ("document_front", "selfie") if k not in arts]
    if s.document_type in BACK_REQUIRED and "document_back" not in arts:
        missing.append("document_back")
    if s.require_phone and s.phone_verified_at is None:
        missing.append("phone")
    if missing:
        raise HTTPException(422, {"error": "incomplete", "missing": missing})
    # Compare-and-set (audit V16): of two submits at once, only one gets past this line.
    if not await lifecycle.move(db, s, "processing"):
        await db.rollback()
        raise HTTPException(409, "session_already_submitted")
    jobs.enqueue(db, "process_session", {"session_id": str(s.id)})
    await audit.record(db, actor=f"client:{s.id}", action="session.submitted", tenant_id=s.tenant_id, target=str(s.id))
    await db.commit()
    return {"status": s.status}

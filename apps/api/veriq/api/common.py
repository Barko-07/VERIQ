from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Artifact, Tenant, VerificationSession
from ..services import vault
from .schemas import SessionDetail, SessionOut


def session_out(s: VerificationSession) -> SessionOut:
    return SessionOut(
        id=s.id,
        status=s.status,
        env=s.env,
        external_ref=s.external_ref,
        document_type=s.document_type,
        decision=s.decision,
        reasons=s.reasons or [],
        scores=s.scores or {},
        phone_verified=s.phone_verified_at is not None,
        created_at=s.created_at,
        completed_at=s.completed_at,
    )


async def session_detail(db: AsyncSession, tenant: Tenant, s: VerificationSession) -> SessionDetail:
    result = vault.open_json(tenant, s.result_enc, f"result:{s.id}") or {}
    phone = vault.open_(tenant, s.phone_enc, f"phone:{s.id}").decode() if s.phone_enc else None
    arts = (
        await db.execute(
            select(Artifact).where(Artifact.session_id == s.id, Artifact.deleted_at.is_(None)).order_by(Artifact.created_at)
        )
    ).scalars()
    return SessionDetail(
        **session_out(s).model_dump(),
        document=result.get("document"),
        phone=phone,
        review_note=s.review_note,
        artifacts=[{"id": str(a.id), "kind": a.kind, "created_at": a.created_at.isoformat()} for a in arts],
    )

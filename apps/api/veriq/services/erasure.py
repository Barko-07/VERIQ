"""Removing personal data from a verification (retention and erasure requests, audit V9)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Artifact, VerificationSession, utcnow
from .lifecycle import TERMINAL
from .storage import LocalStorage

# Statuses whose data nobody needs to act on any more: every terminal status of the
# lifecycle, so a status added there can't silently escape retention.
FINISHED = tuple(sorted(TERMINAL))

# Kept on purpose: status, decision, reasons, scores (no PII), external_ref (the tenant's
# own pseudonymous id) and doc_fingerprint (a keyed hash, needed for reuse detection).
PII_FIELDS = {"result_enc": None, "phone_enc": None, "review_note": None, "otp_hash": None}


async def erase_session(db: AsyncSession, s: VerificationSession, storage: LocalStorage) -> int:
    """Delete the images and personal fields of one session. Returns the number of images removed."""
    arts = (
        await db.execute(select(Artifact).where(Artifact.session_id == s.id, Artifact.deleted_at.is_(None)))
    ).scalars().all()
    now = utcnow()
    for a in arts:
        storage.delete(a.storage_key)
        a.deleted_at = now
    for field, value in PII_FIELDS.items():
        setattr(s, field, value)
    return len(arts)

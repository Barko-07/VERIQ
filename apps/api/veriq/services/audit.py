"""Append-only, hash-chained audit log. Never put PII in `data`."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import AuditEvent, utcnow

GENESIS = "0" * 64


def _key() -> bytes:
    """Audit HMAC key, derived from the master key (audit V10).

    The database never holds it, so someone with only database access can't edit a row and
    recompute the chain. Changing VERIQ_MASTER_KEY therefore breaks verification of older rows.
    """
    return hmac.new(get_settings().master_key_bytes, b"veriq:audit-chain:v1", hashlib.sha256).digest()


def _norm_ts(ts) -> str:  # noqa: ANN001
    # SQLite drops tzinfo, Postgres returns aware datetimes: hash a naive-UTC form.
    if ts.tzinfo is not None:
        ts = ts.astimezone(UTC).replace(tzinfo=None)
    return ts.isoformat()


def _digest(prev: str, tenant_id, actor, action, target, data, ts) -> str:  # noqa: ANN001
    payload = json.dumps(
        [prev, str(tenant_id) if tenant_id else None, actor, action, target, data, _norm_ts(ts)],
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hmac.new(_key(), payload.encode(), hashlib.sha256).hexdigest()


async def record(
    db: AsyncSession,
    *,
    actor: str,
    action: str,
    tenant_id: uuid.UUID | None = None,
    target: str | None = None,
    data: dict | None = None,
) -> None:
    if db.bind.dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_xact_lock(727274)"))
    prev = (await db.execute(select(AuditEvent.hash).order_by(AuditEvent.id.desc()).limit(1))).scalar()
    prev = prev or GENESIS
    ts = utcnow()
    data = data or {}
    db.add(
        AuditEvent(
            tenant_id=tenant_id,
            actor=actor,
            action=action,
            target=target,
            data=data,
            prev_hash=prev,
            hash=_digest(prev, tenant_id, actor, action, target, data, ts),
            created_at=ts,
        )
    )


async def verify_chain(db: AsyncSession) -> bool:
    prev = GENESIS
    for ev in (await db.execute(select(AuditEvent).order_by(AuditEvent.id))).scalars():
        ts = ev.created_at
        if ev.prev_hash != prev or ev.hash != _digest(prev, ev.tenant_id, ev.actor, ev.action, ev.target, ev.data, ts):
            return False
        prev = ev.hash
    return True

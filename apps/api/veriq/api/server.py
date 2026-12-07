"""Server-to-server API (authenticated with the customer's secret API key)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..models import VerificationSession, WebhookEndpoint, utcnow
from ..security import keys, netcheck, tokens
from ..services import audit, events, lifecycle, vault
from ..services.erasure import erase_session
from ..services.storage import LocalStorage
from .common import session_detail, session_out
from .deps import DB, ApiCtx, SettingsDep
from .schemas import SessionCreate, SessionCreated, SessionDetail, SessionOut, WebhookCreate

router = APIRouter(prefix="/v1", tags=["server API"])


def _client_token(settings, s: VerificationSession) -> str:  # noqa: ANN001
    return tokens.issue(
        settings.token_secret_bytes, typ="client", sub=s.id, tid=s.tenant_id,
        ttl=timedelta(minutes=settings.session_ttl_minutes),
    )


def _lan_ip() -> str:
    """This machine's current LAN address (no packet is sent; the OS just picks a route)."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("10.255.255.255", 1))
            return sock.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def _verify_base(settings) -> str:  # noqa: ANN001
    # "auto" is for testing on phones over Wi-Fi/hotspot, where the address changes. Never in production.
    if settings.verify_base_url == "auto" and not settings.is_production:
        return f"http://{_lan_ip()}:3000"
    return settings.verify_base_url


def _created(settings, s: VerificationSession) -> SessionCreated:  # noqa: ANN001
    token = _client_token(settings, s)
    query = f"?lang={s.language}" if s.language else ""
    return SessionCreated(
        id=s.id, status=s.status, env=s.env, client_token=token, language=s.language,
        # The token stays in the fragment: browsers never send it to a server or a log.
        verification_url=f"{_verify_base(settings)}/v/{s.id}{query}#t={token}",
        expires_at=s.expires_at,
    )


async def _by_idempotency_key(db, tenant_id: uuid.UUID, env: str, key: str) -> VerificationSession | None:  # noqa: ANN001
    return (
        await db.execute(
            select(VerificationSession).where(
                VerificationSession.tenant_id == tenant_id,
                VerificationSession.env == env,  # never hand a live session to a test key
                VerificationSession.idempotency_key == key,
            )
        )
    ).scalar_one_or_none()


def _replay(settings, existing: VerificationSession, request_hash: str) -> SessionCreated:  # noqa: ANN001
    # Sessions made before the hash existed have none; they replay as before.
    if existing.idempotency_hash and existing.idempotency_hash != request_hash:
        raise HTTPException(409, "idempotency_key_reused")
    return _created(settings, existing)


@router.post("/verification-sessions", response_model=SessionCreated, status_code=201)
async def create_session(
    body: SessionCreate, ctx: ApiCtx, db: DB, settings: SettingsDep,
    idempotency_key: Annotated[str | None, Header(max_length=200)] = None,
) -> SessionCreated:
    request_hash = hashlib.sha256(
        json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    # Plain values: a rollback below expires the loaded tenant object.
    tenant_id, env = ctx.tenant.id, ctx.env
    if idempotency_key and (existing := await _by_idempotency_key(db, tenant_id, env, idempotency_key)):
        return _replay(settings, existing, request_hash)
    s = VerificationSession(
        id=uuid.uuid4(),
        tenant_id=ctx.tenant.id,
        env=ctx.env,
        external_ref=body.external_ref,
        redirect_url=str(body.redirect_url) if body.redirect_url else None,
        idempotency_key=idempotency_key,
        idempotency_hash=request_hash if idempotency_key else None,
        language=body.language,
        require_phone=body.require_phone,
        expires_at=utcnow() + timedelta(minutes=settings.session_ttl_minutes),
        status="created",
        reasons=[],
        scores={},
    )
    db.add(s)
    try:
        await db.flush()
    except IntegrityError:
        # A parallel retry with the same key won the unique constraint (audit V17): answer
        # with its session instead of a 500.
        await db.rollback()
        existing = await _by_idempotency_key(db, tenant_id, env, idempotency_key) if idempotency_key else None
        if existing is None:
            raise
        return _replay(settings, existing, request_hash)
    await audit.record(db, actor=ctx.actor, action="session.created", tenant_id=ctx.tenant.id, target=str(s.id))
    await db.commit()
    return _created(settings, s)


async def _get_owned(db, ctx, session_id: uuid.UUID) -> VerificationSession:  # noqa: ANN001
    s = await db.get(VerificationSession, session_id)
    if s is None or s.tenant_id != ctx.tenant.id or s.env != ctx.env:
        raise HTTPException(404, "session_not_found")
    return s


@router.get("/verification-sessions/{session_id}", response_model=SessionDetail)
async def get_session(session_id: uuid.UUID, ctx: ApiCtx, db: DB) -> SessionDetail:
    s = await _get_owned(db, ctx, session_id)
    await audit.record(db, actor=ctx.actor, action="session.read", tenant_id=ctx.tenant.id, target=str(s.id))
    detail = await session_detail(db, ctx.tenant, s)
    detail.artifacts = []  # images are only viewable in the review console
    await db.commit()
    return detail


@router.get("/verification-sessions", response_model=list[SessionOut])
async def list_sessions(
    ctx: ApiCtx, db: DB, status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[SessionOut]:
    q = (
        select(VerificationSession)
        .where(VerificationSession.tenant_id == ctx.tenant.id, VerificationSession.env == ctx.env)
        .order_by(VerificationSession.created_at.desc())
        .limit(limit)
    )
    if status:
        q = q.where(VerificationSession.status == status)
    return [session_out(s) for s in (await db.execute(q)).scalars()]


@router.post("/verification-sessions/{session_id}/cancel", response_model=SessionOut)
async def cancel_session(session_id: uuid.UUID, ctx: ApiCtx, db: DB) -> SessionOut:
    s = await _get_owned(db, ctx, session_id)
    if s.status not in lifecycle.EDITABLE or not await lifecycle.move(db, s, "canceled"):
        await db.rollback()
        raise HTTPException(409, f"session_{s.status}")
    await audit.record(db, actor=ctx.actor, action="session.canceled", tenant_id=ctx.tenant.id, target=str(s.id))
    await events.emit(db, s, "verification.canceled")
    await db.commit()
    return session_out(s)


@router.delete("/verification-sessions/{session_id}/data", status_code=204)
async def erase_session_data(session_id: uuid.UUID, ctx: ApiCtx, db: DB, settings: SettingsDep) -> None:
    """Delete the images and personal data of a session (erasure request, audit V9).
    The decision, reason codes and scores stay, so the integrator's records remain consistent."""
    s = await _get_owned(db, ctx, session_id)
    if s.status == "processing":
        raise HTTPException(409, "session_processing")
    images = await erase_session(db, s, LocalStorage(settings.storage_dir))
    await audit.record(db, actor=ctx.actor, action="session.data_erased", tenant_id=ctx.tenant.id,
                       target=str(s.id), data={"images": images})
    await db.commit()


@router.post("/webhook-endpoints", status_code=201)
async def create_webhook(body: WebhookCreate, ctx: ApiCtx, db: DB, settings: SettingsDep) -> dict:
    try:
        netcheck.validate_webhook_url(body.url, production=settings.is_production)
    except netcheck.UnsafeURL as e:
        raise HTTPException(422, str(e)) from None
    await events.ensure_endpoint_capacity(db, ctx.tenant.id, ctx.env)
    secret = keys.generate_secret("whsec")
    ep = WebhookEndpoint(id=uuid.uuid4(), tenant_id=ctx.tenant.id, url=body.url, env=ctx.env)
    ep.secret_enc = vault.seal(ctx.tenant, secret.encode(), f"webhook:{ep.id}")
    db.add(ep)
    await audit.record(db, actor=ctx.actor, action="webhook.created", tenant_id=ctx.tenant.id, target=str(ep.id))
    await db.commit()
    return {"id": str(ep.id), "url": ep.url, "env": ep.env, "secret": secret,
            "note": "Store the secret now; it is shown once."}


@router.get("/webhook-endpoints")
async def list_webhooks(ctx: ApiCtx, db: DB) -> list[dict]:
    eps = (await db.execute(select(WebhookEndpoint).where(
        WebhookEndpoint.tenant_id == ctx.tenant.id, WebhookEndpoint.env == ctx.env))).scalars()
    return [{"id": str(e.id), "url": e.url, "env": e.env, "enabled": e.enabled} for e in eps]


@router.delete("/webhook-endpoints/{endpoint_id}", status_code=204)
async def delete_webhook(endpoint_id: uuid.UUID, ctx: ApiCtx, db: DB) -> None:
    ep = await db.get(WebhookEndpoint, endpoint_id)
    if ep is None or ep.tenant_id != ctx.tenant.id or ep.env != ctx.env:
        raise HTTPException(404, "not_found")
    await db.delete(ep)
    await audit.record(db, actor=ctx.actor, action="webhook.deleted", tenant_id=ctx.tenant.id, target=str(endpoint_id))
    await db.commit()

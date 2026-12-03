"""Customer console API (staff login via httpOnly cookie)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import func, select, update

from ..models import ApiKey, Artifact, StaffUser, VerificationSession, WebhookEndpoint, utcnow
from ..security import keys, netcheck, tokens
from ..security.passwords import verify_password
from ..security.ratelimit import RateLimiter
from ..services import audit, events, vault
from ..services.storage import LocalStorage
from .common import session_detail, session_out
from .deps import CONSOLE_COOKIE, DB, OwnerCtx, SettingsDep, StaffCtx
from .schemas import ApiKeyCreate, LoginIn, ReviewIn, SessionDetail, SessionOut, WebhookCreate

router = APIRouter(prefix="/console", tags=["console"])
# Failed logins only (audit V8). Per account: 10 per 15 min. Per IP: higher, because console
# traffic arrives through the console app's proxy, so many staff can share one address.
login_limiter = RateLimiter(limit=10, window_seconds=900)
login_ip_limiter = RateLimiter(limit=100, window_seconds=900)


@router.post("/auth/login")
async def login(body: LoginIn, request: Request, response: Response, db: DB, settings: SettingsDep) -> dict:
    ip = request.client.host if request.client else "?"
    email = body.email.strip().lower()
    if login_ip_limiter.blocked(ip) or login_limiter.blocked(email):
        raise HTTPException(429, "too_many_attempts")
    user = (await db.execute(select(StaffUser).where(StaffUser.email == email))).scalar_one_or_none()
    if not verify_password(body.password, user.password_hash if user else None) or not user.is_active:
        login_ip_limiter.hit(ip)
        login_limiter.hit(email)
        await audit.record(db, actor=f"ip:{ip}", action="console.login_failed", data={})
        await db.commit()
        raise HTTPException(401, "invalid_credentials")
    token = tokens.issue(
        settings.token_secret_bytes, typ="console", sub=user.id, tid=user.tenant_id,
        ttl=timedelta(hours=settings.console_session_hours), role=user.role,
    )
    response.set_cookie(
        CONSOLE_COOKIE, token, httponly=True, secure=settings.is_production, samesite="strict",
        max_age=settings.console_session_hours * 3600, path="/",
    )
    await audit.record(db, actor=f"staff:{user.id}", action="console.login", tenant_id=user.tenant_id)
    await db.commit()
    return {"email": user.email, "role": user.role}


@router.post("/auth/logout")
async def logout(response: Response) -> dict:
    response.delete_cookie(CONSOLE_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
async def me(ctx: StaffCtx) -> dict:
    return {"email": ctx.user.email, "role": ctx.user.role, "company": ctx.tenant.name}


@router.get("/stats")
async def stats(ctx: StaffCtx, db: DB) -> dict:
    rows = await db.execute(
        select(VerificationSession.status, func.count())
        .where(VerificationSession.tenant_id == ctx.tenant.id)
        .group_by(VerificationSession.status)
    )
    return {"by_status": {k: v for k, v in rows.all()}}


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(
    ctx: StaffCtx, db: DB, status: str | None = None, env: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[SessionOut]:
    q = (
        select(VerificationSession)
        .where(VerificationSession.tenant_id == ctx.tenant.id)
        .order_by(VerificationSession.created_at.desc())
        .limit(limit)
    )
    if status:
        q = q.where(VerificationSession.status == status)
    if env:
        q = q.where(VerificationSession.env == env)
    return [session_out(s) for s in (await db.execute(q)).scalars()]


async def _owned(db, ctx, session_id: uuid.UUID) -> VerificationSession:  # noqa: ANN001
    s = await db.get(VerificationSession, session_id)
    if s is None or s.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "session_not_found")
    return s


@router.get("/sessions/{session_id}", response_model=SessionDetail)
async def get_session(session_id: uuid.UUID, ctx: StaffCtx, db: DB) -> SessionDetail:
    s = await _owned(db, ctx, session_id)
    await audit.record(db, actor=ctx.actor, action="console.session_viewed", tenant_id=ctx.tenant.id, target=str(s.id))
    detail = await session_detail(db, ctx.tenant, s)
    await db.commit()
    return detail


@router.get("/sessions/{session_id}/artifacts/{artifact_id}")
async def get_artifact(session_id: uuid.UUID, artifact_id: uuid.UUID, ctx: StaffCtx, db: DB, settings: SettingsDep) -> Response:
    s = await _owned(db, ctx, session_id)
    a = await db.get(Artifact, artifact_id)
    if a is None or a.session_id != s.id or a.deleted_at is not None:
        raise HTTPException(404, "artifact_not_found")
    data = vault.open_(ctx.tenant, LocalStorage(settings.storage_dir).get(a.storage_key), f"artifact:{a.id}")
    await audit.record(db, actor=ctx.actor, action="console.artifact_viewed", tenant_id=ctx.tenant.id,
                       target=str(a.id), data={"kind": a.kind})
    await db.commit()
    return Response(data, media_type=a.content_type, headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'",
    })


@router.post("/sessions/{session_id}/review", response_model=SessionOut)
async def review(session_id: uuid.UUID, body: ReviewIn, ctx: StaffCtx, db: DB) -> SessionOut:
    s = await _owned(db, ctx, session_id)
    if s.status != "review":
        raise HTTPException(409, f"session_{s.status}")
    now = utcnow()
    # Compare-and-set (audit V4): only one reviewer can move the session out of "review".
    res = await db.execute(
        update(VerificationSession)
        .where(VerificationSession.id == s.id, VerificationSession.status == "review")
        .values(status=body.decision, decision=body.decision, review_note=body.note or None,
                reviewed_by=ctx.user.id, reviewed_at=now, completed_at=now)
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:
        await db.rollback()
        raise HTTPException(409, "session_already_decided")
    await db.refresh(s)
    await audit.record(db, actor=ctx.actor, action="console.session_reviewed", tenant_id=ctx.tenant.id,
                       target=str(s.id), data={"decision": body.decision})
    await events.emit(db, s, "verification.completed")
    await db.commit()
    return session_out(s)


@router.get("/api-keys")
async def list_keys(ctx: OwnerCtx, db: DB) -> list[dict]:
    rows = (await db.execute(
        select(ApiKey).where(ApiKey.tenant_id == ctx.tenant.id).order_by(ApiKey.created_at.desc())
    )).scalars()
    return [{"id": str(k.id), "name": k.name, "env": k.env, "prefix": k.prefix,
             "created_at": k.created_at.isoformat(), "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
             "revoked": k.revoked_at is not None} for k in rows]


@router.post("/api-keys", status_code=201)
async def create_key(body: ApiKeyCreate, ctx: OwnerCtx, db: DB, settings: SettingsDep) -> dict:
    raw, prefix, digest = keys.generate_api_key(body.env, pepper=settings.api_key_pepper_bytes)
    k = ApiKey(tenant_id=ctx.tenant.id, env=body.env, name=body.name, prefix=prefix, digest=digest)
    db.add(k)
    await db.flush()
    await audit.record(db, actor=ctx.actor, action="api_key.created", tenant_id=ctx.tenant.id, target=str(k.id))
    await db.commit()
    return {"id": str(k.id), "key": raw, "prefix": prefix, "env": body.env, "note": "Shown once. Store it securely."}


@router.delete("/api-keys/{key_id}", status_code=204)
async def revoke_key(key_id: uuid.UUID, ctx: OwnerCtx, db: DB) -> None:
    k = await db.get(ApiKey, key_id)
    if k is None or k.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "not_found")
    k.revoked_at = k.revoked_at or utcnow()
    await audit.record(db, actor=ctx.actor, action="api_key.revoked", tenant_id=ctx.tenant.id, target=str(k.id))
    await db.commit()


@router.get("/webhooks")
async def list_webhooks(ctx: OwnerCtx, db: DB) -> list[dict]:
    eps = (await db.execute(select(WebhookEndpoint).where(WebhookEndpoint.tenant_id == ctx.tenant.id))).scalars()
    return [{"id": str(e.id), "url": e.url, "env": e.env, "enabled": e.enabled} for e in eps]


@router.post("/webhooks", status_code=201)
async def create_webhook(body: WebhookCreate, ctx: OwnerCtx, db: DB, settings: SettingsDep) -> dict:
    try:
        netcheck.validate_webhook_url(body.url, production=settings.is_production)
    except netcheck.UnsafeURL as e:
        raise HTTPException(422, str(e)) from None
    await events.ensure_endpoint_capacity(db, ctx.tenant.id, body.env)
    secret = keys.generate_secret("whsec")
    ep = WebhookEndpoint(id=uuid.uuid4(), tenant_id=ctx.tenant.id, url=body.url, env=body.env)
    ep.secret_enc = vault.seal(ctx.tenant, secret.encode(), f"webhook:{ep.id}")
    db.add(ep)
    await audit.record(db, actor=ctx.actor, action="webhook.created", tenant_id=ctx.tenant.id, target=str(ep.id))
    await db.commit()
    return {"id": str(ep.id), "url": ep.url, "env": ep.env, "secret": secret}


@router.delete("/webhooks/{endpoint_id}", status_code=204)
async def delete_webhook(endpoint_id: uuid.UUID, ctx: OwnerCtx, db: DB) -> None:
    ep = await db.get(WebhookEndpoint, endpoint_id)
    if ep is None or ep.tenant_id != ctx.tenant.id:
        raise HTTPException(404, "not_found")
    await db.delete(ep)
    await audit.record(db, actor=ctx.actor, action="webhook.deleted", tenant_id=ctx.tenant.id, target=str(endpoint_id))
    await db.commit()


@router.post("/test-sessions", status_code=201)
async def create_test_session(ctx: StaffCtx, db: DB, settings: SettingsDep) -> dict:
    """Start a test-mode verification from the console (e.g. to try the flow on a phone)."""
    import io

    import segno

    from .server import _created

    s = VerificationSession(
        id=uuid.uuid4(), tenant_id=ctx.tenant.id, env="test", status="created",
        external_ref=f"console-test:{ctx.user.email}", require_phone=True,
        expires_at=utcnow() + timedelta(minutes=settings.session_ttl_minutes), reasons=[], scores={},
    )
    db.add(s)
    await audit.record(db, actor=ctx.actor, action="console.test_session_created", tenant_id=ctx.tenant.id, target=str(s.id))
    await db.commit()
    created = _created(settings, s)
    buf = io.BytesIO()
    segno.make(created.verification_url, error="m").save(buf, kind="svg", scale=6, border=2, xmldecl=False)
    return {**created.model_dump(mode="json"), "qr_svg": buf.getvalue().decode()}

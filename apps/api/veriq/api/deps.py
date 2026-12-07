from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings, get_settings
from ..db import get_db
from ..models import ApiKey, StaffUser, Tenant, VerificationSession, as_utc, utcnow
from ..services import lifecycle
from ..security import keys, tokens

DB = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]

CONSOLE_COOKIE = "veriq_console"


def _unauthorized(msg: str = "invalid_credentials") -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail=msg, headers={"WWW-Authenticate": "Bearer"})


def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise _unauthorized("missing_bearer_token")
    return authorization[7:].strip()


@dataclass
class ApiContext:
    tenant: Tenant
    key: ApiKey

    @property
    def env(self) -> str:
        return self.key.env

    @property
    def actor(self) -> str:
        return f"api_key:{self.key.prefix}"


async def api_key_auth(
    db: DB, settings: SettingsDep, authorization: Annotated[str | None, Header()] = None
) -> ApiContext:
    raw = _bearer(authorization)
    if not raw.startswith(("vq_test_", "vq_live_")):
        raise _unauthorized()
    digest = keys.hash_api_key(raw, pepper=settings.api_key_pepper_bytes)
    key = (await db.execute(select(ApiKey).where(ApiKey.digest == digest))).scalar_one_or_none()
    if key is None or key.revoked_at is not None:
        raise _unauthorized()
    key.last_used_at = utcnow()
    tenant = await db.get(Tenant, key.tenant_id)
    return ApiContext(tenant=tenant, key=key)


@dataclass
class ClientContext:
    session: VerificationSession
    tenant: Tenant


async def client_auth(
    db: DB, settings: SettingsDep, authorization: Annotated[str | None, Header()] = None
) -> ClientContext:
    try:
        claims = tokens.read(settings.token_secret_bytes, _bearer(authorization), typ="client")
    except tokens.TokenError:
        raise _unauthorized("invalid_client_token") from None
    s = await db.get(VerificationSession, uuid.UUID(claims["sub"]))
    if s is None or str(s.tenant_id) != claims["tid"]:
        raise _unauthorized("invalid_client_token")
    if as_utc(s.expires_at) < utcnow() and s.status in lifecycle.EDITABLE:
        # Compare-and-set: a submit that won meanwhile keeps its "processing".
        if not await lifecycle.move(db, s, "expired"):
            await db.refresh(s)
        await db.commit()
    tenant = await db.get(Tenant, s.tenant_id)
    return ClientContext(session=s, tenant=tenant)


def require_editable(ctx: ClientContext) -> VerificationSession:
    if ctx.session.status not in ("created", "in_progress"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"session_{ctx.session.status}")
    return ctx.session


@dataclass
class StaffContext:
    user: StaffUser
    tenant: Tenant

    @property
    def actor(self) -> str:
        return f"staff:{self.user.id}"


async def staff_auth(
    request: Request,
    db: DB,
    settings: SettingsDep,
    veriq_console: Annotated[str | None, Cookie()] = None,
    x_veriq_console: Annotated[str | None, Header()] = None,
) -> StaffContext:
    # CSRF: state-changing requests must carry a custom header (forces CORS preflight),
    # on top of the SameSite=Strict cookie.
    if request.method not in ("GET", "HEAD", "OPTIONS") and x_veriq_console != "1":
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="csrf_header_missing")
    if not veriq_console:
        raise _unauthorized("not_logged_in")
    try:
        claims = tokens.read(settings.token_secret_bytes, veriq_console, typ="console")
    except tokens.TokenError:
        raise _unauthorized("session_expired") from None
    user = await db.get(StaffUser, uuid.UUID(claims["sub"]))
    if user is None or not user.is_active:
        raise _unauthorized("not_logged_in")
    tenant = await db.get(Tenant, user.tenant_id)
    return StaffContext(user=user, tenant=tenant)


async def owner_auth(ctx: Annotated[StaffContext, Depends(staff_auth)]) -> StaffContext:
    if ctx.user.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="owner_role_required")
    return ctx


ApiCtx = Annotated[ApiContext, Depends(api_key_auth)]
ClientCtx = Annotated[ClientContext, Depends(client_auth)]
StaffCtx = Annotated[StaffContext, Depends(staff_auth)]
OwnerCtx = Annotated[StaffContext, Depends(owner_auth)]

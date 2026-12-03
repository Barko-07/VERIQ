"""Admin CLI.

  python -m veriq.cli gen-keys                        print fresh secrets for .env
  python -m veriq.cli create-tenant "Anjir Pay" --owner-email you@x.uz
  python -m veriq.cli create-api-key <tenant_id> --env test
  python -m veriq.cli verify-audit
  python -m veriq.cli set-auto-approve <tenant_id> --env live --on|--off
  python -m veriq.cli set-countries <tenant_id> UZB [KAZ ...] | --any
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import getpass
import os
import uuid

from . import db
from .config import get_settings
from .models import ApiKey, StaffUser, Tenant
from .security import crypto, keys
from .security.passwords import hash_password
from .services import audit


def _k() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")


def gen_keys() -> None:
    for name in ("MASTER_KEY", "API_KEY_PEPPER", "TOKEN_SECRET", "OTP_KEY"):
        print(f"VERIQ_{name}={_k()}")


async def create_tenant(name: str, owner_email: str, password: str | None) -> None:
    await db.create_all()
    settings = get_settings()
    password = password or getpass.getpass("Owner password (min 12 chars): ")
    async with db.sessionmaker()() as s:
        t = Tenant(id=uuid.uuid4(), name=name, wrapped_dek=crypto.new_wrapped_dek(settings.master_key_bytes), settings={})
        s.add(t)
        await s.flush()
        s.add(StaffUser(tenant_id=t.id, email=owner_email.lower(), password_hash=hash_password(password), role="owner"))
        raw, prefix, digest = keys.generate_api_key("test", pepper=settings.api_key_pepper_bytes)
        s.add(ApiKey(tenant_id=t.id, env="test", name="default", prefix=prefix, digest=digest))
        await audit.record(s, actor="cli", action="tenant.created", tenant_id=t.id, target=str(t.id))
        await s.commit()
    print(f"tenant_id={t.id}\nowner={owner_email}\ntest_api_key={raw}   (shown once)")
    await db.dispose()


async def create_api_key(tenant_id: str, env: str) -> None:
    settings = get_settings()
    async with db.sessionmaker()() as s:
        raw, prefix, digest = keys.generate_api_key(env, pepper=settings.api_key_pepper_bytes)
        s.add(ApiKey(tenant_id=uuid.UUID(tenant_id), env=env, name="cli", prefix=prefix, digest=digest))
        await audit.record(s, actor="cli", action="api_key.created", tenant_id=uuid.UUID(tenant_id))
        await s.commit()
    print(f"{env}_api_key={raw}   (shown once)")
    await db.dispose()


async def set_auto_approve(tenant_id: str, env: str, on: bool) -> None:
    async with db.sessionmaker()() as s:
        t = await s.get(Tenant, uuid.UUID(tenant_id))
        if t is None:
            raise SystemExit("tenant not found")
        settings = dict(t.settings or {})
        settings["auto_approve"] = {**(settings.get("auto_approve") or {}), env: on}
        t.settings = settings  # new dict so SQLAlchemy sees the JSON change
        await audit.record(s, actor="cli", action="tenant.auto_approve_changed", tenant_id=t.id,
                           target=str(t.id), data={"env": env, "on": on})
        await s.commit()
    print(f"auto-approve {env}: {'on' if on else 'off'}")
    await db.dispose()


async def set_countries(tenant_id: str, countries: list[str]) -> None:
    async with db.sessionmaker()() as s:
        t = await s.get(Tenant, uuid.UUID(tenant_id))
        if t is None:
            raise SystemExit("tenant not found")
        settings = dict(t.settings or {})
        if countries:
            settings["accepted_countries"] = sorted({c.upper() for c in countries})
        else:
            settings.pop("accepted_countries", None)
        t.settings = settings
        await audit.record(s, actor="cli", action="tenant.countries_changed", tenant_id=t.id,
                           target=str(t.id), data={"countries": settings.get("accepted_countries")})
        await s.commit()
    print(f"accepted countries: {settings.get('accepted_countries') or 'any'}")
    await db.dispose()


async def verify_audit() -> None:
    async with db.sessionmaker()() as s:
        ok = await audit.verify_chain(s)
    print("audit chain OK" if ok else "AUDIT CHAIN BROKEN")
    await db.dispose()


def main() -> None:
    p = argparse.ArgumentParser(prog="veriq")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("gen-keys")
    t = sub.add_parser("create-tenant")
    t.add_argument("name")
    t.add_argument("--owner-email", required=True)
    t.add_argument("--password")
    k = sub.add_parser("create-api-key")
    k.add_argument("tenant_id")
    k.add_argument("--env", choices=["test", "live"], default="test")
    sub.add_parser("verify-audit")
    aa = sub.add_parser("set-auto-approve")
    aa.add_argument("tenant_id")
    aa.add_argument("--env", choices=["test", "live"], required=True)
    onoff = aa.add_mutually_exclusive_group(required=True)
    onoff.add_argument("--on", dest="on", action="store_true")
    onoff.add_argument("--off", dest="on", action="store_false")
    sc = sub.add_parser("set-countries")
    sc.add_argument("tenant_id")
    sc.add_argument("countries", nargs="*", help="ICAO 3-letter codes, e.g. UZB")
    sc.add_argument("--any", action="store_true", help="accept every country")
    a = p.parse_args()
    if a.cmd == "gen-keys":
        gen_keys()
    elif a.cmd == "create-tenant":
        asyncio.run(create_tenant(a.name, a.owner_email, a.password))
    elif a.cmd == "create-api-key":
        asyncio.run(create_api_key(a.tenant_id, a.env))
    elif a.cmd == "verify-audit":
        asyncio.run(verify_audit())
    elif a.cmd == "set-countries":
        if bool(a.countries) == a.any:
            p.error("give country codes or --any")
        asyncio.run(set_countries(a.tenant_id, [] if a.any else a.countries))
    elif a.cmd == "set-auto-approve":
        asyncio.run(set_auto_approve(a.tenant_id, a.env, a.on))


if __name__ == "__main__":
    main()

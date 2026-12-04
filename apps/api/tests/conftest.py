import base64
import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="veriq-test-"))


def _k() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


os.environ.update(
    VERIQ_ENV="test",
    VERIQ_DATABASE_URL=f"sqlite+aiosqlite:///{(_tmp / 'test.db').as_posix()}",
    VERIQ_STORAGE_DIR=str(_tmp / "storage"),
    VERIQ_MASTER_KEY=_k(),
    VERIQ_API_KEY_PEPPER=_k(),
    VERIQ_TOKEN_SECRET=_k(),
    VERIQ_OTP_KEY=_k(),
    # Pin the defaults that a developer's apps/api/.env may change, so tests don't depend on it.
    VERIQ_LIVENESS_PROVIDER="none",
)

import uuid  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402

from veriq import db  # noqa: E402
from veriq.config import get_settings  # noqa: E402
from veriq.db import Base  # noqa: E402
from veriq.models import ApiKey, StaffUser, Tenant  # noqa: E402
from veriq.security import crypto, keys  # noqa: E402
from veriq.security.passwords import hash_password  # noqa: E402

PASSWORD = "correct-horse-battery-staple"


@pytest.fixture
async def app_client():
    from veriq.api.client import phone_limiter
    from veriq.api.console import login_ip_limiter, login_limiter
    from veriq.main import app

    await db.dispose()
    engine = db.get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    login_limiter.reset()
    login_ip_limiter.reset()
    phone_limiter.reset()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await db.dispose()


async def make_tenant(name: str = "Anjir Pay", email: str | None = None, role: str = "owner"):
    s = get_settings()
    async with db.sessionmaker()() as session:
        t = Tenant(id=uuid.uuid4(), name=name, wrapped_dek=crypto.new_wrapped_dek(s.master_key_bytes), settings={})
        session.add(t)
        await session.flush()
        out = {"tenant_id": t.id}
        for env in ("test", "live"):
            raw, prefix, digest = keys.generate_api_key(env, pepper=s.api_key_pepper_bytes)
            session.add(ApiKey(tenant_id=t.id, env=env, prefix=prefix, digest=digest))
            out[env] = raw
        out["email"] = email or f"owner-{t.id.hex[:6]}@example.com"
        session.add(StaffUser(tenant_id=t.id, email=out["email"], password_hash=hash_password(PASSWORD), role=role))
        await session.commit()
    return out


@pytest.fixture
async def tenant(app_client):
    return await make_tenant()

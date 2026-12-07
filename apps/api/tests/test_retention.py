"""Audit V9: retention must cover personal data in the database, not only images."""

import uuid
from datetime import timedelta

from veriq import db
from veriq.models import Artifact, Job, Tenant, VerificationSession, utcnow
from veriq.services import vault
from veriq.worker import housekeeping

from .test_api import auth, complete_flow, create_session


async def _age(session_id: str, *, status: str, days: int) -> None:
    async with db.sessionmaker()() as s:
        row = await s.get(VerificationSession, uuid.UUID(session_id))
        tenant = await s.get(Tenant, row.tenant_id)
        row.status = row.decision = status
        row.result_enc = vault.seal_json(tenant, {"document": {"surname": "X"}}, f"result:{row.id}")
        row.review_note = "called the user, name matches"
        row.completed_at = utcnow() - timedelta(days=days)
        row.created_at = utcnow() - timedelta(days=days)
        await s.commit()


async def _row(session_id: str) -> VerificationSession:
    async with db.sessionmaker()() as s:
        return await s.get(VerificationSession, uuid.UUID(session_id))


async def test_retention_purges_pii_of_old_decided_sessions(app_client, tenant):
    c = app_client
    old = await create_session(c, tenant["test"])
    await complete_flow(c, old["client_token"])  # phone stored
    await _age(old["id"], status="approved", days=31)
    recent = await create_session(c, tenant["test"])
    await _age(recent["id"], status="approved", days=5)
    pending = await create_session(c, tenant["test"])
    await _age(pending["id"], status="review", days=31)

    await housekeeping()

    gone = await _row(old["id"])
    assert gone.result_enc is None and gone.phone_enc is None and gone.review_note is None
    assert (await _row(recent["id"])).result_enc is not None
    assert (await _row(pending["id"])).result_enc is not None  # a reviewer still needs it


async def test_retention_drops_old_finished_jobs(app_client):
    async with db.sessionmaker()() as s:
        s.add(Job(kind="deliver_webhook", payload={"event": {"data": {"external_ref": "u1"}}}, status="done",
                  created_at=utcnow() - timedelta(days=31)))
        await s.commit()
    await housekeeping()
    async with db.sessionmaker()() as s:
        from sqlalchemy import select
        assert (await s.execute(select(Job).where(Job.status == "done"))).scalars().all() == []


async def test_erasure_endpoint_removes_pii_and_images(app_client, tenant):
    c = app_client
    s = await create_session(c, tenant["test"])
    await complete_flow(c, s["client_token"])
    await _age(s["id"], status="approved", days=1)
    r = await c.delete(f"/v1/verification-sessions/{s['id']}/data", headers=auth(tenant["test"]))
    assert r.status_code == 204
    row = await _row(s["id"])
    assert row.result_enc is None and row.phone_enc is None
    async with db.sessionmaker()() as dbs:
        from sqlalchemy import select
        arts = (await dbs.execute(select(Artifact).where(Artifact.session_id == row.id))).scalars().all()
    assert arts and all(a.deleted_at is not None for a in arts)
    # another tenant can't erase it
    from .conftest import make_tenant
    other = await make_tenant("Other Co")
    assert (await c.delete(f"/v1/verification-sessions/{s['id']}/data", headers=auth(other["test"]))).status_code == 404


async def test_retention_covers_every_terminal_status(app_client, tenant):
    """A terminal status added to the lifecycle must not escape the PII purge."""
    from veriq.services import lifecycle
    from veriq.services.erasure import FINISHED

    assert set(FINISHED) == lifecycle.TERMINAL
    s = await create_session(app_client, tenant["test"])
    await _age(s["id"], status="resubmission_required", days=400)
    await housekeeping()
    row = await _row(s["id"])
    assert row.result_enc is None and row.review_note is None

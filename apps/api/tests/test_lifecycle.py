"""Session lifecycle: one table of allowed status changes, enforced with compare-and-set."""

import asyncio
import json

import httpx
from sqlalchemy import func, select

from veriq import db
from veriq.models import Job
from veriq.services import jobs, lifecycle
from veriq.worker import process_one

from .test_api import auth, complete_flow, create_session, login


def test_transition_table():
    assert lifecycle.can_transition("created", "in_progress")
    assert lifecycle.can_transition("in_progress", "processing")
    assert lifecycle.can_transition("processing", "review")
    assert lifecycle.can_transition("review", "resubmission_required")
    assert not lifecycle.can_transition("approved", "review")
    assert not lifecycle.can_transition("declined", "approved")
    assert not lifecycle.can_transition("processing", "in_progress")
    assert not lifecycle.can_transition("expired", "in_progress")
    for s in lifecycle.TERMINAL:
        assert lifecycle.TRANSITIONS[s] == frozenset()
    # every status the code can write is in the table
    assert set(lifecycle.TRANSITIONS) == lifecycle.STATUSES


async def _count_jobs(kind: str) -> int:
    async with db.sessionmaker()() as dbs:
        return await dbs.scalar(select(func.count()).select_from(Job).where(Job.kind == kind))


async def test_double_submit_enqueues_one_job(app_client, tenant):
    """Audit V16: two submits at once must not process the session twice."""
    c = app_client
    s = await create_session(c, tenant["test"])
    h = auth(s["client_token"])
    from .test_api import jpeg

    await c.post("/client/document?side=front", files={"file": ("d.jpg", jpeg(), "image/jpeg")}, headers=h)
    await c.post("/client/selfie", files={"file": ("s.jpg", jpeg((90, 80, 70)), "image/jpeg")}, headers=h)
    await c.post("/client/phone/send", json={"phone": "+998901234567"}, headers=h)
    await c.post("/client/phone/verify", json={"code": "000000"}, headers=h)
    rs = await asyncio.gather(c.post("/client/submit", headers=h), c.post("/client/submit", headers=h))
    assert sorted(r.status_code for r in rs) == [200, 409], [r.text for r in rs]
    assert await _count_jobs("process_session") == 1


async def test_duplicate_processing_job_decides_once(app_client, tenant):
    """A re-queued job (lease expiry, double enqueue) must not record a second decision."""
    c = app_client
    h = await login(c, tenant["email"])
    await c.post("/console/webhooks", json={"url": "http://hooks.example.com/v", "env": "test"}, headers=h)
    s = await create_session(c, tenant["test"])
    await complete_flow(c, s["client_token"])
    async with db.sessionmaker()() as dbs:
        jobs.enqueue(dbs, "process_session", {"session_id": s["id"]})
        await dbs.commit()
    await process_one()
    await process_one()
    assert await _count_jobs("deliver_webhook") == 1


async def test_reviewer_can_request_resubmission(app_client, tenant, monkeypatch):
    c = app_client
    h = await login(c, tenant["email"])
    await c.post("/console/webhooks", json={"url": "http://hooks.example.com/v", "env": "test"}, headers=h)
    s = await create_session(c, tenant["test"])
    await complete_flow(c, s["client_token"])
    await process_one()  # -> review
    r = await c.post(f"/console/sessions/{s['id']}/review",
                     json={"decision": "resubmission_required", "note": "blurry document"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "resubmission_required"

    received = []
    real = httpx.AsyncClient
    monkeypatch.setattr("veriq.services.events.httpx.AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(
                            lambda req: received.append(req) or httpx.Response(200)), **kw))
    await process_one()
    await process_one()
    last = json.loads(received[-1].content)
    assert last["type"] == "verification.completed"
    assert last["data"]["status"] == "resubmission_required"

    # a finished session can't be reviewed again
    r = await c.post(f"/console/sessions/{s['id']}/review", json={"decision": "approved"}, headers=h)
    assert r.status_code == 409


async def test_upload_does_not_reopen_a_submitted_session(app_client, tenant):
    c = app_client
    s = await create_session(c, tenant["test"])
    await complete_flow(c, s["client_token"])
    from .test_api import jpeg

    r = await c.post("/client/selfie", files={"file": ("s.jpg", jpeg(), "image/jpeg")}, headers=auth(s["client_token"]))
    assert r.status_code == 409
    got = (await c.get(f"/v1/verification-sessions/{s['id']}", headers=auth(tenant["test"]))).json()
    assert got["status"] == "processing"

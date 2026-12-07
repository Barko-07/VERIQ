"""Audit V20: webhooks that fail permanently are visible to the integrator and can be replayed."""

import json

import httpx
from sqlalchemy import select

from veriq import db
from veriq.models import Job
from veriq.security import webhooks_sig
from veriq.worker import process_one

from .conftest import make_tenant
from .test_api import auth, create_session


_REAL_CLIENT = httpx.AsyncClient  # captured once: monkeypatch replaces it on the httpx module itself


def _mock(monkeypatch, status: int, sink: list) -> None:  # noqa: ANN001
    real = _REAL_CLIENT

    def handler(req: httpx.Request) -> httpx.Response:
        sink.append(req)
        return httpx.Response(status)

    monkeypatch.setattr("veriq.services.events.httpx.AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


async def _fail_permanently(c, key, monkeypatch) -> dict:  # noqa: ANN001
    ep = (await c.post("/v1/webhook-endpoints", json={"url": "http://hooks.example.com/v"}, headers=auth(key))).json()
    s = await create_session(c, key)
    assert (await c.post(f"/v1/verification-sessions/{s['id']}/cancel", headers=auth(key))).status_code == 200
    async with db.sessionmaker()() as dbs:  # skip the backoff: this is the last attempt
        job = (await dbs.execute(select(Job).where(Job.kind == "deliver_webhook"))).scalar_one()
        job.attempts = 7
        await dbs.commit()
    _mock(monkeypatch, 500, [])
    await process_one()
    return {"endpoint": ep, "session": s}


async def test_failed_delivery_is_listed_and_can_be_replayed(app_client, tenant, monkeypatch):
    c, key = app_client, tenant["test"]
    ctx = await _fail_permanently(c, key, monkeypatch)

    r = await c.get("/v1/webhook-deliveries?status=failed", headers=auth(key))
    assert r.status_code == 200, r.text
    [d] = r.json()
    assert d["status"] == "failed" and d["attempts"] == 8
    assert d["event_type"] == "verification.canceled"
    assert d["session_id"] == ctx["session"]["id"] and d["endpoint_id"] == ctx["endpoint"]["id"]
    assert "500" in d["last_error"]

    got = []
    _mock(monkeypatch, 200, got)
    r = await c.post(f"/v1/webhook-deliveries/{d['id']}/retry", headers=auth(key))
    assert r.status_code == 202, r.text
    await process_one()
    assert len(got) == 1
    evt = json.loads(got[0].content)
    assert evt["id"] == d["event_id"]  # same event id: the receiver can drop duplicates
    assert webhooks_sig.verify(ctx["endpoint"]["secret"], got[0].content, got[0].headers["Veriq-Signature"])
    r = await c.get("/v1/webhook-deliveries?status=failed", headers=auth(key))
    assert r.json() == []


async def test_only_failed_deliveries_can_be_retried(app_client, tenant, monkeypatch):
    c, key = app_client, tenant["test"]
    await c.post("/v1/webhook-endpoints", json={"url": "http://hooks.example.com/v"}, headers=auth(key))
    s = await create_session(c, key)
    await c.post(f"/v1/verification-sessions/{s['id']}/cancel", headers=auth(key))
    [d] = (await c.get("/v1/webhook-deliveries", headers=auth(key))).json()
    assert d["status"] == "queued"
    assert (await c.post(f"/v1/webhook-deliveries/{d['id']}/retry", headers=auth(key))).status_code == 409


async def test_deliveries_are_tenant_and_mode_scoped(app_client, tenant, monkeypatch):
    c = app_client
    await _fail_permanently(c, tenant["test"], monkeypatch)
    [d] = (await c.get("/v1/webhook-deliveries?status=failed", headers=auth(tenant["test"]))).json()

    other = await make_tenant("Other Co")
    assert (await c.get("/v1/webhook-deliveries", headers=auth(other["test"]))).json() == []
    assert (await c.post(f"/v1/webhook-deliveries/{d['id']}/retry", headers=auth(other["test"]))).status_code == 404
    # the same tenant's live key doesn't see test-mode deliveries either
    assert (await c.get("/v1/webhook-deliveries", headers=auth(tenant["live"]))).json() == []
    assert (await c.post(f"/v1/webhook-deliveries/{d['id']}/retry", headers=auth(tenant["live"]))).status_code == 404


async def test_busy_tenant_does_not_hide_another_tenants_failures(app_client, tenant, monkeypatch):
    """Deliveries are filtered in SQL, not in a window of the latest jobs of all tenants."""
    from veriq.api import server
    from veriq.services import jobs as jobq

    monkeypatch.setattr(server, "DELIVERY_SCAN", 5, raising=False)
    c = app_client
    await _fail_permanently(c, tenant["test"], monkeypatch)
    other = await make_tenant("Busy Co")
    ep = (await c.post("/v1/webhook-endpoints", json={"url": "http://hooks.example.com/b"},
                       headers=auth(other["test"]))).json()
    async with db.sessionmaker()() as dbs:
        for i in range(10):
            jobq.enqueue(dbs, "deliver_webhook", {"endpoint_id": ep["id"], "event": {"id": f"evt_{i}"}},
                         ref=ep["id"])
        await dbs.flush()
        from sqlalchemy import update
        await dbs.execute(update(Job).where(Job.ref == ep["id"]).values(status="failed"))
        await dbs.commit()
    r = await c.get("/v1/webhook-deliveries?status=failed", headers=auth(tenant["test"]))
    assert len(r.json()) == 1

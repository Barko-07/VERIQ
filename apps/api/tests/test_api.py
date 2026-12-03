import io
import json

import httpx
import pytest
from PIL import Image

from veriq import db
from veriq.security import webhooks_sig
from veriq.services import audit
from veriq.worker import process_one

from .conftest import PASSWORD, make_tenant


def jpeg(color=(120, 140, 160)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), color).save(buf, "JPEG")
    return buf.getvalue()


def auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


async def create_session(c, key, **body):
    r = await c.post("/v1/verification-sessions", json=body or {"external_ref": "user-42"}, headers=auth(key))
    assert r.status_code == 201, r.text
    return r.json()


async def complete_flow(c, client_token: str) -> None:
    h = auth(client_token)
    assert (await c.post("/client/document?side=front", files={"file": ("d.jpg", jpeg(), "image/jpeg")}, headers=h)).status_code == 200
    assert (await c.post("/client/selfie", files={"file": ("s.jpg", jpeg((90, 80, 70)), "image/jpeg")}, headers=h)).status_code == 200
    r = await c.post("/client/phone/send", json={"phone": "+998 90 123 45 67"}, headers=h)
    assert r.status_code == 200 and r.json()["sandbox"] is True
    assert (await c.post("/client/phone/verify", json={"code": "000000"}, headers=h)).status_code == 200
    r = await c.post("/client/submit", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "processing"


async def test_health(app_client):
    assert (await app_client.get("/health")).json() == {"status": "ok"}


async def test_api_key_required(app_client):
    assert (await app_client.post("/v1/verification-sessions", json={})).status_code == 401
    r = await app_client.post("/v1/verification-sessions", json={}, headers=auth("vq_test_nope"))
    assert r.status_code == 401


async def test_full_flow_goes_to_review_without_liveness(app_client, tenant):
    c = app_client
    s = await create_session(c, tenant["test"])
    assert s["verification_url"].endswith(f"/v/{s['id']}#t={s['client_token']}")
    await complete_flow(c, s["client_token"])

    assert await process_one() is True
    r = await c.get(f"/v1/verification-sessions/{s['id']}", headers=auth(tenant["test"]))
    body = r.json()
    assert body["status"] == "review"
    assert "liveness_not_verified" in body["reasons"]
    assert "mrz_not_found" in body["reasons"]  # blank test images
    assert body["phone"] == "+998901234567"
    assert body["phone_verified"] is True
    assert body["artifacts"] == []  # images never exposed over the server API


async def test_idempotency_key_returns_same_session(app_client, tenant):
    h = {**auth(tenant["test"]), "Idempotency-Key": "abc-123"}
    a = (await app_client.post("/v1/verification-sessions", json={}, headers=h)).json()
    b = (await app_client.post("/v1/verification-sessions", json={}, headers=h)).json()
    assert a["id"] == b["id"]


async def test_tenant_isolation(app_client, tenant):
    s = await create_session(app_client, tenant["test"])
    other = await make_tenant("Other Co")
    r = await app_client.get(f"/v1/verification-sessions/{s['id']}", headers=auth(other["test"]))
    assert r.status_code == 404
    # live key of the same tenant cannot see test-mode data either
    r = await app_client.get(f"/v1/verification-sessions/{s['id']}", headers=auth(tenant["live"]))
    assert r.status_code == 404


async def test_submit_requires_all_steps(app_client, tenant):
    s = await create_session(app_client, tenant["test"])
    r = await app_client.post("/client/submit", headers=auth(s["client_token"]))
    assert r.status_code == 422
    assert set(r.json()["detail"]["missing"]) == {"document_front", "selfie", "phone"}


async def test_client_token_cannot_call_server_api(app_client, tenant):
    s = await create_session(app_client, tenant["test"])
    r = await app_client.get(f"/v1/verification-sessions/{s['id']}", headers=auth(s["client_token"]))
    assert r.status_code == 401


async def test_upload_rejects_non_image(app_client, tenant):
    s = await create_session(app_client, tenant["test"])
    r = await app_client.post(
        "/client/selfie", files={"file": ("x.jpg", b"<html>nope</html>", "image/jpeg")}, headers=auth(s["client_token"])
    )
    assert r.status_code == 422
    assert "unsupported_type" in r.json()["detail"]


async def test_otp_attempt_limit(app_client, tenant):
    s = await create_session(app_client, tenant["test"])
    h = auth(s["client_token"])
    await app_client.post("/client/phone/send", json={"phone": "+998901234567"}, headers=h)
    for _ in range(5):
        assert (await app_client.post("/client/phone/verify", json={"code": "123456"}, headers=h)).status_code == 400
    r = await app_client.post("/client/phone/verify", json={"code": "000000"}, headers=h)
    assert r.status_code == 429


async def test_otp_resend_cooldown(app_client, tenant):
    s = await create_session(app_client, tenant["test"])
    h = auth(s["client_token"])
    assert (await app_client.post("/client/phone/send", json={"phone": "+998901234567"}, headers=h)).status_code == 200
    assert (await app_client.post("/client/phone/send", json={"phone": "+998901234567"}, headers=h)).status_code == 429


async def test_invalid_phone_rejected(app_client, tenant):
    s = await create_session(app_client, tenant["test"])
    r = await app_client.post("/client/phone/send", json={"phone": "12"}, headers=auth(s["client_token"]))
    assert r.status_code == 422


async def test_cancel_blocks_further_uploads(app_client, tenant):
    s = await create_session(app_client, tenant["test"])
    assert (await app_client.post(f"/v1/verification-sessions/{s['id']}/cancel", headers=auth(tenant["test"]))).status_code == 200
    r = await app_client.post("/client/selfie", files={"file": ("s.jpg", jpeg(), "image/jpeg")}, headers=auth(s["client_token"]))
    assert r.status_code == 409


async def login(c, email):  # noqa: ANN001
    r = await c.post("/console/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"X-Veriq-Console": "1"}


async def test_console_login_and_csrf(app_client, tenant):
    c = app_client
    r = await c.post("/console/auth/login", json={"email": tenant["email"], "password": "wrong-password-123"})
    assert r.status_code == 401
    h = await login(c, tenant["email"])
    assert "httponly" in (await c.post("/console/auth/login", json={"email": tenant["email"], "password": PASSWORD})).headers["set-cookie"].lower()
    assert (await c.get("/console/me")).json()["company"] == "Anjir Pay"
    # state-changing call without CSRF header is refused
    assert (await c.post("/console/api-keys", json={"name": "x"})).status_code == 403
    r = await c.post("/console/api-keys", json={"name": "server"}, headers=h)
    assert r.status_code == 201 and r.json()["key"].startswith("vq_test_")


async def test_console_review_and_signed_webhook(app_client, tenant, monkeypatch):
    c = app_client
    h = await login(c, tenant["email"])
    wh = (await c.post("/console/webhooks", json={"url": "http://hooks.example.com/veriq", "env": "test"}, headers=h)).json()

    s = await create_session(c, tenant["test"])
    await complete_flow(c, s["client_token"])
    await process_one()  # pipeline -> review + enqueues webhook

    received = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(200)

    real = httpx.AsyncClient
    monkeypatch.setattr("veriq.services.events.httpx.AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    await process_one()  # deliver review_required webhook
    assert len(received) == 1
    evt = json.loads(received[0].content)
    assert evt["type"] == "verification.review_required"
    assert "phone" not in json.dumps(evt["data"]) or evt["data"].get("phone") is None
    assert webhooks_sig.verify(wh["secret"], received[0].content, received[0].headers["Veriq-Signature"])

    detail = (await c.get(f"/console/sessions/{s['id']}")).json()
    kinds = {a["kind"] for a in detail["artifacts"]}
    assert kinds == {"document_front", "selfie"}
    art = next(a for a in detail["artifacts"] if a["kind"] == "selfie")
    img = await c.get(f"/console/sessions/{s['id']}/artifacts/{art['id']}")
    assert img.status_code == 200 and img.content[:3] == b"\xff\xd8\xff"
    assert img.headers["cache-control"] == "no-store"

    r = await c.post(f"/console/sessions/{s['id']}/review", json={"decision": "approved", "note": "ok"}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    await process_one()
    assert json.loads(received[-1].content)["type"] == "verification.completed"

    # reviewer from another tenant can't see it
    other = await make_tenant("Other Co")
    c.cookies.clear()
    await login(c, other["email"])
    assert (await c.get(f"/console/sessions/{s['id']}")).status_code == 404


async def test_reviewer_cannot_manage_keys(app_client):
    t = await make_tenant("Rev Co", role="reviewer")
    h = await login(app_client, t["email"])
    assert (await app_client.get("/console/api-keys")).status_code == 403
    assert (await app_client.post("/console/api-keys", json={}, headers=h)).status_code == 403


async def test_revoked_key_rejected(app_client, tenant):
    h = await login(app_client, tenant["email"])
    new = (await app_client.post("/console/api-keys", json={"name": "tmp"}, headers=h)).json()
    assert (await app_client.get("/v1/verification-sessions", headers=auth(new["key"]))).status_code == 200
    assert (await app_client.delete(f"/console/api-keys/{new['id']}", headers=h)).status_code == 204
    assert (await app_client.get("/v1/verification-sessions", headers=auth(new["key"]))).status_code == 401


async def test_audit_chain_intact_and_tamper_detected(app_client, tenant):
    s = await create_session(app_client, tenant["test"])
    await app_client.get(f"/v1/verification-sessions/{s['id']}", headers=auth(tenant["test"]))
    async with db.sessionmaker()() as session:
        assert await audit.verify_chain(session) is True
        from sqlalchemy import select
        from veriq.models import AuditEvent
        ev = (await session.execute(select(AuditEvent).limit(1))).scalar_one()
        ev.action = "something.else"
        await session.commit()
        assert await audit.verify_chain(session) is False


async def test_data_encrypted_at_rest(app_client, tenant):
    from veriq.config import get_settings
    s = await create_session(app_client, tenant["test"])
    h = auth(s["client_token"])
    await app_client.post("/client/phone/send", json={"phone": "+998901234567"}, headers=h)
    raw_db = (get_settings().database_url.split("///")[1])
    with open(raw_db, "rb") as f:
        assert b"998901234567" not in f.read()


async def test_console_can_start_a_test_session_with_qr(app_client, tenant):
    c = app_client
    h = await login(c, tenant["email"])
    assert (await c.post("/console/test-sessions", json={})).status_code == 403  # CSRF header required
    r = await c.post("/console/test-sessions", json={}, headers=h)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["env"] == "test"
    assert body["verification_url"].startswith("http")
    assert "#t=" in body["verification_url"]
    assert body["qr_svg"].lstrip().startswith("<svg")
    # the session is a normal test-mode session the flow can use
    s = (await c.get(f"/console/sessions/{body['id']}")).json()
    assert s["env"] == "test" and s["status"] == "created"


async def test_verify_base_url_auto_uses_current_lan_address(app_client, tenant, monkeypatch):
    from veriq.api import server
    from veriq.config import get_settings

    monkeypatch.setattr(get_settings(), "verify_base_url", "auto")
    monkeypatch.setattr(server, "_lan_ip", lambda: "10.20.30.40")
    s = await create_session(app_client, tenant["test"])
    assert s["verification_url"].startswith("http://10.20.30.40:3000/v/")


async def test_document_type_drives_required_sides(app_client, tenant):
    c = app_client
    s = await create_session(c, tenant["test"])
    h = auth(s["client_token"])
    assert (await c.post("/client/document-type", json={"type": "spaceship"}, headers=h)).status_code == 422
    r = await c.post("/client/document-type", json={"type": "id_card"}, headers=h)
    assert r.status_code == 200
    st = (await c.get("/client/session", headers=h)).json()
    assert st["document_type"] == "id_card" and st["back_required"] is True
    await c.post("/client/document?side=front", files={"file": ("d.jpg", jpeg(), "image/jpeg")}, headers=h)
    await c.post("/client/selfie", files={"file": ("s.jpg", jpeg(), "image/jpeg")}, headers=h)
    await c.post("/client/phone/send", json={"phone": "+998901234567"}, headers=h)
    await c.post("/client/phone/verify", json={"code": "000000"}, headers=h)
    r = await c.post("/client/submit", headers=h)
    assert r.status_code == 422 and r.json()["detail"]["missing"] == ["document_back"]
    await c.post("/client/document?side=back", files={"file": ("b.jpg", jpeg(), "image/jpeg")}, headers=h)
    assert (await c.post("/client/submit", headers=h)).status_code == 200


async def test_passport_needs_no_back_side(app_client, tenant):
    c = app_client
    s = await create_session(c, tenant["test"])
    h = auth(s["client_token"])
    await c.post("/client/document-type", json={"type": "passport"}, headers=h)
    st = (await c.get("/client/session", headers=h)).json()
    assert st["back_required"] is False


async def test_idempotency_key_does_not_cross_test_and_live(app_client, tenant):
    # A test-mode key must never receive a live session (or its client token) by replaying its key.
    key = {"Idempotency-Key": "signup-42"}
    live = (await app_client.post("/v1/verification-sessions", json={}, headers={**auth(tenant["live"]), **key})).json()
    test = (await app_client.post("/v1/verification-sessions", json={}, headers={**auth(tenant["test"]), **key})).json()
    assert test["id"] != live["id"]
    assert test["env"] == "test" and live["env"] == "live"
    assert test["client_token"] != live["client_token"]


async def test_webhooks_only_receive_events_from_their_own_mode(app_client, tenant):
    from sqlalchemy import select

    from veriq.models import Job

    c = app_client
    live_hook = (await c.post("/v1/webhook-endpoints", json={"url": "http://hooks.example.com/live"},
                              headers=auth(tenant["live"]))).json()
    test_hook = (await c.post("/v1/webhook-endpoints", json={"url": "http://hooks.example.com/test"},
                              headers=auth(tenant["test"]))).json()
    s = await create_session(c, tenant["test"])
    await complete_flow(c, s["client_token"])
    await process_one()
    async with db.sessionmaker()() as session:
        targets = [j.payload["endpoint_id"] for j in (await session.execute(
            select(Job).where(Job.kind == "deliver_webhook"))).scalars()]
    assert test_hook["id"] in targets
    assert live_hook["id"] not in targets  # a test-mode decision must never reach the live integration
    # each key only sees the endpoints of its own mode
    listed = (await c.get("/v1/webhook-endpoints", headers=auth(tenant["live"]))).json()
    assert [e["id"] for e in listed] == [live_hook["id"]]


async def test_back_side_rejected_unless_document_is_two_sided(app_client, tenant):
    """Audit V1: a passport (or no type yet) has no back; accepting one lets a second
    document's MRZ ride along with the first document's face."""
    c = app_client
    s = await create_session(c, tenant["test"])
    h = auth(s["client_token"])
    back = {"file": ("b.jpg", jpeg(), "image/jpeg")}
    assert (await c.post("/client/document?side=back", files=back, headers=h)).status_code == 422
    await c.post("/client/document-type", json={"type": "passport"}, headers=h)
    assert (await c.post("/client/document?side=back", files=back, headers=h)).status_code == 422


async def test_switching_to_passport_drops_stored_back_side(app_client, tenant):
    c = app_client
    s = await create_session(c, tenant["test"])
    h = auth(s["client_token"])
    await c.post("/client/document-type", json={"type": "id_card"}, headers=h)
    r = await c.post("/client/document?side=back", files={"file": ("b.jpg", jpeg(), "image/jpeg")}, headers=h)
    assert r.status_code == 200
    await c.post("/client/document-type", json={"type": "passport"}, headers=h)
    st = (await c.get("/client/session", headers=h)).json()
    assert st["steps"]["document_back"] is False


async def test_otp_attempt_limit_holds_under_concurrency(app_client, tenant):
    """Audit V3: parallel guesses must not each read attempts=0 and all get a try."""
    import asyncio

    c = app_client
    s = await create_session(c, tenant["test"])
    h = auth(s["client_token"])
    assert (await c.post("/client/phone/send", json={"phone": "+998901234567"}, headers=h)).status_code == 200
    rs = await asyncio.gather(*[
        c.post("/client/phone/verify", json={"code": f"{100000 + i}"}, headers=h) for i in range(30)
    ])
    codes = [r.status_code for r in rs]
    assert codes.count(400) == 5, codes  # exactly 5 guesses evaluated
    assert codes.count(429) == 25, codes


async def test_otp_send_cooldown_holds_under_concurrency(app_client, tenant):
    """Audit V3 (sends): parallel sends must not all pass the cooldown / send limit."""
    import asyncio

    c = app_client
    s = await create_session(c, tenant["test"])
    h = auth(s["client_token"])
    rs = await asyncio.gather(*[
        c.post("/client/phone/send", json={"phone": "+998901234567"}, headers=h) for _ in range(10)
    ])
    codes = [r.status_code for r in rs]
    assert codes.count(200) == 1, codes


async def test_otp_resend_allowed_after_cooldown(app_client, tenant):
    """The atomic send slot must still open once the cooldown has passed."""
    import uuid
    from datetime import timedelta

    from veriq import db
    from veriq.models import VerificationSession, utcnow

    c = app_client
    s = await create_session(c, tenant["test"])
    h = auth(s["client_token"])
    assert (await c.post("/client/phone/send", json={"phone": "+998901234567"}, headers=h)).status_code == 200
    async with db.sessionmaker()() as dbs:
        row = await dbs.get(VerificationSession, uuid.UUID(s["id"]))
        row.otp_last_sent_at = utcnow() - timedelta(seconds=61)
        await dbs.commit()
    assert (await c.post("/client/phone/send", json={"phone": "+998901234567"}, headers=h)).status_code == 200


async def test_concurrent_reviews_record_one_decision(app_client, tenant):
    """Audit V4: two reviewers deciding at once must not both win (opposite webhooks)."""
    import asyncio

    from sqlalchemy import select

    from veriq import db
    from veriq.models import Job

    c = app_client
    s = await create_session(c, tenant["test"])
    await complete_flow(c, s["client_token"])
    await process_one()  # -> review
    h = await login(c, tenant["email"])
    async with db.sessionmaker()() as dbs:
        before = len((await dbs.execute(select(Job).where(Job.kind == "deliver_webhook"))).scalars().all())
    await c.post("/console/webhooks", json={"url": "http://hooks.example.com/v", "env": "test"}, headers=h)
    rs = await asyncio.gather(
        c.post(f"/console/sessions/{s['id']}/review", json={"decision": "approved"}, headers=h),
        c.post(f"/console/sessions/{s['id']}/review", json={"decision": "declined"}, headers=h),
    )
    assert sorted(r.status_code for r in rs) == [200, 409], [r.status_code for r in rs]
    async with db.sessionmaker()() as dbs:
        after = len((await dbs.execute(select(Job).where(Job.kind == "deliver_webhook"))).scalars().all())
    assert after - before == 1


async def test_upload_decodes_off_the_event_loop(app_client, tenant, monkeypatch):
    """Audit V6: decoding on the event loop let one upload freeze the API for everyone."""
    import threading

    from veriq.api import client as client_api
    from veriq.services.images import sanitize_image

    seen = {}

    def spy(data, *, max_bytes):
        seen["thread"] = threading.current_thread() is threading.main_thread()
        return sanitize_image(data, max_bytes=max_bytes)

    monkeypatch.setattr(client_api, "sanitize_image", spy)
    s = await create_session(app_client, tenant["test"])
    r = await app_client.post("/client/selfie", files={"file": ("s.jpg", jpeg(), "image/jpeg")},
                              headers=auth(s["client_token"]))
    assert r.status_code == 200
    assert seen["thread"] is False


async def test_webhook_endpoint_limit_per_mode(app_client, tenant):
    """Audit V5: unlimited endpoints let one tenant flood the shared worker."""
    c = app_client
    for i in range(5):
        r = await c.post("/v1/webhook-endpoints", json={"url": f"http://hooks.example.com/{i}"}, headers=auth(tenant["test"]))
        assert r.status_code == 201
    r = await c.post("/v1/webhook-endpoints", json={"url": "http://hooks.example.com/6"}, headers=auth(tenant["test"]))
    assert r.status_code == 409
    h = await login(c, tenant["email"])
    r = await c.post("/console/webhooks", json={"url": "http://hooks.example.com/7", "env": "test"}, headers=h)
    assert r.status_code == 409
    # the other mode has its own budget
    r = await c.post("/console/webhooks", json={"url": "http://hooks.example.com/8", "env": "live"}, headers=h)
    assert r.status_code == 201


async def test_claim_prefers_verification_over_webhook_backlog(app_client):
    """Audit V5: a webhook backlog must not delay deciding verifications."""
    from veriq import db
    from veriq.services import jobs

    async with db.sessionmaker()() as dbs:
        for _ in range(3):
            jobs.enqueue(dbs, "deliver_webhook", {"endpoint_id": "x", "event": {}})
        jobs.enqueue(dbs, "process_session", {"session_id": "y"})
        await dbs.commit()
        job = await jobs.claim(dbs)
    assert job.kind == "process_session"


async def test_successful_logins_do_not_consume_failure_budget(app_client, tenant):
    """Audit V8: only failures count; successes used to fill the shared bucket too."""
    c = app_client
    for _ in range(12):
        r = await c.post("/console/auth/login", json={"email": tenant["email"], "password": PASSWORD})
        assert r.status_code == 200


async def test_failed_logins_are_limited(app_client, tenant):
    c = app_client
    codes = [(await c.post("/console/auth/login", json={"email": tenant["email"], "password": "wrong-password-123"})).status_code
             for _ in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429


async def test_failures_on_one_account_do_not_lock_another(app_client, tenant):
    """Audit V8: behind the console proxy every user shares one IP; failures against one email
    must not block a different staff member."""
    c = app_client
    for _ in range(10):
        await c.post("/console/auth/login", json={"email": "victim@example.com", "password": "wrong-password-123"})
    r = await c.post("/console/auth/login", json={"email": tenant["email"], "password": PASSWORD})
    assert r.status_code == 200


async def test_audit_chain_rewritten_without_key_is_detected(app_client, tenant):
    """Audit V10: with plain SHA-256, anyone with database access could edit a row and
    recompute every later hash. The chain must depend on a key the database doesn't hold."""
    import hashlib
    import json as _json

    from sqlalchemy import select

    from veriq import db
    from veriq.models import AuditEvent

    await create_session(app_client, tenant["test"])
    await create_session(app_client, tenant["test"])

    def plain(prev, ev):
        payload = _json.dumps([prev, str(ev.tenant_id) if ev.tenant_id else None, ev.actor, ev.action, ev.target,
                               ev.data, audit._norm_ts(ev.created_at)], sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(payload.encode()).hexdigest()

    async with db.sessionmaker()() as s:
        rows = (await s.execute(select(AuditEvent).order_by(AuditEvent.id))).scalars().all()
        rows[0].action = "session.forged"
        prev = audit.GENESIS
        for ev in rows:  # attacker recomputes the whole chain without the key
            ev.prev_hash, ev.hash = prev, plain(prev, ev)
            prev = ev.hash
        await s.commit()
        assert await audit.verify_chain(s) is False

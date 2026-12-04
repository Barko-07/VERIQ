import json
from datetime import timedelta

import pytest

from veriq import db
from veriq.api import client as client_api
from veriq.config import get_settings
from veriq.models import VerificationSession, utcnow
from veriq.services.liveness import LivenessResult

from .test_api import auth, create_session, jpeg


class StubProvider:
    name = "veriq_basic"

    def __init__(self, status="passed"):
        self.status = status
        self.calls = 0

    def evaluate(self, steps, frames):
        self.calls += 1
        return LivenessResult(self.status, [] if self.status == "passed" else ["pose_left_not_met"], {"frames": len(frames)})

    def pick_selfie(self, frames):
        return frames[0][1]


@pytest.fixture
def liveness_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "liveness_provider", "veriq_basic")
    stub = StubProvider()
    monkeypatch.setattr(client_api, "get_liveness_provider", lambda name: stub)
    return stub


async def start(c, token):
    r = await c.post("/client/liveness/start", headers=auth(token))
    assert r.status_code == 200, r.text
    return r.json()


async def submit(c, token, challenge_id, steps, n=3):
    labels = [s for s in steps for _ in range(n)]
    files = [("frames", (f"f{i}.jpg", jpeg((100 + i, 90, 80)), "image/jpeg")) for i in range(len(labels))]
    return await c.post("/client/liveness", headers=auth(token), files=files,
                        data={"challenge_id": challenge_id, "labels": json.dumps(labels)})


async def test_session_state_reports_liveness(app_client, tenant, liveness_on):
    s = await create_session(app_client, tenant["test"])
    r = await app_client.get("/client/session", headers=auth(s["client_token"]))
    assert r.json()["liveness"] is True


async def test_liveness_disabled_by_default(app_client, tenant):
    s = await create_session(app_client, tenant["test"])
    assert (await app_client.get("/client/session", headers=auth(s["client_token"]))).json()["liveness"] is False
    r = await app_client.post("/client/liveness/start", headers=auth(s["client_token"]))
    assert r.status_code == 409 and r.json()["detail"] == "liveness_not_enabled"


async def test_liveness_start_returns_center_first(app_client, tenant, liveness_on):
    s = await create_session(app_client, tenant["test"])
    ch = await start(app_client, s["client_token"])
    assert ch["steps"][0] == "center"
    assert sorted(ch["steps"]) == ["center", "left", "right", "up"]
    assert ch["expires_in"] == 90 and len(ch["challenge_id"]) >= 16


async def test_liveness_pass_stores_selfie(app_client, tenant, liveness_on):
    s = await create_session(app_client, tenant["test"])
    tok = s["client_token"]
    ch = await start(app_client, tok)
    r = await submit(app_client, tok, ch["challenge_id"], ch["steps"])
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "passed", "reasons": [], "retry": False}
    state = (await app_client.get("/client/session", headers=auth(tok))).json()
    assert state["steps"]["selfie"] is True
    assert state["steps"]["liveness"] is True


async def test_plain_selfie_after_liveness_voids_the_pass(app_client, tenant, liveness_on):
    s = await create_session(app_client, tenant["test"])
    tok = s["client_token"]
    ch = await start(app_client, tok)
    await submit(app_client, tok, ch["challenge_id"], ch["steps"])
    r = await app_client.post("/client/selfie", files={"file": ("s.jpg", jpeg((1, 2, 3)), "image/jpeg")}, headers=auth(tok))
    assert r.status_code == 200
    state = (await app_client.get("/client/session", headers=auth(tok))).json()
    assert state["steps"]["liveness"] is False


async def test_liveness_fail_allows_retry_without_selfie(app_client, tenant, liveness_on):
    liveness_on.status = "failed"
    s = await create_session(app_client, tenant["test"])
    tok = s["client_token"]
    ch = await start(app_client, tok)
    body = (await submit(app_client, tok, ch["challenge_id"], ch["steps"])).json()
    assert body["status"] == "failed" and body["retry"] is True
    state = (await app_client.get("/client/session", headers=auth(tok))).json()
    assert state["steps"]["selfie"] is False


async def test_liveness_challenge_single_use(app_client, tenant, liveness_on):
    s = await create_session(app_client, tenant["test"])
    tok = s["client_token"]
    ch = await start(app_client, tok)
    assert (await submit(app_client, tok, ch["challenge_id"], ch["steps"])).status_code == 200
    r = await submit(app_client, tok, ch["challenge_id"], ch["steps"])
    assert r.status_code == 409 and r.json()["detail"] == "challenge_used"


async def test_liveness_challenge_mismatch(app_client, tenant, liveness_on):
    s = await create_session(app_client, tenant["test"])
    tok = s["client_token"]
    ch = await start(app_client, tok)
    r = await submit(app_client, tok, "not-the-challenge", ch["steps"])
    assert r.status_code == 409 and r.json()["detail"] == "challenge_mismatch"


async def test_liveness_challenge_expired(app_client, tenant, liveness_on):
    s = await create_session(app_client, tenant["test"])
    tok = s["client_token"]
    ch = await start(app_client, tok)
    async with db.sessionmaker()() as dbs:
        row = await dbs.get(VerificationSession, __import__("uuid").UUID(s["id"]))
        row.liveness_state = {**row.liveness_state, "issued_at": (utcnow() - timedelta(seconds=120)).isoformat()}
        await dbs.commit()
    r = await submit(app_client, tok, ch["challenge_id"], ch["steps"])
    assert r.status_code == 410 and r.json()["detail"] == "challenge_expired"


async def test_liveness_label_count_must_match(app_client, tenant, liveness_on):
    s = await create_session(app_client, tenant["test"])
    tok = s["client_token"]
    ch = await start(app_client, tok)
    files = [("frames", ("f.jpg", jpeg(), "image/jpeg"))] * 3
    r = await app_client.post("/client/liveness", headers=auth(tok), files=files,
                              data={"challenge_id": ch["challenge_id"], "labels": json.dumps(["center"])})
    assert r.status_code == 422


async def test_liveness_attempts_limit(app_client, tenant, liveness_on):
    s = await create_session(app_client, tenant["test"])
    tok = s["client_token"]
    for _ in range(3):
        await start(app_client, tok)
    r = await app_client.post("/client/liveness/start", headers=auth(tok))
    assert r.status_code == 429 and r.json()["detail"] == "liveness_attempts_exceeded"


# --- review fixes -------------------------------------------------------------

async def test_selfie_swapped_during_evaluation_does_not_count(app_client, tenant, liveness_on, monkeypatch):
    """Review finding: a plain selfie uploaded while liveness is being evaluated replaced the
    live selfie, yet the stored result still said passed."""
    import uuid

    from veriq.services import pipeline
    from veriq.services.face import FaceResult
    from veriq.worker import process_one

    from .test_pipeline_fraud import good_mrz

    monkeypatch.setattr(pipeline, "_read", lambda images, declared: (good_mrz(), FaceResult(True, 1, 0.8), None))
    s = await create_session(app_client, tenant["test"], external_ref="swap")
    tok = s["client_token"]
    h = auth(tok)
    await app_client.post("/client/document?side=front", files={"file": ("d.jpg", jpeg(), "image/jpeg")}, headers=h)
    ch = await start(app_client, tok)
    assert (await submit(app_client, tok, ch["challenge_id"], ch["steps"])).json()["status"] == "passed"
    async with db.sessionmaker()() as dbs:
        passed = dict((await dbs.get(VerificationSession, uuid.UUID(s["id"]))).liveness_state)
    # The attacker's photo lands; in the race, the "passed" result is written after it.
    await app_client.post("/client/selfie", files={"file": ("x.jpg", jpeg((1, 1, 1)), "image/jpeg")}, headers=h)
    async with db.sessionmaker()() as dbs:
        row = await dbs.get(VerificationSession, uuid.UUID(s["id"]))
        row.liveness_state = passed
        await dbs.commit()
    await app_client.post("/client/phone/send", json={"phone": "+998 90 123 45 67"}, headers=h)
    await app_client.post("/client/phone/verify", json={"code": "000000"}, headers=h)
    assert (await app_client.post("/client/submit", headers=h)).status_code == 200
    assert await process_one() is True
    body = (await app_client.get(f"/v1/verification-sessions/{s['id']}", headers=auth(tenant["test"]))).json()
    assert body["status"] == "review"
    assert "liveness_not_verified" in body["reasons"]


async def test_start_during_evaluation_does_not_roll_back_attempts(app_client, tenant, liveness_on):
    """Review finding: the submit wrote back its stale copy of liveness_state, undoing a
    concurrent /start (attempts counter and challenge)."""
    import asyncio

    s = await create_session(app_client, tenant["test"])
    tok = s["client_token"]
    loop = asyncio.get_running_loop()

    def evaluate_with_concurrent_start(steps, frames):
        fut = asyncio.run_coroutine_threadsafe(app_client.post("/client/liveness/start", headers=auth(tok)), loop)
        fut.result(timeout=30)
        return LivenessResult("failed", ["pose_left_not_met"], {})

    liveness_on.evaluate = evaluate_with_concurrent_start
    ch = await start(app_client, tok)          # attempt 1
    await submit(app_client, tok, ch["challenge_id"], ch["steps"])  # attempt 2 started inside
    await start(app_client, tok)               # attempt 3
    r = await app_client.post("/client/liveness/start", headers=auth(tok))
    assert r.status_code == 429 and r.json()["detail"] == "liveness_attempts_exceeded"


async def test_plain_selfie_keeps_a_failed_result(app_client, tenant, liveness_on, monkeypatch):
    """Review finding: posting a photo wiped a failed liveness result (a decline) into review."""
    from veriq.services import pipeline
    from veriq.services.face import FaceResult
    from veriq.worker import process_one

    from .test_pipeline_fraud import good_mrz

    monkeypatch.setattr(pipeline, "_read", lambda images, declared: (good_mrz(), FaceResult(True, 1, 0.8), None))
    liveness_on.status = "failed"
    s = await create_session(app_client, tenant["test"], external_ref="wipe")
    tok = s["client_token"]
    h = auth(tok)
    await app_client.post("/client/document?side=front", files={"file": ("d.jpg", jpeg(), "image/jpeg")}, headers=h)
    ch = await start(app_client, tok)
    await submit(app_client, tok, ch["challenge_id"], ch["steps"])
    await app_client.post("/client/selfie", files={"file": ("x.jpg", jpeg((1, 1, 1)), "image/jpeg")}, headers=h)
    await app_client.post("/client/phone/send", json={"phone": "+998 90 123 45 67"}, headers=h)
    await app_client.post("/client/phone/verify", json={"code": "000000"}, headers=h)
    await app_client.post("/client/submit", headers=h)
    assert await process_one() is True
    body = (await app_client.get(f"/v1/verification-sessions/{s['id']}", headers=auth(tenant["test"]))).json()
    assert body["status"] == "declined"
    assert "liveness_failed" in body["reasons"]


async def test_last_failed_attempt_declines_the_session(app_client, tenant, liveness_on):
    """Review finding: after 3 failed attempts the session hung in_progress with no event."""
    liveness_on.status = "failed"
    s = await create_session(app_client, tenant["test"], external_ref="three-strikes")
    tok = s["client_token"]
    for i in range(3):
        ch = await start(app_client, tok)
        body = (await submit(app_client, tok, ch["challenge_id"], ch["steps"])).json()
        assert body["retry"] is (i < 2)
    r = (await app_client.get(f"/v1/verification-sessions/{s['id']}", headers=auth(tenant["test"]))).json()
    assert r["status"] == "declined"
    assert r["reasons"] == ["liveness_failed"]

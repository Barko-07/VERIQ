"""Session creation as an integrator (Anjir Pay backend) uses it: language, idempotency."""

import asyncio

from .test_api import auth


async def _post(c, key, body, idem=None):  # noqa: ANN001
    h = auth(key) | ({"Idempotency-Key": idem} if idem else {})
    return await c.post("/v1/verification-sessions", json=body, headers=h)


async def test_language_goes_into_the_verification_url(app_client, tenant):
    r = await _post(app_client, tenant["test"], {"external_ref": "u1", "language": "ru"})
    assert r.status_code == 201, r.text
    url = r.json()["verification_url"]
    assert "?lang=ru#t=" in url
    assert r.json()["language"] == "ru"


async def test_language_is_optional_and_validated(app_client, tenant):
    r = await _post(app_client, tenant["test"], {"external_ref": "u1"})
    assert "?lang=" not in r.json()["verification_url"]
    r = await _post(app_client, tenant["test"], {"external_ref": "u1", "language": "fr"})
    assert r.status_code == 422


async def test_idempotent_replay_keeps_the_language(app_client, tenant):
    body = {"external_ref": "u2", "language": "en"}
    a = (await _post(app_client, tenant["test"], body, "k-lang")).json()
    b = (await _post(app_client, tenant["test"], body, "k-lang")).json()
    assert a["id"] == b["id"] and "?lang=en#t=" in b["verification_url"]


async def test_idempotency_key_reused_with_another_body_is_rejected(app_client, tenant):
    """Audit V17: a reused key with a different request must not silently return the old session."""
    a = await _post(app_client, tenant["test"], {"external_ref": "user-1"}, "k-1")
    assert a.status_code == 201
    b = await _post(app_client, tenant["test"], {"external_ref": "user-2"}, "k-1")
    assert b.status_code == 409 and b.json()["detail"] == "idempotency_key_reused"


async def test_concurrent_idempotent_creates_return_one_session(app_client, tenant):
    """Audit V17: parallel retries with one key returned 500 on the unique constraint."""
    rs = await asyncio.gather(*[_post(app_client, tenant["test"], {"external_ref": "u3"}, "k-par") for _ in range(6)])
    assert {r.status_code for r in rs} == {201}, [r.text for r in rs]
    assert len({r.json()["id"] for r in rs}) == 1


async def test_lost_idempotency_race_returns_the_winner(app_client, tenant, monkeypatch):
    """Force the race: the lookup misses, the insert hits the unique constraint."""
    from veriq.api import server

    first = await _post(app_client, tenant["test"], {"external_ref": "u4"}, "k-race")
    real = server._by_idempotency_key
    calls = {"n": 0}

    async def miss_once(db, tenant_id, env, key):  # noqa: ANN001
        calls["n"] += 1
        return None if calls["n"] == 1 else await real(db, tenant_id, env, key)

    monkeypatch.setattr(server, "_by_idempotency_key", miss_once)
    again = await _post(app_client, tenant["test"], {"external_ref": "u4"}, "k-race")
    assert again.status_code == 201 and again.json()["id"] == first.json()["id"]
    other = await _post(app_client, tenant["test"], {"external_ref": "u5"}, "k-race")
    assert other.status_code == 409

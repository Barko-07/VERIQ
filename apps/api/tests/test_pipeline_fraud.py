"""Pipeline: liveness result, document fraud checks, reuse detection and the auto-approve gate.
OCR and face matching are replaced by a stub, so these tests need no model files."""

import json
from datetime import date

import pytest

from veriq.api import client as client_api
from veriq.config import get_settings
from veriq.mrz import MRZResult
from veriq.services import pipeline
from veriq.services.face import FaceResult
from veriq.worker import process_one

from .conftest import make_tenant
from .test_api import auth, create_session, jpeg
from .test_liveness_api import StubProvider


def good_mrz(**kw) -> MRZResult:
    base = dict(
        format="TD3", document_type="P", issuing_country="UZB", surname="TOSHMATOV", given_names="ALISHER",
        document_number="AA1234567", nationality="UZB", birth_date=date(1995, 7, 15), sex="M",
        expiry_date=date(2033, 1, 1), personal_number="31507951234567", raw=[], checks={"all": True},
    )
    base.update(kw)
    return MRZResult(**base)


@pytest.fixture
def stub_read(monkeypatch):
    box = {"mrz": good_mrz(), "sides": None}
    monkeypatch.setattr(pipeline, "_read", lambda images, declared: (box["mrz"], FaceResult(True, 1, 0.8), box["sides"]))
    return box


@pytest.fixture
def liveness_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "liveness_provider", "veriq_basic")
    stub = StubProvider()
    monkeypatch.setattr(client_api, "get_liveness_provider", lambda name: stub)
    return stub


async def run_flow(c, key, external_ref="user-1", live=True):
    s = await create_session(c, key, external_ref=external_ref)
    h = auth(s["client_token"])
    assert (await c.post("/client/document?side=front", files={"file": ("d.jpg", jpeg(), "image/jpeg")}, headers=h)).status_code == 200
    if live:
        ch = (await c.post("/client/liveness/start", headers=h)).json()
        labels = [st for st in ch["steps"] for _ in range(3)]
        files = [("frames", (f"f{i}.jpg", jpeg((100 + i, 90, 80)), "image/jpeg")) for i in range(len(labels))]
        r = await c.post("/client/liveness", headers=h, files=files,
                         data={"challenge_id": ch["challenge_id"], "labels": json.dumps(labels)})
        assert r.json()["status"] == "passed"
    else:
        assert (await c.post("/client/selfie", files={"file": ("s.jpg", jpeg((9, 9, 9)), "image/jpeg")}, headers=h)).status_code == 200
    await c.post("/client/phone/send", json={"phone": "+998 90 123 45 67"}, headers=h)
    await c.post("/client/phone/verify", json={"code": "000000"}, headers=h)
    assert (await c.post("/client/submit", headers=h)).status_code == 200
    assert await process_one() is True
    return (await c.get(f"/v1/verification-sessions/{s['id']}", headers=auth(key))).json()


async def test_auto_approve_on_in_test(app_client, tenant, stub_read, liveness_on):
    body = await run_flow(app_client, tenant["test"])
    assert body["status"] == "approved", body["reasons"]
    assert body["scores"]["liveness_provider"] == "veriq_basic"


async def test_auto_approve_disabled_in_live(app_client, tenant, stub_read, liveness_on, monkeypatch):
    body = await run_flow_live(app_client, tenant["live"], monkeypatch)
    assert body["status"] == "review"
    assert body["reasons"] == ["auto_approve_disabled"]


async def run_flow_live(c, key, monkeypatch):
    """Live sessions send a real SMS code: stub the SMS provider and capture the code."""
    sent = {}

    class FakeSms:
        async def send(self, phone, text):
            sent["code"] = text.split()[3].rstrip(".")

    monkeypatch.setattr(client_api, "get_sms_provider", lambda settings: FakeSms())
    s = await create_session(c, key, external_ref="live-1")
    h = auth(s["client_token"])
    await c.post("/client/document?side=front", files={"file": ("d.jpg", jpeg(), "image/jpeg")}, headers=h)
    ch = (await c.post("/client/liveness/start", headers=h)).json()
    labels = [st for st in ch["steps"] for _ in range(3)]
    files = [("frames", (f"f{i}.jpg", jpeg((100 + i, 90, 80)), "image/jpeg")) for i in range(len(labels))]
    await c.post("/client/liveness", headers=h, files=files, data={"challenge_id": ch["challenge_id"], "labels": json.dumps(labels)})
    assert (await c.post("/client/phone/send", json={"phone": "+998 90 123 45 67"}, headers=h)).status_code == 200
    assert (await c.post("/client/phone/verify", json={"code": sent["code"]}, headers=h)).status_code == 200
    assert (await c.post("/client/submit", headers=h)).status_code == 200
    assert await process_one() is True
    return (await c.get(f"/v1/verification-sessions/{s['id']}", headers=auth(key))).json()


async def test_plain_selfie_never_auto_approves(app_client, tenant, stub_read, liveness_on):
    body = await run_flow(app_client, tenant["test"], live=False)
    assert body["status"] == "review"
    assert "liveness_not_verified" in body["reasons"]


async def test_pinfl_mismatch_goes_to_review(app_client, tenant, stub_read, liveness_on):
    stub_read["mrz"] = good_mrz(birth_date=date(1995, 7, 16))
    body = await run_flow(app_client, tenant["test"])
    assert body["status"] == "review"
    assert "pinfl_birth_date_mismatch" in body["reasons"]
    assert "pinfl_birth_date_mismatch" in body["scores"]["fraud_reasons"]


async def test_document_reuse_flagged(app_client, tenant, stub_read, liveness_on):
    first = await run_flow(app_client, tenant["test"], external_ref="user-1")
    assert first["status"] == "approved"
    second = await run_flow(app_client, tenant["test"], external_ref="user-2")
    assert second["status"] == "review"
    assert "document_used_by_other_user" in second["reasons"]


async def test_same_user_retry_is_not_reuse(app_client, tenant, stub_read, liveness_on):
    await run_flow(app_client, tenant["test"], external_ref="user-1")
    again = await run_flow(app_client, tenant["test"], external_ref="user-1")
    assert again["status"] == "approved", again["reasons"]


async def test_reuse_is_per_tenant(app_client, tenant, stub_read, liveness_on):
    await run_flow(app_client, tenant["test"], external_ref="user-1")
    other = await make_tenant("Other Co")
    body = await run_flow(app_client, other["test"], external_ref="user-2")
    assert body["status"] == "approved", body["reasons"]


async def test_reuse_flagged_when_external_ref_missing(app_client, tenant, stub_read, liveness_on):
    """Review finding: NULL IS DISTINCT FROM NULL is false, so sessions without external_ref
    were never compared."""
    first = await run_flow(app_client, tenant["test"], external_ref=None)
    assert first["status"] == "approved"
    second = await run_flow(app_client, tenant["test"], external_ref=None)
    assert "document_used_by_other_user" in second["reasons"]


async def test_front_back_mismatch_goes_to_review(app_client, tenant, stub_read, liveness_on):
    """Audit V1: the back's MRZ must belong to the card whose front face was matched."""
    stub_read["sides"] = False
    body = await run_flow(app_client, tenant["test"])  # test mode: auto-approve is on
    assert body["status"] == "review"
    assert "document_sides_mismatch" in body["reasons"]


def _jpeg_bytes():
    from .test_api import jpeg
    return jpeg()


def test_read_passport_uses_front_mrz_only(monkeypatch):
    """Audit V1: a back image must never supply the MRZ of a single-sided document."""
    seen = {}

    def fake_analyze(imgs):
        seen["n"] = len(imgs)
        from veriq.services.document import DocumentResult
        return DocumentResult(None)

    class Eng:
        def compare(self, a, b):
            return FaceResult(True, 1, 0.9)

    monkeypatch.setattr(pipeline, "analyze_document", fake_analyze)
    monkeypatch.setattr(pipeline, "get_face_engine", lambda d: Eng())
    imgs = {"document_front": _jpeg_bytes(), "document_back": _jpeg_bytes(), "selfie": _jpeg_bytes()}
    m, face, sides = pipeline._read(imgs, "passport")
    assert seen["n"] == 1 and sides is None


def test_read_id_card_checks_front_against_mrz(monkeypatch):
    calls = {}

    def fake_analyze(imgs):
        from veriq.services.document import DocumentResult
        return DocumentResult(good_mrz(document_type="I", document_number="AD1234567"))

    class Eng:
        def compare(self, a, b):
            return FaceResult(True, 1, 0.9)

    def fake_match(front, m):
        calls["number"] = m.document_number
        return False

    monkeypatch.setattr(pipeline, "analyze_document", fake_analyze)
    monkeypatch.setattr(pipeline, "get_face_engine", lambda d: Eng())
    monkeypatch.setattr(pipeline, "front_matches_mrz", fake_match)
    imgs = {"document_front": _jpeg_bytes(), "document_back": _jpeg_bytes(), "selfie": _jpeg_bytes()}
    _, _, sides = pipeline._read(imgs, "id_card")
    assert sides is False and calls["number"] == "AD1234567"


async def test_tenant_country_list_enforced(app_client, tenant, stub_read, liveness_on):
    """Audit V11: a tenant that only serves Uzbekistan gets non-UZB documents in review."""
    import uuid

    from veriq import db
    from veriq.models import Tenant

    async with db.sessionmaker()() as s:
        t = await s.get(Tenant, uuid.UUID(str(tenant["tenant_id"])))
        t.settings = {**(t.settings or {}), "accepted_countries": ["UZB"]}
        await s.commit()
    stub_read["mrz"] = good_mrz(issuing_country="KAZ", nationality="KAZ")
    body = await run_flow(app_client, tenant["test"])
    assert body["status"] == "review"
    assert "country_not_accepted" in body["reasons"]

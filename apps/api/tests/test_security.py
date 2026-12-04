import os
import time

import pytest

from veriq.security import crypto, keys, otp, webhooks_sig


MASTER = os.urandom(32)


def test_envelope_roundtrip():
    wrapped = crypto.new_wrapped_dek(MASTER)
    blob = crypto.encrypt(MASTER, wrapped, b"secret passport image", aad=b"artifact:1")
    assert b"secret passport image" not in blob
    assert crypto.decrypt(MASTER, wrapped, blob, aad=b"artifact:1") == b"secret passport image"


def test_envelope_wrong_aad_rejected():
    wrapped = crypto.new_wrapped_dek(MASTER)
    blob = crypto.encrypt(MASTER, wrapped, b"x", aad=b"artifact:1")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(MASTER, wrapped, blob, aad=b"artifact:2")


def test_envelope_wrong_master_rejected():
    wrapped = crypto.new_wrapped_dek(MASTER)
    blob = crypto.encrypt(MASTER, wrapped, b"x", aad=b"a")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(os.urandom(32), wrapped, blob, aad=b"a")


def test_tampered_ciphertext_rejected():
    wrapped = crypto.new_wrapped_dek(MASTER)
    blob = bytearray(crypto.encrypt(MASTER, wrapped, b"hello world", aad=b"a"))
    blob[-1] ^= 0x01
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(MASTER, wrapped, bytes(blob), aad=b"a")


def test_api_key_format_and_verify():
    raw, prefix, digest = keys.generate_api_key("test", pepper=b"p" * 32)
    assert raw.startswith("vq_test_")
    assert prefix == raw[:16]
    assert raw not in digest
    assert keys.hash_api_key(raw, pepper=b"p" * 32) == digest
    assert keys.hash_api_key(raw, pepper=b"q" * 32) != digest


def test_api_key_live_env():
    raw, _, _ = keys.generate_api_key("live", pepper=b"p" * 32)
    assert raw.startswith("vq_live_")
    with pytest.raises(ValueError):
        keys.generate_api_key("prod", pepper=b"p" * 32)


def test_otp_generate_and_verify():
    code = otp.generate_code()
    assert len(code) == 6 and code.isdigit()
    h = otp.hash_code(code, key=b"k" * 32, context="sess1")
    assert otp.verify_code(code, h, key=b"k" * 32, context="sess1")
    assert not otp.verify_code(code, h, key=b"k" * 32, context="sess2")
    assert not otp.verify_code("000000" if code != "000000" else "111111", h, key=b"k" * 32, context="sess1")


def test_webhook_signature():
    secret = "whsec_abc"
    body = b'{"type":"verification.completed"}'
    ts = int(time.time())
    header = webhooks_sig.sign(secret, body, ts)
    assert header.startswith(f"t={ts},v1=")
    assert webhooks_sig.verify(secret, body, header, tolerance=300)
    assert not webhooks_sig.verify(secret, body + b" ", header, tolerance=300)
    old = webhooks_sig.sign(secret, body, ts - 1000)
    assert not webhooks_sig.verify(secret, body, old, tolerance=300)


def _keys() -> dict:
    import base64
    import os
    return {n: base64.urlsafe_b64encode(os.urandom(32)).decode()
            for n in ("master_key", "api_key_pepper", "token_secret", "otp_key")}


def test_settings_require_explicit_env(monkeypatch):
    """Audit V7: a missing VERIQ_ENV must not silently mean 'development'."""
    import pydantic

    from veriq.config import Settings
    monkeypatch.delenv("VERIQ_ENV", raising=False)
    with pytest.raises(pydantic.ValidationError):
        Settings(_env_file=None, **_keys())


def test_production_refuses_sqlite(monkeypatch):
    from veriq.config import Settings
    monkeypatch.delenv("VERIQ_DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="sqlite"):
        Settings(_env_file=None, env="production", sms_provider="eskiz", **_keys())


def test_rejects_huge_pixel_count_before_decoding():
    """Audit V6: a small, highly compressed file with ~30 MP must be refused from its header."""
    import io

    from PIL import Image

    from veriq.services.images import ImageRejected, sanitize_image
    buf = io.BytesIO()
    Image.new("1", (6000, 5000)).save(buf, "PNG")
    assert len(buf.getvalue()) < 1_000_000
    with pytest.raises(ImageRejected, match="image_too_large"):
        sanitize_image(buf.getvalue(), max_bytes=10 * 2**20)


async def test_openapi_hidden_in_production(monkeypatch):
    """Audit V14: /docs was off in production but the full schema stayed public."""
    import httpx

    from veriq.config import get_settings
    from veriq.main import create_app
    monkeypatch.setattr(get_settings(), "env", "production")
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/openapi.json")).status_code == 404
        assert (await c.get("/docs")).status_code == 404

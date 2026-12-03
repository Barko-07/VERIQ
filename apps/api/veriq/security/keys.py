"""API keys: `vq_<env>_<random>`. Only an HMAC-SHA256 digest (with a server pepper) is stored."""

from __future__ import annotations

import hashlib
import hmac
import secrets

ENVIRONMENTS = ("test", "live")


def hash_api_key(raw: str, *, pepper: bytes) -> str:
    return hmac.new(pepper, raw.encode(), hashlib.sha256).hexdigest()


def generate_api_key(env: str, *, pepper: bytes) -> tuple[str, str, str]:
    """Return (raw_key, display_prefix, digest). Show raw_key to the user once."""
    if env not in ENVIRONMENTS:
        raise ValueError(f"env must be one of {ENVIRONMENTS}")
    raw = f"vq_{env}_{secrets.token_urlsafe(32)}"
    return raw, raw[:16], hash_api_key(raw, pepper=pepper)


def generate_secret(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(32)}"

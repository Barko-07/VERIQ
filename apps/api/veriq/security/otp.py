"""One-time codes. Codes are stored only as an HMAC bound to the session (context)."""

from __future__ import annotations

import hashlib
import hmac
import secrets


def generate_code(digits: int = 6) -> str:
    return f"{secrets.randbelow(10**digits):0{digits}d}"


def hash_code(code: str, *, key: bytes, context: str) -> str:
    return hmac.new(key, f"{context}:{code}".encode(), hashlib.sha256).hexdigest()


def verify_code(code: str, digest: str, *, key: bytes, context: str) -> bool:
    return hmac.compare_digest(hash_code(code, key=key, context=context), digest)

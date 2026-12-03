"""Webhook signatures: header `Veriq-Signature: t=<unix>,v1=<hex hmac-sha256("<t>.<body>")>`."""

from __future__ import annotations

import hashlib
import hmac
import time


def _mac(secret: str, body: bytes, ts: int) -> str:
    return hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


def sign(secret: str, body: bytes, ts: int | None = None) -> str:
    ts = int(time.time()) if ts is None else ts
    return f"t={ts},v1={_mac(secret, body, ts)}"


def verify(secret: str, body: bytes, header: str, *, tolerance: int = 300) -> bool:
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        ts = int(parts["t"])
    except (ValueError, KeyError):
        return False
    if abs(time.time() - ts) > tolerance:
        return False
    return hmac.compare_digest(_mac(secret, body, ts), parts.get("v1", ""))

"""Tenant-scoped encryption helpers (thin layer over security.crypto)."""

from __future__ import annotations

import json

from ..config import get_settings
from ..models import Tenant
from ..security import crypto


def seal(tenant: Tenant, data: bytes, aad: str) -> bytes:
    return crypto.encrypt(get_settings().master_key_bytes, tenant.wrapped_dek, data, aad=aad.encode())


def open_(tenant: Tenant, blob: bytes, aad: str) -> bytes:
    return crypto.decrypt(get_settings().master_key_bytes, tenant.wrapped_dek, blob, aad=aad.encode())


def seal_json(tenant: Tenant, obj, aad: str) -> bytes:  # noqa: ANN001
    return seal(tenant, json.dumps(obj, separators=(",", ":")).encode(), aad)


def open_json(tenant: Tenant, blob: bytes | None, aad: str):  # noqa: ANN201
    return None if blob is None else json.loads(open_(tenant, blob, aad))

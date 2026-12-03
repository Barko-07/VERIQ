"""Webhook events. Payloads never contain PII: the client fetches details with its API key."""

from __future__ import annotations

import json
import time
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Tenant, VerificationSession, WebhookEndpoint
from ..security import netcheck, webhooks_sig
from . import jobs, vault


async def emit(db: AsyncSession, s: VerificationSession, event_type: str) -> None:
    event = {
        "id": f"evt_{uuid.uuid4().hex}",
        "type": event_type,
        "created": int(time.time()),
        "data": {
            "session_id": str(s.id),
            "status": s.status,
            "decision": s.decision,
            "reasons": s.reasons,
            "external_ref": s.external_ref,
            "env": s.env,
        },
    }
    endpoints = (
        await db.execute(
            select(WebhookEndpoint).where(
                WebhookEndpoint.tenant_id == s.tenant_id,
                WebhookEndpoint.env == s.env,  # a test-mode decision must never reach a live integration
                WebhookEndpoint.enabled,
            )
        )
    ).scalars()
    for ep in endpoints:
        jobs.enqueue(db, "deliver_webhook", {"endpoint_id": str(ep.id), "event": event})


async def deliver(db: AsyncSession, payload: dict) -> None:
    ep = await db.get(WebhookEndpoint, uuid.UUID(payload["endpoint_id"]))
    if ep is None or not ep.enabled:
        return
    tenant = await db.get(Tenant, ep.tenant_id)
    secret = vault.open_(tenant, ep.secret_enc, f"webhook:{ep.id}").decode()
    settings = get_settings()
    netcheck.validate_webhook_url(ep.url, production=settings.is_production)
    body = json.dumps(payload["event"], separators=(",", ":")).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Veriq-Webhooks/1.0",
        "Veriq-Signature": webhooks_sig.sign(secret, body),
        "Veriq-Event-Id": payload["event"]["id"],
    }
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        r = await client.post(ep.url, content=body, headers=headers)
    if not 200 <= r.status_code < 300:
        raise RuntimeError(f"webhook endpoint returned {r.status_code}")

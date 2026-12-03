"""SMS delivery. Console provider for development; Eskiz.uz for Uzbekistan."""

from __future__ import annotations

import logging
import time
from typing import Protocol

import httpx

log = logging.getLogger("veriq.sms")


class SmsError(Exception):
    pass


class SmsProvider(Protocol):
    async def send(self, phone_e164: str, text: str) -> None: ...


class ConsoleSms:
    """DEVELOPMENT ONLY: prints the message. Refused in production by config."""

    async def send(self, phone_e164: str, text: str) -> None:
        log.warning("[DEV SMS] to %s: %s", phone_e164, text)


class EskizSms:
    """Eskiz.uz (notify.eskiz.uz). Not yet tested against the live API: verify before launch."""

    BASE = "https://notify.eskiz.uz/api"

    def __init__(self, email: str, password: str, sender: str):
        self._email, self._password, self._sender = email, password, sender
        self._token: str | None = None
        self._token_at = 0.0

    async def _auth(self, client: httpx.AsyncClient) -> str:
        if self._token and time.time() - self._token_at < 20 * 24 * 3600:
            return self._token
        r = await client.post(f"{self.BASE}/auth/login", data={"email": self._email, "password": self._password})
        if r.status_code != 200:
            raise SmsError(f"eskiz auth failed: {r.status_code}")
        self._token, self._token_at = r.json()["data"]["token"], time.time()
        return self._token

    async def send(self, phone_e164: str, text: str) -> None:
        async with httpx.AsyncClient(timeout=10) as client:
            token = await self._auth(client)
            r = await client.post(
                f"{self.BASE}/message/sms/send",
                headers={"Authorization": f"Bearer {token}"},
                data={"mobile_phone": phone_e164.lstrip("+"), "message": text, "from": self._sender},
            )
        if r.status_code >= 300:
            raise SmsError(f"eskiz send failed: {r.status_code}")


def get_sms_provider(settings) -> SmsProvider:  # noqa: ANN001
    if settings.sms_provider == "console":
        return ConsoleSms()
    if settings.sms_provider == "eskiz":
        return EskizSms(settings.eskiz_email, settings.eskiz_password, settings.eskiz_sender)
    raise ValueError(f"unknown sms provider {settings.sms_provider}")

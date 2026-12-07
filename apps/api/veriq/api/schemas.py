from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator

E164 = re.compile(r"^\+[1-9]\d{7,14}$")


class SessionCreate(BaseModel):
    external_ref: str | None = Field(None, max_length=200, description="Your user id")
    redirect_url: HttpUrl | None = None
    require_phone: bool = True
    language: Literal["uz", "ru", "en"] | None = Field(None, description="Page language; the user can still switch")


class SessionCreated(BaseModel):
    id: uuid.UUID
    status: str
    env: str
    client_token: str
    verification_url: str
    expires_at: datetime
    language: str | None = None


class SessionOut(BaseModel):
    id: uuid.UUID
    status: str
    env: str
    external_ref: str | None
    document_type: str | None = None
    decision: str | None
    reasons: list[str]
    scores: dict
    phone_verified: bool
    created_at: datetime
    completed_at: datetime | None


class SessionDetail(SessionOut):
    document: dict | None = None
    phone: str | None = None
    review_note: str | None = None
    artifacts: list[dict] = []


class PhoneSend(BaseModel):
    phone: str

    @field_validator("phone")
    @classmethod
    def _e164(cls, v: str) -> str:
        v = re.sub(r"[\s\-()]", "", v)
        if not v.startswith("+"):
            v = "+" + v
        if not E164.match(v):
            raise ValueError("phone must be in international format, e.g. +998901234567")
        return v


class PhoneVerify(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")


class WebhookCreate(BaseModel):
    url: str = Field(max_length=2000)
    env: Literal["test", "live"] = "live"  # console only; the server API uses the key's own mode


class ReviewIn(BaseModel):
    # resubmission_required: the evidence is unusable (blur, glare, wrong document); the
    # integrator starts a new session for the same user.
    decision: Literal["approved", "declined", "resubmission_required"]
    note: str = Field("", max_length=2000)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class ApiKeyCreate(BaseModel):
    name: str = Field("", max_length=100)
    env: Literal["test", "live"] = "test"


DocumentType = Literal["passport", "id_card", "driving_licence", "residence_permit"]
BACK_REQUIRED = {"id_card", "driving_licence", "residence_permit"}


class DocumentTypeIn(BaseModel):
    type: DocumentType

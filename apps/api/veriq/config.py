from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

API_ROOT = Path(__file__).resolve().parent.parent


def _b64key(v: str, name: str) -> bytes:
    try:
        raw = base64.urlsafe_b64decode(v + "=" * (-len(v) % 4))
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"{name} must be urlsafe base64") from e
    if len(raw) != 32:
        raise ValueError(f"{name} must decode to 32 bytes")
    return raw


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VERIQ_", env_file=".env", extra="ignore")

    # Required, no default (audit V7): a forgotten VERIQ_ENV must not silently turn off the
    # production protections (Secure cookie, HSTS, SSRF check, no console SMS, no /docs).
    env: str = Field(..., description="development | production | test")
    database_url: str = f"sqlite+aiosqlite:///{(API_ROOT / 'veriq-dev.db').as_posix()}"
    storage_dir: Path = API_ROOT / "storage"
    models_dir: Path = API_ROOT / "models"

    # 32-byte keys, urlsafe base64. Generate with: python -m veriq.cli gen-keys
    master_key: str = Field(..., description="Wraps per-tenant data keys")
    api_key_pepper: str = Field(..., description="HMAC pepper for API key digests")
    token_secret: str = Field(..., description="Signs client and console tokens")
    otp_key: str = Field(..., description="HMAC key for OTP digests")

    verify_base_url: str = "http://localhost:3000"
    console_origin: str = "http://localhost:3001"
    session_ttl_minutes: int = 60
    console_session_hours: int = 8
    retention_days: int = 30  # images
    # Personal data in the database (name, document data, phone, reviewer note) of finished
    # sessions. Defaults to retention_days. Integrators keep their own copy for AML duties.
    pii_retention_days: int | None = None
    max_upload_mb: int = 10

    sms_provider: str = "console"  # console | eskiz
    eskiz_email: str = ""
    eskiz_password: str = ""
    eskiz_sender: str = "4546"

    liveness_provider: str = "none"  # none (=> manual review) | vendor adapters later
    face_match_threshold: float = 0.42  # calibrated on LFW, see docs/BENCHMARK.md §3 (OpenCV reference: 0.363)
    face_decline_threshold: float = 0.10

    @field_validator("env")
    @classmethod
    def _env(cls, v: str) -> str:
        if v not in ("development", "production", "test"):
            raise ValueError("env must be development | production | test")
        return v

    @model_validator(mode="after")
    def _production_db(self) -> "Settings":
        if self.env == "production" and self.database_url.startswith("sqlite"):
            raise ValueError("production must not run on sqlite: set VERIQ_DATABASE_URL to Postgres")
        return self

    @property
    def master_key_bytes(self) -> bytes:
        return _b64key(self.master_key, "VERIQ_MASTER_KEY")

    @property
    def api_key_pepper_bytes(self) -> bytes:
        return _b64key(self.api_key_pepper, "VERIQ_API_KEY_PEPPER")

    @property
    def token_secret_bytes(self) -> bytes:
        return _b64key(self.token_secret, "VERIQ_TOKEN_SECRET")

    @property
    def otp_key_bytes(self) -> bytes:
        return _b64key(self.otp_key, "VERIQ_OTP_KEY")

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache
def get_settings() -> Settings:
    s = Settings()  # type: ignore[call-arg]
    for prop in ("master_key_bytes", "api_key_pepper_bytes", "token_secret_bytes", "otp_key_bytes"):
        getattr(s, prop)  # fail fast on bad keys
    if s.is_production and s.sms_provider == "console":
        raise ValueError("console SMS provider is not allowed in production")
    return s

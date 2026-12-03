"""Per-tenant switch for automatic approval.

A session that passes every check is only approved automatically when the tenant allows
it for that mode. Default: on in test mode (so integrations can see "approved"), off in
live mode until the tenant opts in (`python -m veriq.cli set-auto-approve ... --on`).
"""

from __future__ import annotations

DEFAULTS = {"test": True, "live": False}


def auto_approve_enabled(tenant_settings: dict | None, env: str) -> bool:
    overrides = (tenant_settings or {}).get("auto_approve") or {}
    if env in overrides:
        return bool(overrides[env])
    return DEFAULTS.get(env, False)

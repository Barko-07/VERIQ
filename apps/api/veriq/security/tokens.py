"""Short-lived signed tokens (HS256): `client` for the end-user flow, `console` for staff."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt

_ALG = "HS256"
_ISS = "veriq"


class TokenError(Exception):
    pass


def issue(secret: bytes, *, typ: str, sub: uuid.UUID, tid: uuid.UUID, ttl: timedelta, **extra) -> str:
    now = datetime.now(UTC)
    claims = {"iss": _ISS, "typ": typ, "sub": str(sub), "tid": str(tid), "iat": now, "exp": now + ttl, **extra}
    return jwt.encode(claims, secret, algorithm=_ALG)


def read(secret: bytes, token: str, *, typ: str) -> dict:
    try:
        claims = jwt.decode(token, secret, algorithms=[_ALG], issuer=_ISS, options={"require": ["exp", "sub", "typ"]})
    except jwt.PyJWTError as e:
        raise TokenError(str(e)) from e
    if claims.get("typ") != typ:
        raise TokenError("wrong token type")
    return claims

"""Short-lived signed JWT creation and strict validation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
from jwt import ExpiredSignatureError, InvalidTokenError

from app.core.config import Settings
from app.core.exceptions import AuthenticationError
from app.models.entities import User


@dataclass(frozen=True)
class TokenPayload:
    sub: str
    role: str
    distributor: str
    jti: str
    exp: datetime
    iat: datetime


def create_access_token(
    user: User,
    settings: Settings,
    *,
    expires_delta: timedelta | None = None,
) -> tuple[str, int, str, datetime]:
    """Create a signed JWT access token.

    Returns (encoded_token, expires_in_seconds, jti, expires_at).
    """
    now = datetime.now(timezone.utc)
    delta = expires_delta or timedelta(minutes=settings.jwt_access_token_expire_minutes)
    expires_at = now + delta
    jti = f"jti_{uuid4().hex}"
    claims = {
        "sub": user.id,
        "role": user.role.value,
        "distributor": user.assigned_distributor,
        "iss": settings.jwt_issuer,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(claims, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    expires_in = max(1, int(delta.total_seconds()))
    return token, expires_in, jti, expires_at


def decode_access_token(token: str, settings: Settings) -> TokenPayload:
    """Decode and strictly verify a JWT access token."""
    try:
        decoded = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "role", "distributor", "jti", "exp", "iat", "iss"]},
        )
    except ExpiredSignatureError as exc:
        raise AuthenticationError("Access token has expired") from exc
    except InvalidTokenError as exc:
        raise AuthenticationError("Invalid access token") from exc

    return TokenPayload(
        sub=str(decoded["sub"]),
        role=str(decoded["role"]),
        distributor=str(decoded["distributor"]),
        jti=str(decoded["jti"]),
        exp=datetime.fromtimestamp(int(decoded["exp"]), tz=timezone.utc),
        iat=datetime.fromtimestamp(int(decoded["iat"]), tz=timezone.utc),
    )

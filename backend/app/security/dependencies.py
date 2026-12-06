"""FastAPI authentication and RBAC authorization dependencies."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.exceptions import AuthenticationError, AuthorizationError, PersistenceError
from app.models.entities import User
from app.models.enums import UserRole, UserStatus
from app.security.jwt_tokens import TokenPayload, decode_access_token
from app.security.rbac import Permission, has_permission

_bearer_scheme = HTTPBearer(auto_error=False)


def _get_persistence(request: Request):
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")
    return persistence


def get_current_token_payload(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> TokenPayload:
    """Validate Bearer JWT signature, expiry, and persistent revocation status."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AuthenticationError("Missing or invalid Authorization bearer header")

    settings = request.app.state.settings
    payload = decode_access_token(credentials.credentials, settings)

    persistence = _get_persistence(request)
    if persistence.operational.is_token_revoked(payload.jti):
        raise AuthenticationError("Access token has been revoked")

    return payload


def get_current_user(
    request: Request,
    payload: TokenPayload = Depends(get_current_token_payload),
) -> User:
    """Load the authenticated user and verify ACTIVE account status."""
    persistence = _get_persistence(request)
    user = persistence.operational.get_user(payload.sub)
    if user is None:
        raise AuthenticationError("Authenticated user no longer exists")
    if user.status != UserStatus.ACTIVE:
        raise AuthorizationError(f"User account is {user.status.value.lower()}")
    return user


def require_roles(*allowed_roles: UserRole) -> Callable[[User], User]:
    """Dependency enforcing that the authenticated user holds one of `allowed_roles`."""
    allowed = frozenset(allowed_roles)

    def _guard(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed:
            raise AuthorizationError(
                f"Role '{user.role.value}' is not authorized for this operation"
            )
        return user

    return _guard


def require_permissions(*required_permissions: Permission) -> Callable[[User], User]:
    """Dependency enforcing that the authenticated user holds ALL `required_permissions`."""

    def _guard(user: User = Depends(get_current_user)) -> User:
        missing = [perm.value for perm in required_permissions if not has_permission(user, perm)]
        if missing:
            raise AuthorizationError(
                f"Missing required permission(s): {', '.join(missing)}"
            )
        return user

    return _guard

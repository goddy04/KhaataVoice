"""Authentication REST API endpoints (`login`, `logout`, `me`) per Section G."""

from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.core.exceptions import AuthenticationError, AuthorizationError, PersistenceError
from app.models.entities import AuditEvent, User
from app.models.enums import ActorType, UserRole, UserStatus
from app.security.dependencies import get_current_token_payload, get_current_user
from app.security.jwt_tokens import TokenPayload, create_access_token
from app.security.passwords import verify_password
from app.security.rbac import get_permissions_for_role

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=256)


class QuickLoginRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=128)


class UserPublicProfile(BaseModel):
    id: str
    name: str
    email: str
    role: UserRole
    status: UserStatus
    assigned_distributor: str
    assigned_retailer_ids: list[str]
    permissions: list[str]
    created_at: datetime

    @classmethod
    def from_user(cls, user: User) -> "UserPublicProfile":
        return cls(
            id=user.id,
            name=user.name,
            email=user.email,
            role=user.role,
            status=user.status,
            assigned_distributor=user.assigned_distributor,
            assigned_retailer_ids=list(user.assigned_retailer_ids),
            permissions=get_permissions_for_role(user.role),
            created_at=user.created_at,
        )


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserPublicProfile


class QuickLoginUsersResponse(BaseModel):
    enabled: bool
    count: int
    users: list[UserPublicProfile]


class LogoutResponse(BaseModel):
    status: str = "logged_out"
    revoked_jti: str


def _emit_auth_audit(
    request: Request,
    *,
    actor_id: str,
    event_type: str,
    result_status: str,
    metadata: dict[str, object],
) -> None:
    """Best-effort hash-chained auth audit emission (never blocks login/logout on transient BQ issues)."""
    audit_svc = getattr(request.app.state, "audit_service", None)
    if audit_svc is not None:
        audit_svc.record(
            actor_type=ActorType.USER,
            actor_id=actor_id,
            event_type=event_type,
            request_metadata=metadata,
            response_metadata={"result_status": result_status},
            result_status=result_status,
        )
        return
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        return
    try:
        persistence.analytics.append_audit_event(
            AuditEvent(
                actor_type=ActorType.USER,
                actor_id=actor_id,
                event_type=event_type,
                request_metadata=metadata,
                response_metadata={"result_status": result_status},
                result_status=result_status,
            )
        )
    except Exception as exc:
        logger.warning("Failed to persist auth audit event '%s': %s", event_type, exc)


@router.post("/login", response_model=LoginResponse, summary="Authenticate user and issue JWT")
def login(body: LoginRequest, request: Request) -> LoginResponse:
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")

    normalized_email = body.email.strip().lower()
    user = persistence.operational.get_user_by_email(normalized_email)

    if user is None or not verify_password(body.password, user.password_hash):
        _emit_auth_audit(
            request,
            actor_id=user.id if user else f"unknown:{normalized_email}",
            event_type="AUTH_LOGIN",
            result_status="FAILED_INVALID_CREDENTIALS",
            metadata={"email": normalized_email},
        )
        raise AuthenticationError("Invalid email or password")

    if user.status != UserStatus.ACTIVE:
        _emit_auth_audit(
            request,
            actor_id=user.id,
            event_type="AUTH_LOGIN",
            result_status=f"DENIED_{user.status.value}",
            metadata={"email": normalized_email, "role": user.role.value},
        )
        raise AuthorizationError(f"User account is {user.status.value.lower()}")

    settings = request.app.state.settings
    token, expires_in, jti, _ = create_access_token(user, settings)

    _emit_auth_audit(
        request,
        actor_id=user.id,
        event_type="AUTH_LOGIN",
        result_status="SUCCESS",
        metadata={"email": user.email, "role": user.role.value, "jti": jti},
    )

    return LoginResponse(
        access_token=token,
        expires_in=expires_in,
        user=UserPublicProfile.from_user(user),
    )


@router.post("/logout", response_model=LogoutResponse, summary="Revoke active JWT access token")
def logout(
    request: Request,
    payload: TokenPayload = Depends(get_current_token_payload),
    user: User = Depends(get_current_user),
) -> LogoutResponse:
    persistence = request.app.state.persistence
    persistence.operational.revoke_token(payload.jti, payload.exp)

    _emit_auth_audit(
        request,
        actor_id=user.id,
        event_type="AUTH_LOGOUT",
        result_status="SUCCESS",
        metadata={"jti": payload.jti, "role": user.role.value},
    )
    return LogoutResponse(revoked_jti=payload.jti)


_ROLE_DISPLAY_ORDER: dict[UserRole, int] = {
    UserRole.FIELD_REPRESENTATIVE: 0,
    UserRole.DELIVERY_REPRESENTATIVE: 1,
    UserRole.SALES_MANAGER: 2,
    UserRole.DISTRIBUTOR_ADMIN: 3,
    UserRole.AUDITOR: 4,
}


@router.get(
    "/quick-login-users",
    response_model=QuickLoginUsersResponse,
    summary="List active user accounts grouped by role for one-click jury demo login",
)
def list_quick_login_users(request: Request) -> QuickLoginUsersResponse:
    settings = request.app.state.settings
    if not getattr(settings, "jury_quick_login_enabled", True):
        return QuickLoginUsersResponse(enabled=False, count=0, users=[])

    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")

    active_users = [
        u for u in persistence.operational.list_users() if u.status == UserStatus.ACTIVE
    ]
    active_users.sort(
        key=lambda u: (_ROLE_DISPLAY_ORDER.get(u.role, 99), u.name.lower(), u.email.lower())
    )
    profiles = [UserPublicProfile.from_user(u) for u in active_users]
    return QuickLoginUsersResponse(enabled=True, count=len(profiles), users=profiles)


@router.post(
    "/quick-login",
    response_model=LoginResponse,
    summary="One-click jury demo login for a selected active user account",
)
def quick_login(body: QuickLoginRequest, request: Request) -> LoginResponse:
    settings = request.app.state.settings
    if not getattr(settings, "jury_quick_login_enabled", True):
        raise AuthorizationError("Quick login is disabled in this environment")

    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")

    user = persistence.operational.get_user(body.user_id.strip())
    if user is None:
        _emit_auth_audit(
            request,
            actor_id=f"unknown:{body.user_id}",
            event_type="AUTH_LOGIN",
            result_status="FAILED_USER_NOT_FOUND",
            metadata={"user_id": body.user_id, "auth_mode": "jury_quick_login"},
        )
        raise AuthenticationError("Selected user account was not found")

    if user.status != UserStatus.ACTIVE:
        _emit_auth_audit(
            request,
            actor_id=user.id,
            event_type="AUTH_LOGIN",
            result_status=f"DENIED_{user.status.value}",
            metadata={
                "email": user.email,
                "role": user.role.value,
                "auth_mode": "jury_quick_login",
            },
        )
        raise AuthorizationError(f"User account is {user.status.value.lower()}")

    token, expires_in, jti, _ = create_access_token(user, settings)
    _emit_auth_audit(
        request,
        actor_id=user.id,
        event_type="AUTH_LOGIN",
        result_status="SUCCESS",
        metadata={
            "email": user.email,
            "role": user.role.value,
            "jti": jti,
            "auth_mode": "jury_quick_login",
        },
    )
    return LoginResponse(
        access_token=token,
        expires_in=expires_in,
        user=UserPublicProfile.from_user(user),
    )


@router.get("/me", response_model=UserPublicProfile, summary="Get authenticated user profile & permissions")
def get_me(user: User = Depends(get_current_user)) -> UserPublicProfile:
    return UserPublicProfile.from_user(user)

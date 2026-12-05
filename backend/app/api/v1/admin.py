"""Distributor Administrator REST APIs (Section G Administration).

Strictly restricted to `DISTRIBUTOR_ADMIN` permissions:
- GET/POST/PATCH /api/v1/admin/users
- GET/POST/PATCH /api/v1/admin/policies
- GET            /api/v1/admin/health
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.v1.auth import UserPublicProfile
from app.core.exceptions import (
    EntityNotFoundError,
    InvalidStateTransitionError,
    PersistenceError,
)
from app.models.entities import CostAssumptions, PolicyRule, User
from app.models.enums import (
    ActorType,
    ApprovalRequirement,
    PolicyType,
    UserRole,
    UserStatus,
)
from app.security.dependencies import require_permissions
from app.security.passwords import hash_password
from app.security.rbac import Permission, assert_distributor_scope
from app.services.audit_service import AuditService
from app.services.unit_economics_service import UnitEconomicsService

router = APIRouter(prefix="/api/v1/admin", tags=["Administration"])


# ----------------------------------------------------------------- Schemas
class AdminCreateUserRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=6, max_length=256)
    role: UserRole
    assigned_retailer_ids: list[str] = Field(default_factory=list)
    status: UserStatus = UserStatus.ACTIVE


class AdminUpdateUserRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    role: UserRole | None = None
    status: UserStatus | None = None
    assigned_retailer_ids: list[str] | None = None
    password: str | None = Field(default=None, min_length=6, max_length=256)


class AdminUserListResponse(BaseModel):
    distributor: str
    count: int
    users: list[UserPublicProfile]


class AdminCreatePolicyRequest(BaseModel):
    policy_name: str = Field(..., min_length=1, max_length=150)
    policy_type: PolicyType
    applicable_role: UserRole | None = None
    retailer_scope: str = Field(default="ALL", min_length=1, max_length=128)
    configured_limit: Decimal = Field(..., ge=Decimal("0"))
    approval_requirement: ApprovalRequirement = ApprovalRequirement.MANAGER_APPROVAL
    active_status: bool = True


class AdminUpdatePolicyRequest(BaseModel):
    policy_name: str | None = Field(default=None, min_length=1, max_length=150)
    applicable_role: UserRole | None = None
    retailer_scope: str | None = Field(default=None, min_length=1, max_length=128)
    configured_limit: Decimal | None = Field(default=None, ge=Decimal("0"))
    approval_requirement: ApprovalRequirement | None = None
    active_status: bool | None = None


class OdooSeedPolicySummary(BaseModel):
    retailer_id: str
    retailer_name: str
    credit_limit: Decimal
    outstanding_balance: Decimal
    account_status: str
    source: str = "ODOO_LIVE"


class AdminPolicyListResponse(BaseModel):
    count: int
    policies: list[PolicyRule]
    odoo_seed_policies: list[OdooSeedPolicySummary] = Field(default_factory=list)


def _get_persistence(request: Request):
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")
    return persistence


def _audit(
    request: Request,
    *,
    admin: User,
    event_type: str,
    result_status: str,
    request_metadata: dict[str, Any],
    response_metadata: dict[str, Any] | None = None,
) -> None:
    svc: AuditService | None = getattr(request.app.state, "audit_service", None)
    if svc is not None:
        svc.record(
            actor_type=ActorType.ADMIN,
            actor_id=admin.id,
            event_type=event_type,
            result_status=result_status,
            request_metadata=request_metadata,
            response_metadata=response_metadata or {},
        )


# ----------------------------------------------------------- User Management
@router.get("/users", response_model=AdminUserListResponse, summary="List distributor users")
def list_users(
    request: Request,
    admin: User = Depends(require_permissions(Permission.ADMIN_USERS_MANAGE)),
) -> AdminUserListResponse:
    persistence = _get_persistence(request)
    users = persistence.operational.list_users(distributor_id=admin.assigned_distributor)
    profiles = [UserPublicProfile.from_user(u) for u in users]
    return AdminUserListResponse(
        distributor=admin.assigned_distributor,
        count=len(profiles),
        users=profiles,
    )


@router.post("/users", response_model=UserPublicProfile, status_code=201, summary="Create a distributor user")
def create_user(
    body: AdminCreateUserRequest,
    request: Request,
    admin: User = Depends(require_permissions(Permission.ADMIN_USERS_MANAGE)),
) -> UserPublicProfile:
    persistence = _get_persistence(request)
    try:
        pw_hash = hash_password(body.password)
        user = User(
            name=body.name,
            email=body.email,
            auth_identifier=f"local:{body.email.strip().lower()}",
            password_hash=pw_hash,
            role=body.role,
            status=body.status,
            assigned_distributor=admin.assigned_distributor,
            assigned_retailer_ids=body.assigned_retailer_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    saved = persistence.operational.create_user(user)
    _audit(
        request,
        admin=admin,
        event_type="ADMIN_USER_CREATED",
        result_status="SUCCESS",
        request_metadata={
            "target_email": saved.email,
            "role": saved.role.value,
            "distributor": saved.assigned_distributor,
        },
        response_metadata={"target_user_id": saved.id},
    )
    return UserPublicProfile.from_user(saved)


@router.patch("/users/{user_id}", response_model=UserPublicProfile, summary="Update user role, status, or retailers")
def update_user(
    user_id: str,
    body: AdminUpdateUserRequest,
    request: Request,
    admin: User = Depends(require_permissions(Permission.ADMIN_USERS_MANAGE)),
) -> UserPublicProfile:
    persistence = _get_persistence(request)
    target = persistence.operational.get_user(user_id)
    if target is None:
        raise EntityNotFoundError("User", user_id)

    assert_distributor_scope(admin, target.assigned_distributor)

    # Prevent admin self-lockout
    if target.id == admin.id:
        if body.status is not None and body.status != UserStatus.ACTIVE:
            raise InvalidStateTransitionError("Administrators cannot deactivate or suspend their own account")
        if body.role is not None and body.role != UserRole.DISTRIBUTOR_ADMIN:
            raise InvalidStateTransitionError("Administrators cannot demote their own role")

    changed_fields: list[str] = []
    if body.name is not None:
        target.name = body.name
        changed_fields.append("name")
    if body.role is not None:
        target.role = body.role
        changed_fields.append("role")
    if body.status is not None:
        target.status = body.status
        changed_fields.append("status")
    if body.assigned_retailer_ids is not None:
        target.assigned_retailer_ids = body.assigned_retailer_ids
        changed_fields.append("assigned_retailer_ids")
    if body.password is not None:
        target.password_hash = hash_password(body.password)
        changed_fields.append("password_reset")

    updated = persistence.operational.update_user(target)
    _audit(
        request,
        admin=admin,
        event_type="ADMIN_USER_UPDATED",
        result_status="SUCCESS",
        request_metadata={"target_user_id": updated.id, "changed_fields": changed_fields},
        response_metadata={"role": updated.role.value, "status": updated.status.value},
    )
    return UserPublicProfile.from_user(updated)


# --------------------------------------------------------- Policy Management
@router.get(
    "/policies",
    response_model=AdminPolicyListResponse,
    summary="List configurable distributor policies alongside live Odoo seed policies",
)
def list_policies(
    request: Request,
    active_only: bool = Query(default=False),
    _admin: User = Depends(require_permissions(Permission.ADMIN_POLICIES_MANAGE)),
) -> AdminPolicyListResponse:
    persistence = _get_persistence(request)
    rules = persistence.operational.list_policy_rules(active_only=active_only)

    odoo_seed: list[OdooSeedPolicySummary] = []
    erp = getattr(request.app.state, "erp", None)
    if erp is not None:
        try:
            for r in erp.list_retailers(limit=100):
                odoo_seed.append(
                    OdooSeedPolicySummary(
                        retailer_id=r.id,
                        retailer_name=r.name,
                        credit_limit=r.credit_limit,
                        outstanding_balance=r.outstanding_balance,
                        account_status=r.account_status.value,
                    )
                )
        except Exception:
            # Non-fatal: still return Firestore policy rules if Odoo is transiently unreachable
            pass

    return AdminPolicyListResponse(
        count=len(rules),
        policies=rules,
        odoo_seed_policies=odoo_seed,
    )


@router.post("/policies", response_model=PolicyRule, status_code=201, summary="Create a dynamic policy rule")
def create_policy(
    body: AdminCreatePolicyRequest,
    request: Request,
    admin: User = Depends(require_permissions(Permission.ADMIN_POLICIES_MANAGE)),
) -> PolicyRule:
    persistence = _get_persistence(request)
    rule = PolicyRule(
        policy_name=body.policy_name,
        policy_type=body.policy_type,
        applicable_role=body.applicable_role,
        retailer_scope=body.retailer_scope,
        configured_limit=body.configured_limit,
        approval_requirement=body.approval_requirement,
        source="DISTRIBUTOR_ADMIN",
        active_status=body.active_status,
    )
    saved = persistence.operational.create_policy_rule(rule)
    _audit(
        request,
        admin=admin,
        event_type="ADMIN_POLICY_CREATED",
        result_status="SUCCESS",
        request_metadata={
            "policy_name": saved.policy_name,
            "policy_type": saved.policy_type.value,
            "configured_limit": str(saved.configured_limit),
            "approval_requirement": saved.approval_requirement.value,
        },
        response_metadata={"policy_id": saved.id},
    )
    return saved


@router.patch("/policies/{policy_id}", response_model=PolicyRule, summary="Update or toggle a policy rule")
def update_policy(
    policy_id: str,
    body: AdminUpdatePolicyRequest,
    request: Request,
    admin: User = Depends(require_permissions(Permission.ADMIN_POLICIES_MANAGE)),
) -> PolicyRule:
    persistence = _get_persistence(request)
    rule = persistence.operational.get_policy_rule(policy_id)
    if rule is None:
        raise EntityNotFoundError("PolicyRule", policy_id)

    changes: dict[str, Any] = {}
    if body.policy_name is not None:
        rule.policy_name = body.policy_name
        changes["policy_name"] = body.policy_name
    if body.applicable_role is not None:
        rule.applicable_role = body.applicable_role
        changes["applicable_role"] = body.applicable_role.value
    if body.retailer_scope is not None:
        rule.retailer_scope = body.retailer_scope
        changes["retailer_scope"] = body.retailer_scope
    if body.configured_limit is not None:
        rule.configured_limit = body.configured_limit
        changes["configured_limit"] = str(body.configured_limit)
    if body.approval_requirement is not None:
        rule.approval_requirement = body.approval_requirement
        changes["approval_requirement"] = body.approval_requirement.value
    if body.active_status is not None:
        rule.active_status = body.active_status
        changes["active_status"] = body.active_status

    updated = persistence.operational.update_policy_rule(rule)
    _audit(
        request,
        admin=admin,
        event_type="ADMIN_POLICY_UPDATED",
        result_status="SUCCESS",
        request_metadata={"policy_id": updated.id, "changes": changes},
        response_metadata={"active_status": updated.active_status},
    )
    return updated


# ------------------------------------------------------- Admin Health Status
@router.get("/health", summary="Admin integration health report (Firestore, BigQuery, Odoo, Vertex AI)")
def admin_health(
    request: Request,
    _admin: User = Depends(require_permissions(Permission.SYSTEM_HEALTH_READ)),
) -> dict[str, Any]:
    settings = request.app.state.settings
    persistence = getattr(request.app.state, "persistence", None)
    erp = getattr(request.app.state, "erp", None)
    return {
        "config": settings.public_summary(),
        "persistence": persistence.health_check() if persistence else {"status": "unavailable"},
        "erp": erp.health_check() if erp else {"status": "unconfigured", "integration_mode": "UNCONFIGURED"},
    }


# -------------------------------------------- Admin Unit Economics Assumptions
class AdminUpdateCostAssumptionsRequest(BaseModel):
    ai_pricing_source: str | None = Field(default=None, min_length=1, max_length=255)
    ai_text_input_rate_per_1m_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    ai_audio_input_rate_per_1m_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    ai_text_output_rate_per_1m_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    ai_audio_output_rate_per_1m_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    ai_audio_tokens_per_second: int | None = Field(default=None, ge=1, le=200)
    cloud_run_cost_per_txn_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    firestore_ops_cost_per_txn_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    bigquery_ops_cost_per_txn_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    erp_api_overhead_per_txn_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    retry_infra_overhead_multiplier: Decimal | None = Field(default=None, ge=Decimal("0"))
    manager_hourly_wage_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    hitl_review_minutes_per_exception: Decimal | None = Field(default=None, ge=Decimal("0"))
    failed_recovery_minutes: Decimal | None = Field(default=None, ge=Decimal("0"))
    manual_processing_minutes_per_txn: Decimal | None = Field(default=None, gt=Decimal("0"))
    automated_processing_minutes_per_txn: Decimal | None = Field(default=None, gt=Decimal("0"))
    manual_staff_hourly_wage_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    monthly_fixed_operating_cost_usd: Decimal | None = Field(default=None, ge=Decimal("0"))
    working_days_per_month: int | None = Field(default=None, ge=1, le=31)
    usd_to_inr_rate: Decimal | None = Field(default=None, gt=Decimal("0"))


@router.get(
    "/cost-assumptions",
    response_model=CostAssumptions,
    summary="Retrieve active unit-economics pricing & operational cost assumptions",
)
def get_cost_assumptions(
    request: Request,
    admin: User = Depends(require_permissions(Permission.ADMIN_SETTINGS_MANAGE)),
) -> CostAssumptions:
    persistence = _get_persistence(request)
    svc = UnitEconomicsService(
        persistence=persistence,
        settings=request.app.state.settings,
        audit_service=getattr(request.app.state, "audit_service", None),
    )
    return svc.get_assumptions(admin.assigned_distributor)


@router.patch(
    "/cost-assumptions",
    response_model=CostAssumptions,
    summary="Update unit-economics pricing & operational cost assumptions",
)
def update_cost_assumptions(
    body: AdminUpdateCostAssumptionsRequest,
    request: Request,
    admin: User = Depends(require_permissions(Permission.ADMIN_SETTINGS_MANAGE)),
) -> CostAssumptions:
    persistence = _get_persistence(request)
    svc = UnitEconomicsService(
        persistence=persistence,
        settings=request.app.state.settings,
        audit_service=getattr(request.app.state, "audit_service", None),
    )
    return svc.update_assumptions(
        distributor_id=admin.assigned_distributor,
        updates=body.model_dump(exclude_unset=True),
        admin=admin,
    )


@router.post(
    "/cost-assumptions/reset",
    response_model=CostAssumptions,
    summary="Reset distributor cost assumptions to published Vertex AI & baseline defaults",
)
def reset_cost_assumptions(
    request: Request,
    admin: User = Depends(require_permissions(Permission.ADMIN_SETTINGS_MANAGE)),
) -> CostAssumptions:
    persistence = _get_persistence(request)
    svc = UnitEconomicsService(
        persistence=persistence,
        settings=request.app.state.settings,
        audit_service=getattr(request.app.state, "audit_service", None),
    )
    return svc.reset_assumptions(distributor_id=admin.assigned_distributor, admin=admin)

"""HITL Approvals & In-App Notifications REST APIs (Section G).

Endpoints:
- POST /api/v1/approvals/escalate
- GET  /api/v1/approvals
- GET  /api/v1/approvals/{exception_id}
- POST /api/v1/approvals/{exception_id}/approve
- POST /api/v1/approvals/{exception_id}/reject
- GET  /api/v1/notifications
- POST /api/v1/notifications/{notification_id}/read
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from app.core.exceptions import (
    AuthorizationError,
    EntityNotFoundError,
    ERPNotConfiguredError,
    PersistenceError,
)
from app.erp.schemas import ERPLedgerSnapshot, ERPPostingResult
from app.models.entities import HITLException, Notification, Transaction, User
from app.models.enums import ApprovalStatus, ReturnType
from app.security.dependencies import get_current_user
from app.services.hitl_service import HITLService

approvals_router = APIRouter(prefix="/api/v1/approvals", tags=["HITL Approvals"])
notifications_router = APIRouter(prefix="/api/v1/notifications", tags=["Notifications"])


class EscalateHITLRequest(BaseModel):
    transaction_id: str = Field(..., min_length=1)
    confirmation_id: str | None = Field(default=None, min_length=1)
    policy_violation: str | None = Field(default=None, max_length=150)
    reason: str | None = Field(default=None, max_length=1000)
    assigned_manager_id: str | None = None


class PostCommitAmendmentRequest(BaseModel):
    transaction_id: str = Field(..., min_length=1)
    proposed_cash_received: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    proposed_return_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    proposed_return_type: ReturnType = ReturnType.NONE
    reason: str = Field(..., min_length=3, max_length=1000)
    proposed_notes: str | None = Field(default=None, max_length=500)
    assigned_manager_id: str | None = None


class ApprovalDecisionRequest(BaseModel):
    comment: str = Field(..., min_length=3, max_length=1000)
    auto_commit: bool = Field(
        default=False,
        description="Must be explicitly true to trigger controlled revalidation & ERP commit on approval",
    )


class RejectDecisionRequest(BaseModel):
    comment: str = Field(..., min_length=3, max_length=1000)


class ApprovalListResponse(BaseModel):
    count: int
    approvals: list[HITLException]


class ApprovalDetailResponse(BaseModel):
    exception: HITLException
    transaction: Transaction | None = None
    representative: dict[str, Any] | None = None
    ledger: ERPLedgerSnapshot | None = None


class ApprovalDecisionResponse(BaseModel):
    exception: HITLException
    transaction: Transaction
    erp_result: ERPPostingResult | None = None


class NotificationListResponse(BaseModel):
    count: int
    unread_count: int
    notifications: list[Notification]


def _get_hitl_service(request: Request) -> HITLService:
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")
    erp = getattr(request.app.state, "erp", None)
    if erp is None:
        raise ERPNotConfiguredError("Live Odoo ERP integration is not configured")
    return HITLService(
        persistence=persistence,
        erp=erp,
        settings=request.app.state.settings,
        audit_service=getattr(request.app.state, "audit_service", None),
    )


@approvals_router.post(
    "/escalate",
    response_model=HITLException,
    status_code=201,
    summary="Escalate a policy-violating transaction to an authorized Sales Manager",
)
def escalate_transaction(
    body: EscalateHITLRequest,
    request: Request,
    user: User = Depends(get_current_user),
) -> HITLException:
    svc = _get_hitl_service(request)
    return svc.escalate_hitl(
        transaction_id=body.transaction_id,
        actor=user,
        confirmation_id=body.confirmation_id,
        policy_violation=body.policy_violation,
        reason=body.reason,
        assigned_manager_id=body.assigned_manager_id,
    )


@approvals_router.post(
    "/amendment-request",
    response_model=HITLException,
    status_code=201,
    summary="Request manager-approved post-commit correction of a COMPLETED transaction",
)
def request_committed_amendment(
    body: PostCommitAmendmentRequest,
    request: Request,
    user: User = Depends(get_current_user),
) -> HITLException:
    svc = _get_hitl_service(request)
    return svc.request_committed_amendment(
        transaction_id=body.transaction_id,
        actor=user,
        proposed_cash_received=body.proposed_cash_received,
        proposed_return_amount=body.proposed_return_amount,
        proposed_return_type=body.proposed_return_type,
        reason=body.reason,
        proposed_notes=body.proposed_notes,
        assigned_manager_id=body.assigned_manager_id,
    )


@approvals_router.get("", response_model=ApprovalListResponse, summary="List RBAC-scoped HITL approval requests")
def list_approvals(
    request: Request,
    status: ApprovalStatus | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> ApprovalListResponse:
    svc = _get_hitl_service(request)
    items = svc.list_exceptions(user=user, approval_status=status, limit=limit)
    return ApprovalListResponse(count=len(items), approvals=items)


@approvals_router.get(
    "/{exception_id}",
    response_model=ApprovalDetailResponse,
    summary="Inspect HITL exception enriched with proposed transaction & live Odoo ledger",
)
def get_approval_detail(
    exception_id: str,
    request: Request,
    user: User = Depends(get_current_user),
) -> ApprovalDetailResponse:
    svc = _get_hitl_service(request)
    detail = svc.get_exception_detail(exception_id=exception_id, user=user)
    return ApprovalDetailResponse(**detail)


@approvals_router.post(
    "/{exception_id}/approve",
    response_model=ApprovalDecisionResponse,
    summary="Approve a pending HITL exception (SALES_MANAGER only, scoped)",
)
def approve_exception(
    exception_id: str,
    body: ApprovalDecisionRequest,
    request: Request,
    user: User = Depends(get_current_user),
) -> ApprovalDecisionResponse:
    svc = _get_hitl_service(request)
    exc, txn, erp_res = svc.approve_exception(
        exception_id=exception_id,
        manager=user,
        comment=body.comment,
        auto_commit=body.auto_commit,
    )
    return ApprovalDecisionResponse(exception=exc, transaction=txn, erp_result=erp_res)


@approvals_router.post(
    "/{exception_id}/reject",
    response_model=ApprovalDecisionResponse,
    summary="Reject a pending HITL exception (SALES_MANAGER only, scoped)",
)
def reject_exception(
    exception_id: str,
    body: RejectDecisionRequest,
    request: Request,
    user: User = Depends(get_current_user),
) -> ApprovalDecisionResponse:
    svc = _get_hitl_service(request)
    exc, txn = svc.reject_exception(
        exception_id=exception_id,
        manager=user,
        comment=body.comment,
    )
    return ApprovalDecisionResponse(exception=exc, transaction=txn, erp_result=None)


# ----------------------------------------------------------- Notifications
@notifications_router.get("", response_model=NotificationListResponse, summary="List current user's notifications")
def list_notifications(
    request: Request,
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> NotificationListResponse:
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")
    items = persistence.operational.list_notifications(
        user_id=user.id,
        unread_only=unread_only,
        limit=limit,
    )
    unread = sum(1 for n in items if not n.read)
    return NotificationListResponse(count=len(items), unread_count=unread, notifications=items)


@notifications_router.post(
    "/{notification_id}/read",
    response_model=Notification,
    summary="Mark a notification as read",
)
def mark_notification_read(
    notification_id: str,
    request: Request,
    user: User = Depends(get_current_user),
) -> Notification:
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")
    existing = persistence.operational.get_notification(notification_id)
    if existing is None:
        raise EntityNotFoundError("Notification", notification_id)
    if existing.user_id != user.id:
        raise AuthorizationError("Cannot modify another user's notification")
    return persistence.operational.mark_notification_read(notification_id)

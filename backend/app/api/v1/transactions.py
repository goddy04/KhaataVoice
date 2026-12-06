"""Transaction Lifecycle REST API endpoints (Section G).

Endpoints:
- POST  /api/v1/transactions/draft
- PATCH /api/v1/transactions/{transaction_id}
- POST  /api/v1/transactions/{transaction_id}/validate
- POST  /api/v1/transactions/{transaction_id}/confirm
- POST  /api/v1/transactions/{transaction_id}/commit
- GET   /api/v1/transactions
- GET   /api/v1/transactions/{transaction_id}
"""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.core.exceptions import ERPNotConfiguredError, PersistenceError
from app.erp.schemas import ERPPostingResult
from app.models.entities import Transaction, TransactionConfirmation, User
from app.models.enums import ReturnType, TransactionStatus, TransactionType
from app.security.dependencies import get_current_user
from app.services.policy_engine import PolicyValidationResult
from app.services.transaction_service import TransactionService

router = APIRouter(prefix="/api/v1/transactions", tags=["Transactions"])


class OrderItemInput(BaseModel):
    product: str | int = Field(..., description="Odoo product ID, SKU (e.g. KV-PROD-001), or product name")
    quantity: Decimal = Field(..., gt=Decimal("0"))


class TransactionDraftRequest(BaseModel):
    retailer_id: str = Field(..., min_length=1, description="Retailer code (e.g. KV-RET-001), Odoo ID, or name")
    transaction_type: TransactionType | None = None
    cash_received: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    return_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    return_type: ReturnType = ReturnType.NONE
    order_items: list[OrderItemInput] = Field(default_factory=list)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)
    notes: str | None = Field(default=None, max_length=500)


class TransactionUpdateRequest(BaseModel):
    cash_received: Decimal | None = Field(default=None, ge=Decimal("0"))
    return_amount: Decimal | None = Field(default=None, ge=Decimal("0"))
    return_type: ReturnType | None = None
    order_items: list[OrderItemInput] | None = None
    notes: str | None = Field(default=None, max_length=500)


class TransactionConfirmRequest(BaseModel):
    confirmation_text: str = Field(..., min_length=3, max_length=1000)
    expected_version: int | None = Field(default=None, ge=1)


class TransactionCommitRequest(BaseModel):
    confirmation_id: str = Field(..., min_length=1)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class TransactionUpdateResponse(BaseModel):
    transaction: Transaction
    invalidated_confirmations: int


class TransactionValidationResponse(BaseModel):
    transaction: Transaction
    validation: PolicyValidationResult


class TransactionConfirmResponse(BaseModel):
    transaction: Transaction
    confirmation: TransactionConfirmation


class TransactionCommitResponse(BaseModel):
    transaction: Transaction
    erp_result: ERPPostingResult


class TransactionListResponse(BaseModel):
    count: int
    transactions: list[Transaction]


class TransactionDetailResponse(BaseModel):
    transaction: Transaction
    confirmations: list[TransactionConfirmation]


def _get_service(request: Request) -> TransactionService:
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")
    erp = getattr(request.app.state, "erp", None)
    if erp is None:
        raise ERPNotConfiguredError("Live Odoo ERP integration is not configured")
    return TransactionService(
        persistence=persistence,
        erp=erp,
        settings=request.app.state.settings,
        audit_service=getattr(request.app.state, "audit_service", None),
    )


@router.post("/draft", response_model=Transaction, status_code=201, summary="Create versioned transaction draft")
def create_draft(
    body: TransactionDraftRequest,
    request: Request,
    user: User = Depends(get_current_user),
) -> Transaction:
    svc = _get_service(request)
    try:
        return svc.create_draft(
            user=user,
            retailer_identifier=body.retailer_id,
            cash_received=body.cash_received,
            return_amount=body.return_amount,
            return_type=body.return_type,
            order_items=[item.model_dump() for item in body.order_items] if body.order_items else None,
            transaction_type=body.transaction_type,
            currency=body.currency,
            idempotency_key=body.idempotency_key,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch(
    "/{transaction_id}",
    response_model=TransactionUpdateResponse,
    summary="Update pre-commit draft (bumps version & invalidates prior confirmations)",
)
def update_draft(
    transaction_id: str,
    body: TransactionUpdateRequest,
    request: Request,
    user: User = Depends(get_current_user),
) -> TransactionUpdateResponse:
    svc = _get_service(request)
    try:
        txn, invalidated = svc.update_draft(
            transaction_id=transaction_id,
            user=user,
            cash_received=body.cash_received,
            return_amount=body.return_amount,
            return_type=body.return_type,
            order_items=[item.model_dump() for item in body.order_items] if body.order_items is not None else None,
            notes=body.notes,
        )
        return TransactionUpdateResponse(
            transaction=txn,
            invalidated_confirmations=invalidated,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/{transaction_id}/validate",
    response_model=TransactionValidationResponse,
    summary="Validate transaction against live Odoo ledger and dynamic policy rules",
)
def validate_transaction(
    transaction_id: str,
    request: Request,
    user: User = Depends(get_current_user),
) -> TransactionValidationResponse:
    svc = _get_service(request)
    txn, result = svc.validate_transaction(transaction_id=transaction_id, user=user)
    return TransactionValidationResponse(transaction=txn, validation=result)


@router.post(
    "/{transaction_id}/confirm",
    response_model=TransactionConfirmResponse,
    summary="Record version-bound mandatory confirmation for transaction",
)
def confirm_transaction(
    transaction_id: str,
    body: TransactionConfirmRequest,
    request: Request,
    user: User = Depends(get_current_user),
) -> TransactionConfirmResponse:
    svc = _get_service(request)
    txn, conf = svc.confirm_transaction(
        transaction_id=transaction_id,
        user=user,
        confirmation_text=body.confirmation_text,
        expected_version=body.expected_version,
    )
    return TransactionConfirmResponse(transaction=txn, confirmation=conf)


@router.post(
    "/{transaction_id}/commit",
    response_model=TransactionCommitResponse,
    summary="Commit confirmed, policy-validated transaction to live Odoo ERP",
)
def commit_transaction(
    transaction_id: str,
    body: TransactionCommitRequest,
    request: Request,
    user: User = Depends(get_current_user),
) -> TransactionCommitResponse:
    svc = _get_service(request)
    txn, erp_res = svc.commit_transaction(
        transaction_id=transaction_id,
        user=user,
        confirmation_id=body.confirmation_id,
        idempotency_key=body.idempotency_key,
    )
    return TransactionCommitResponse(transaction=txn, erp_result=erp_res)


@router.get("", response_model=TransactionListResponse, summary="List RBAC-scoped transactions")
def list_transactions(
    request: Request,
    retailer_id: str | None = Query(default=None),
    status: TransactionStatus | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> TransactionListResponse:
    svc = _get_service(request)
    items = svc.list_transactions(
        user=user,
        retailer_id=retailer_id,
        status=status,
        limit=limit,
    )
    return TransactionListResponse(count=len(items), transactions=items)


@router.get(
    "/{transaction_id}",
    response_model=TransactionDetailResponse,
    summary="Get transaction detail and confirmation history",
)
def get_transaction(
    transaction_id: str,
    request: Request,
    user: User = Depends(get_current_user),
) -> TransactionDetailResponse:
    svc = _get_service(request)
    txn, confirmations = svc.get_transaction_detail(transaction_id=transaction_id, user=user)
    return TransactionDetailResponse(transaction=txn, confirmations=confirmations)

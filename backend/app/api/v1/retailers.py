"""RBAC-protected Retailer Lookup, Live Ledger, and Transaction History endpoints (Section G).

All financial balances, credit limits, and transaction histories are retrieved directly from
the authoritative Odoo ERP via `ERPIntegrationAdapter` — never hardcoded or duplicated.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.core.exceptions import AuthorizationError, ERPNotConfiguredError
from app.erp.interfaces import ERPIntegrationAdapter
from app.erp.schemas import ERPLedgerSnapshot, ERPProduct, ERPRetailerSummary, ERPTransactionRecord
from app.models.entities import AuditEvent, Retailer, User
from app.models.enums import ActorType, UserRole
from app.security.dependencies import get_current_user
from app.security.rbac import Permission, has_permission

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/retailers", tags=["Retailers"])
products_router = APIRouter(prefix="/api/v1/products", tags=["Products"])


class ProductListResponse(BaseModel):
    integration_mode: str
    count: int
    products: list[ERPProduct]


@products_router.get(
    "",
    response_model=ProductListResponse,
    summary="List live sellable products, prices, and available stock from Odoo ERP",
)
def list_products(
    request: Request,
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    _user: User = Depends(get_current_user),
) -> ProductListResponse:
    erp = _get_erp(request)
    items = erp.list_products(search=search, limit=limit)
    return ProductListResponse(
        integration_mode=erp.integration_mode,
        count=len(items),
        products=items,
    )


class RetailerListResponse(BaseModel):
    integration_mode: str
    count: int
    retailers: list[ERPRetailerSummary]


class RetailerTransactionsResponse(BaseModel):
    retailer_id: str
    integration_mode: str
    count: int
    transactions: list[ERPTransactionRecord]


def _get_erp(request: Request) -> ERPIntegrationAdapter:
    erp = getattr(request.app.state, "erp", None)
    if erp is None:
        raise ERPNotConfiguredError("Live Odoo ERP integration is not configured")
    return erp


def _is_rep_assigned(user: User, retailer: ERPRetailerSummary) -> bool:
    assigned = set(user.assigned_retailer_ids)
    return retailer.id in assigned or retailer.external_erp_id in assigned


def _enforce_retailer_read_access(user: User, retailer: ERPRetailerSummary) -> None:
    if has_permission(user, Permission.RETAILER_READ_DISTRIBUTOR) or has_permission(
        user, Permission.TRANSACTION_READ_DISTRIBUTOR
    ):
        return
    if user.role in (UserRole.FIELD_REPRESENTATIVE, UserRole.DELIVERY_REPRESENTATIVE):
        if _is_rep_assigned(user, retailer):
            return
        raise AuthorizationError(
            f"Representative is not assigned to retailer '{retailer.id}'"
        )
    raise AuthorizationError("Not authorized to access retailer records")


def _sync_retailer_reference_metadata(request: Request, user: User, summary: ERPRetailerSummary) -> None:
    """Sync non-authoritative retailer reference metadata into Firestore (never a balance ledger)."""
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        return
    try:
        persistence.operational.upsert_retailer(
            Retailer(
                id=summary.id,
                external_erp_id=summary.external_erp_id,
                name=summary.name,
                contact_details={
                    "email": summary.email,
                    "phone": summary.phone,
                },
                distributor_id=user.assigned_distributor,
                credit_limit=summary.credit_limit,
                account_status=summary.account_status,
            )
        )
    except Exception as exc:
        logger.warning("Non-fatal retailer metadata sync error for %s: %s", summary.id, exc)


def _emit_ledger_audit(
    request: Request,
    *,
    user: User,
    retailer_id: str,
    event_type: str,
    result_status: str,
    response_meta: dict[str, Any],
) -> None:
    audit_svc = getattr(request.app.state, "audit_service", None)
    if audit_svc is not None:
        audit_svc.record(
            actor_type=ActorType.USER,
            actor_id=user.id,
            retailer_id=retailer_id,
            event_type=event_type,
            tool_name="get_retailer_ledger" if event_type == "LEDGER_READ" else None,
            request_metadata={"retailer_id": retailer_id, "role": user.role.value},
            response_metadata=response_meta,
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
                actor_id=user.id,
                retailer_id=retailer_id,
                event_type=event_type,
                tool_name="get_retailer_ledger" if event_type == "LEDGER_READ" else None,
                request_metadata={"retailer_id": retailer_id, "role": user.role.value},
                response_metadata=response_meta,
                result_status=result_status,
            )
        )
    except Exception as exc:
        logger.warning("Failed to persist '%s' audit event: %s", event_type, exc)


@router.get("", response_model=RetailerListResponse, summary="List accessible retailers from live ERP")
def list_retailers(
    request: Request,
    search: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> RetailerListResponse:
    erp = _get_erp(request)
    all_retailers = erp.list_retailers(search=search, limit=limit)

    if user.role in (UserRole.FIELD_REPRESENTATIVE, UserRole.DELIVERY_REPRESENTATIVE):
        visible = [r for r in all_retailers if _is_rep_assigned(user, r)]
    else:
        visible = all_retailers

    return RetailerListResponse(
        integration_mode=erp.integration_mode,
        count=len(visible),
        retailers=visible,
    )


@router.get("/{retailer_id}", response_model=ERPRetailerSummary, summary="Get retailer details from live ERP")
def get_retailer(
    retailer_id: str,
    request: Request,
    user: User = Depends(get_current_user),
) -> ERPRetailerSummary:
    erp = _get_erp(request)
    retailer = erp.get_retailer(retailer_id)
    _enforce_retailer_read_access(user, retailer)
    _sync_retailer_reference_metadata(request, user, retailer)
    return retailer


@router.get(
    "/{retailer_id}/ledger",
    response_model=ERPLedgerSnapshot,
    summary="Retrieve authoritative live retailer ledger from Odoo ERP",
)
def get_retailer_ledger(
    retailer_id: str,
    request: Request,
    history_limit: int = Query(default=10, ge=1, le=50),
    user: User = Depends(get_current_user),
) -> ERPLedgerSnapshot:
    erp = _get_erp(request)
    ledger = erp.get_retailer_ledger(retailer_id, history_limit=history_limit)
    _enforce_retailer_read_access(user, ledger.retailer)
    _sync_retailer_reference_metadata(request, user, ledger.retailer)
    _emit_ledger_audit(
        request,
        user=user,
        retailer_id=ledger.retailer.id,
        event_type="LEDGER_READ",
        result_status="SUCCESS",
        response_meta={
            "integration_mode": ledger.integration_mode,
            "account_status": ledger.account_status.value,
            "credit_utilization_pct": ledger.credit_utilization_pct,
        },
    )
    return ledger


@router.get(
    "/{retailer_id}/transactions",
    response_model=RetailerTransactionsResponse,
    summary="Retrieve posted ERP transaction history for a retailer",
)
def get_retailer_transactions(
    retailer_id: str,
    request: Request,
    limit: int = Query(default=25, ge=1, le=100),
    user: User = Depends(get_current_user),
) -> RetailerTransactionsResponse:
    erp = _get_erp(request)
    retailer = erp.get_retailer(retailer_id)
    _enforce_retailer_read_access(user, retailer)
    txns = erp.get_retailer_transactions(retailer.id, limit=limit)
    return RetailerTransactionsResponse(
        retailer_id=retailer.id,
        integration_mode=erp.integration_mode,
        count=len(txns),
        transactions=txns,
    )

"""Compliance Audit Query & Hash-Chain Verification REST APIs (Section I.8).

Strictly restricted to users holding `Permission.AUDIT_READ` (`AUDITOR` and `DISTRIBUTOR_ADMIN`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.core.exceptions import PersistenceError
from app.models.entities import AuditEvent, User
from app.security.dependencies import require_permissions
from app.security.rbac import Permission
from app.services.audit_service import AuditService

router = APIRouter(prefix="/api/v1/audit", tags=["Audit & Compliance"])


class AuditEventsResponse(BaseModel):
    count: int
    events: list[AuditEvent]


class AuditVerifyResponse(BaseModel):
    checked_count: int
    total_events: int
    intact: bool
    broken_event_ids: list[str]


def _get_audit_service(request: Request) -> AuditService:
    svc = getattr(request.app.state, "audit_service", None)
    if svc is None:
        persistence = getattr(request.app.state, "persistence", None)
        if persistence is None:
            raise PersistenceError("Audit service is unavailable")
        svc = AuditService(persistence.analytics)
        request.app.state.audit_service = svc
    return svc


@router.get(
    "/events",
    response_model=AuditEventsResponse,
    summary="Query compliance audit events with filters (AUDITOR / DISTRIBUTOR_ADMIN)",
)
def list_audit_events(
    request: Request,
    actor_id: str | None = Query(default=None),
    retailer_id: str | None = Query(default=None),
    transaction_id: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _user: User = Depends(require_permissions(Permission.AUDIT_READ)),
) -> AuditEventsResponse:
    svc = _get_audit_service(request)
    events = svc.query(
        actor_id=actor_id,
        retailer_id=retailer_id,
        transaction_id=transaction_id,
        event_type=event_type,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
    )
    return AuditEventsResponse(count=len(events), events=events)


@router.get(
    "/verify",
    response_model=AuditVerifyResponse,
    summary="Verify SHA-256 hash-chain integrity across compliance audit events",
)
def verify_audit_chain(
    request: Request,
    limit: int = Query(default=200, ge=1, le=1000),
    _user: User = Depends(require_permissions(Permission.AUDIT_READ)),
) -> AuditVerifyResponse:
    svc = _get_audit_service(request)
    events = svc.query(limit=limit)
    result: dict[str, Any] = svc.verify_chain(events)
    return AuditVerifyResponse(**result)

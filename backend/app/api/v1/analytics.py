"""Analytics & Per-Transaction Unit Economics REST APIs (Section G Analytics & Priority 3).

Endpoints:
- GET /api/v1/analytics/overview
- GET /api/v1/analytics/transactions
- GET /api/v1/analytics/agent-usage
- GET /api/v1/analytics/unit-economics

RBAC: Requires `ANALYTICS_READ_SUMMARY` (`DISTRIBUTOR_ADMIN`, `SALES_MANAGER`, `AUDITOR`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from app.core.exceptions import PersistenceError
from app.models.entities import User
from app.security.dependencies import require_permissions
from app.security.rbac import Permission
from app.services.cloud_telemetry_service import CloudTelemetryService
from app.services.unit_economics_service import UnitEconomicsService

router = APIRouter(prefix="/api/v1/analytics", tags=["Analytics & Unit Economics"])


def _get_service(request: Request) -> UnitEconomicsService:
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")
    return UnitEconomicsService(
        persistence=persistence,
        settings=request.app.state.settings,
        audit_service=getattr(request.app.state, "audit_service", None),
    )


@router.get(
    "/overview",
    summary="Operational & financial KPI overview",
)
def analytics_overview(
    request: Request,
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    user: User = Depends(require_permissions(Permission.ANALYTICS_READ_SUMMARY)),
) -> dict[str, Any]:
    svc = _get_service(request)
    return svc.get_overview(user=user, start_time=start_time, end_time=end_time)


@router.get(
    "/transactions",
    summary="Per-transaction cost ledger & daily trends",
)
def analytics_transactions(
    request: Request,
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(require_permissions(Permission.ANALYTICS_READ_SUMMARY)),
) -> dict[str, Any]:
    svc = _get_service(request)
    return svc.get_transaction_analytics(
        user=user,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
    )


@router.get(
    "/agent-usage",
    summary="Measured Vertex AI Gemini Live audio & token usage",
)
def analytics_agent_usage(
    request: Request,
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    user: User = Depends(require_permissions(Permission.ANALYTICS_READ_SUMMARY)),
) -> dict[str, Any]:
    svc = _get_service(request)
    return svc.get_agent_usage(user=user, start_time=start_time, end_time=end_time)


@router.get(
    "/unit-economics",
    summary="Concrete per-transaction unit economics & multi-volume scaling model",
)
def analytics_unit_economics(
    request: Request,
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    volumes: str = Query(
        default="100,500,1000,5000",
        description="Comma-separated daily transaction volumes for monthly scaling projections.",
    ),
    user: User = Depends(require_permissions(Permission.ANALYTICS_READ_SUMMARY)),
) -> dict[str, Any]:
    parsed_volumes: list[int] = []
    for raw in volumes.split(","):
        raw = raw.strip()
        if raw.isdigit() and int(raw) > 0:
            parsed_volumes.append(int(raw))
    svc = _get_service(request)
    return svc.get_unit_economics(
        user=user,
        daily_volumes=parsed_volumes or [100, 500, 1000, 5000],
        start_time=start_time,
        end_time=end_time,
    )


@router.get(
    "/cloud-telemetry",
    summary="Automatic live GCP cloud usage & live Cloud Billing Catalog SKU pricing",
)
def analytics_cloud_telemetry(
    request: Request,
    refresh: bool = Query(default=False, description="Force live refresh from Google Cloud Billing Catalog API"),
    user: User = Depends(require_permissions(Permission.ANALYTICS_READ_SUMMARY)),
) -> dict[str, Any]:
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")
    svc = CloudTelemetryService(persistence=persistence, settings=request.app.state.settings)
    return svc.get_cloud_telemetry(user=user, force_refresh=refresh)

"""System liveness, readiness, and active integration/persistence mode endpoints."""

from typing import Any

from fastapi import APIRouter, Request

router = APIRouter(tags=["System"])


@router.get("/health", summary="Service liveness probe")
def health(request: Request) -> dict[str, Any]:
    """Lightweight liveness check used by Cloud Run and load balancers."""
    settings = request.app.state.settings
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.app_version,
        "persistence_mode": settings.persistence_mode_label,
    }


@router.get("/api/v1/system/status", summary="Persistence, AI provider, and ERP mode status")
def system_status(request: Request) -> dict[str, Any]:
    """Return non-secret configuration and live persistence readiness status.

    Used by the UI to display the active persistence mode badge (`GCP_LIVE` vs `SQLITE_TEST`)
    and ERP integration mode (`LIVE_ODOO_ERP` vs `UNCONFIGURED`).
    """
    settings = request.app.state.settings
    persistence = getattr(request.app.state, "persistence", None)
    startup_error = getattr(request.app.state, "persistence_startup_error", None)
    erp = getattr(request.app.state, "erp", None)

    persistence_health = (
        persistence.health_check()
        if persistence is not None
        else {
            "persistence_mode": settings.persistence_mode_label,
            "operational": {"status": "unavailable"},
            "analytics": {"status": "unavailable"},
            "error": startup_error or "Persistence layer not initialized",
        }
    )

    erp_health = (
        erp.health_check()
        if erp is not None
        else {
            "status": "unconfigured",
            "provider": "ODOO",
            "integration_mode": "UNCONFIGURED",
        }
    )

    op_ok = persistence_health.get("operational", {}).get("status") == "healthy"
    an_ok = persistence_health.get("analytics", {}).get("status") == "healthy"
    erp_ok = erp_health.get("status") in ("healthy", "unconfigured")
    overall = "healthy" if (op_ok and an_ok and erp_ok and not startup_error) else "degraded"

    return {
        "status": overall,
        "config": settings.public_summary(),
        "persistence": persistence_health,
        "erp": erp_health,
        "startup_error": startup_error,
    }

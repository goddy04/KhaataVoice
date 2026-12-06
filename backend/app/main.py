"""KhaataVoice FastAPI application factory."""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.admin import router as admin_router
from app.api.v1.agent_sessions import router as agent_sessions_router
from app.api.v1.analytics import router as analytics_router
from app.api.v1.approvals import approvals_router, notifications_router
from app.api.v1.audit import router as audit_router
from app.api.v1.auth import router as auth_router
from app.api.v1.retailers import products_router, router as retailers_router
from app.api.v1.system import router as system_router
from app.api.v1.transactions import router as transactions_router
from app.api.v1.voice_ws import router as voice_ws_router
from app.core.config import Settings, get_settings
from app.core.exceptions import KhaataVoiceError
from app.core.logging import configure_logging
from app.erp.factory import create_erp_adapter
from app.erp.interfaces import ERPIntegrationAdapter
from app.persistence.factory import create_persistence_bundle
from app.persistence.interfaces import PersistenceBundle
from app.security.rate_limit import RateLimitMiddleware
from app.services.audit_service import AuditService

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    persistence_override: PersistenceBundle | None = None,
    erp_override: ERPIntegrationAdapter | None = None,
    genai_client_override: Any | None = None,
) -> FastAPI:
    """Create and configure the KhaataVoice FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = cfg
        app.state.persistence_startup_error = None
        app.state.erp = erp_override if erp_override is not None else create_erp_adapter(cfg)
        app.state.genai_client_override = genai_client_override
        bundle = persistence_override
        try:
            if bundle is None:
                bundle = create_persistence_bundle(cfg)
            bundle.initialize()
            app.state.persistence = bundle
            app.state.audit_service = AuditService(bundle.analytics)
            logger.info(
                "KhaataVoice backend started",
                extra={"context": {"persistence_mode": bundle.mode, "app_env": cfg.app_env}},
            )
        except Exception as exc:
            app.state.persistence = bundle
            app.state.audit_service = AuditService(bundle.analytics) if bundle is not None else None
            app.state.persistence_startup_error = str(exc)
            logger.error(
                "Persistence initialization failed during startup: %s",
                exc,
                extra={"context": {"persistence_mode": cfg.persistence_mode_label}},
            )

        yield

        if getattr(app.state, "persistence", None) is not None:
            app.state.persistence.close()
            logger.info("KhaataVoice persistence connections closed")

    app = FastAPI(
        title=f"{cfg.app_name} API",
        version=cfg.app_version,
        description=(
            "AI-powered real-time multilingual voice transaction platform for "
            "FMCG field distribution with live Odoo ERP, Cloud Firestore, BigQuery, "
            "and Vertex AI Gemini Live integration."
        ),
        lifespan=lifespan,
    )
    app.state.settings = cfg

    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Rate limiting middleware
    app.add_middleware(
        RateLimitMiddleware,
        general_limit=cfg.rate_limit_requests_per_minute,
        auth_limit=cfg.auth_rate_limit_per_minute,
        enabled=cfg.rate_limit_enabled,
    )

    # Request tracing, security headers & structured access logging
    @app.middleware("http")
    async def request_tracing_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or f"req_{uuid4().hex[:12]}"
        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/v1/auth/"):
            response.headers["Cache-Control"] = "no-store"
        logger.info(
            "HTTP request completed",
            extra={
                "context": {
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                }
            },
        )
        return response

    # Global typed exception handler
    @app.exception_handler(KhaataVoiceError)
    async def khaatavoice_exception_handler(request: Request, exc: KhaataVoiceError):
        headers = {}
        if exc.status_code == 401:
            headers["WWW-Authenticate"] = "Bearer"
        retry_after = getattr(exc, "retry_after_seconds", None)
        if retry_after is not None:
            headers["Retry-After"] = str(retry_after)
        return JSONResponse(
            status_code=exc.status_code,
            headers=headers,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "path": request.url.path,
                }
            },
        )

    app.include_router(system_router)
    app.include_router(auth_router)
    app.include_router(retailers_router)
    app.include_router(products_router)
    app.include_router(transactions_router)
    app.include_router(audit_router)
    app.include_router(admin_router)
    app.include_router(approvals_router)
    app.include_router(notifications_router)
    app.include_router(agent_sessions_router)
    app.include_router(voice_ws_router)
    app.include_router(analytics_router)
    return app


app = create_app()

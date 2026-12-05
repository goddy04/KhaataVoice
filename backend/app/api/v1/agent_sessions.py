"""Agent Sessions & Governed Tool Loop REST APIs (Section G).

Endpoints:
- POST /api/v1/agent/sessions
- GET  /api/v1/agent/sessions
- GET  /api/v1/agent/sessions/{session_id}
- POST /api/v1/agent/sessions/{session_id}/events
- POST /api/v1/agent/sessions/{session_id}/close
- GET  /api/v1/agent/tools
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from app.agent.governance_gateway import GovernanceAgentGateway
from app.agent.tool_schemas import ToolExecutionResult, get_gemini_tool_declarations
from app.core.exceptions import ERPNotConfiguredError, PersistenceError
from app.models.entities import AgentSession, Transaction, User
from app.models.enums import SessionState
from app.security.dependencies import get_current_user

router = APIRouter(prefix="/api/v1/agent", tags=["Agent Sessions & Governance"])


class CreateSessionRequest(BaseModel):
    retailer_id: str | None = Field(default=None, max_length=150)
    channel: str = Field(default="web_audio_pwa", max_length=64)


class SessionEventRequest(BaseModel):
    event_type: Literal[
        "STATE_TRANSITION",
        "TRANSCRIPT_APPEND",
        "TOOL_CALL",
        "BARGE_IN_CORRECTION",
        "CLARIFICATION_REQUESTED",
    ]
    # For STATE_TRANSITION / CLARIFICATION_REQUESTED
    target_state: SessionState | None = None
    # For TRANSCRIPT_APPEND / BARGE_IN_CORRECTION / CLARIFICATION_REQUESTED
    speaker: Literal["representative", "agent", "system"] | None = None
    text: str | None = Field(default=None, max_length=2000)
    language_hint: str | None = Field(default=None, max_length=32)
    interrupted: bool = False
    # For TOOL_CALL
    tool_name: str | None = Field(default=None, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)


class SessionEventResponse(BaseModel):
    session: AgentSession
    tool_result: ToolExecutionResult | None = None


class SessionListResponse(BaseModel):
    count: int
    sessions: list[AgentSession]


class SessionDetailResponse(BaseModel):
    session: AgentSession
    active_transaction: Transaction | None = None


class CloseSessionRequest(BaseModel):
    reason: str = Field(default="USER_CLOSED", max_length=120)


def _get_gateway(request: Request) -> GovernanceAgentGateway:
    persistence = getattr(request.app.state, "persistence", None)
    if persistence is None:
        raise PersistenceError("Persistence layer is unavailable")
    erp = getattr(request.app.state, "erp", None)
    if erp is None:
        raise ERPNotConfiguredError("Live Odoo ERP integration is not configured")
    return GovernanceAgentGateway(
        persistence=persistence,
        erp=erp,
        settings=request.app.state.settings,
        audit_service=getattr(request.app.state, "audit_service", None),
    )


@router.get("/tools", summary="List allowlisted Gemini agent tool contracts")
def list_governed_tools(
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    decls = get_gemini_tool_declarations()
    return {"count": len(decls), "tools": decls}


@router.post("/sessions", response_model=AgentSession, status_code=201, summary="Start a persisted AgentSession")
def create_session(
    body: CreateSessionRequest,
    request: Request,
    user: User = Depends(get_current_user),
) -> AgentSession:
    gw = _get_gateway(request)
    return gw.session_service.create_session(
        user=user,
        retailer_id=body.retailer_id,
        channel=body.channel,
    )


@router.get("/sessions", response_model=SessionListResponse, summary="List RBAC-scoped agent sessions")
def list_sessions(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> SessionListResponse:
    gw = _get_gateway(request)
    items = gw.session_service.list_sessions(user=user, limit=limit)
    return SessionListResponse(count=len(items), sessions=items)


@router.get(
    "/sessions/{session_id}",
    response_model=SessionDetailResponse,
    summary="Get persisted session state, active transaction, and tool call history",
)
def get_session(
    session_id: str,
    request: Request,
    user: User = Depends(get_current_user),
) -> SessionDetailResponse:
    gw = _get_gateway(request)
    session = gw.session_service.get_session(session_id=session_id, user=user)
    active_txn = (
        request.app.state.persistence.operational.get_transaction(session.current_transaction_id)
        if session.current_transaction_id
        else None
    )
    return SessionDetailResponse(session=session, active_transaction=active_txn)


@router.post(
    "/sessions/{session_id}/events",
    response_model=SessionEventResponse,
    summary="Dispatch a state transition, transcript, barge-in, or governed tool call event",
)
def post_session_event(
    session_id: str,
    body: SessionEventRequest,
    request: Request,
    user: User = Depends(get_current_user),
) -> SessionEventResponse:
    gw = _get_gateway(request)
    session = gw.session_service.require_active_owned_session(session_id=session_id, user=user)

    if body.event_type == "TOOL_CALL":
        result = gw.execute_tool(
            session_id=session.id,
            actor=user,
            tool_name=body.tool_name or "",
            arguments=body.arguments,
            raise_on_error=True,
        )
        refreshed = gw.session_service.get_session(session_id=session.id, user=user)
        return SessionEventResponse(session=refreshed, tool_result=result)

    if body.event_type == "STATE_TRANSITION":
        target = body.target_state or SessionState.PROCESSING
        updated = gw.session_service.transition_state(session=session, new_state=target)
        return SessionEventResponse(session=updated)

    if body.event_type == "TRANSCRIPT_APPEND":
        updated = gw.session_service.append_transcript(
            session=session,
            speaker=body.speaker or "representative",
            text=body.text or "",
            language_hint=body.language_hint,
            interrupted=body.interrupted,
        )
        return SessionEventResponse(session=updated)

    if body.event_type == "BARGE_IN_CORRECTION":
        updated = gw.session_service.append_transcript(
            session=session,
            speaker=body.speaker or "representative",
            text=body.text or "",
            language_hint=body.language_hint,
            interrupted=True,
        )
        updated = gw.session_service.transition_state(
            session=updated,
            new_state=SessionState.PROCESSING,
            metadata_updates={"last_barge_in_text": body.text or ""},
        )
        return SessionEventResponse(session=updated)

    # CLARIFICATION_REQUESTED
    updated = gw.session_service.append_transcript(
        session=session,
        speaker="agent",
        text=body.text or "Could you please clarify the retailer or amount?",
        language_hint=body.language_hint,
    )
    updated = gw.session_service.transition_state(
        session=updated,
        new_state=SessionState.NEEDS_CLARIFICATION,
    )
    return SessionEventResponse(session=updated)


@router.post("/sessions/{session_id}/close", response_model=AgentSession, summary="Close an active agent session")
def close_session(
    session_id: str,
    request: Request,
    body: CloseSessionRequest | None = None,
    user: User = Depends(get_current_user),
) -> AgentSession:
    gw = _get_gateway(request)
    reason = body.reason if body else "USER_CLOSED"
    return gw.session_service.close_session(session_id=session_id, user=user, reason=reason)

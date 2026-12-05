"""Persisted 11-state Agent Session Service (masterPrompt.md Section D.6).

Maintains authoritative conversation & transaction context in Cloud Firestore (or SQLite
in offline tests) rather than relying solely on Gemini's ephemeral conversational memory.
Never stores raw audio indefinitely.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.config import Settings
from app.core.exceptions import (
    AuthorizationError,
    EntityNotFoundError,
    InvalidStateTransitionError,
)
from app.models.entities import AgentSession, User, utc_now
from app.models.enums import ActorType, SessionState
from app.persistence.interfaces import PersistenceBundle
from app.security.rbac import Permission, has_permission
from app.services.audit_service import AuditService


class AgentSessionService:
    """Manages persisted AgentSession lifecycles, 11 states, transcripts, and TTL."""

    def __init__(
        self,
        *,
        persistence: PersistenceBundle,
        settings: Settings,
        audit_service: AuditService | None = None,
    ) -> None:
        self._persistence = persistence
        self._settings = settings
        self._audit = audit_service or AuditService(persistence.analytics)

    def create_session(
        self,
        *,
        user: User,
        retailer_id: str | None = None,
        channel: str = "web_audio_pwa",
    ) -> AgentSession:
        if not has_permission(user, Permission.AGENT_SESSION_USE):
            raise AuthorizationError(
                f"Role '{user.role.value}' is not authorized to start voice agent sessions"
            )

        now_iso = utc_now().isoformat()
        session = AgentSession(
            user_id=user.id,
            session_status=SessionState.IDLE,
            retailer_id=retailer_id,
            context_metadata={
                "channel": channel,
                "distributor_id": user.assigned_distributor,
                "transcript": [],
                "extracted_transaction": None,
                "transaction_version": None,
                "validation_result": None,
                "confirmation_status": None,
                "approval_status": None,
                "erp_execution_status": None,
                "tool_invocations": [],
                "last_activity_at": now_iso,
            },
        )
        saved = self._persistence.operational.create_session(session)
        self._audit.record(
            actor_type=ActorType.USER,
            actor_id=user.id,
            session_id=saved.id,
            retailer_id=retailer_id,
            event_type="AGENT_SESSION_STARTED",
            result_status="SUCCESS",
            request_metadata={"channel": channel},
        )
        return saved

    def _is_expired(self, session: AgentSession) -> bool:
        ttl = timedelta(minutes=self._settings.agent_session_ttl_minutes)
        last_raw = session.context_metadata.get("last_activity_at")
        anchor = session.started_at
        if isinstance(last_raw, str):
            try:
                anchor = datetime.fromisoformat(last_raw)
            except ValueError:
                anchor = session.started_at
        if anchor.tzinfo is None:
            anchor = anchor.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - anchor > ttl

    def require_active_owned_session(self, *, session_id: str, user: User) -> AgentSession:
        session = self._persistence.operational.get_session(session_id)
        if session is None:
            raise EntityNotFoundError("AgentSession", session_id)
        if session.user_id != user.id:
            raise AuthorizationError("Cannot access or mutate another user's agent session")
        if session.ended_at is not None:
            raise InvalidStateTransitionError("Agent session is already closed")
        if self._is_expired(session):
            session.ended_at = utc_now()
            session.session_status = SessionState.FAILED
            session.context_metadata["close_reason"] = "SESSION_EXPIRED"
            self._persistence.operational.update_session(session)
            raise InvalidStateTransitionError("Agent session has expired; please start a new session")
        return session

    def get_session(self, *, session_id: str, user: User) -> AgentSession:
        session = self._persistence.operational.get_session(session_id)
        if session is None:
            raise EntityNotFoundError("AgentSession", session_id)
        if session.user_id != user.id:
            if not has_permission(user, Permission.TRANSACTION_READ_DISTRIBUTOR):
                raise AuthorizationError("Not authorized to view this agent session")
            dist = session.context_metadata.get("distributor_id")
            if dist and dist != user.assigned_distributor:
                raise AuthorizationError("Cannot view agent session outside assigned distributor")
        return session

    def list_sessions(self, *, user: User, limit: int = 50) -> list[AgentSession]:
        if has_permission(user, Permission.TRANSACTION_READ_DISTRIBUTOR):
            sessions = self._persistence.operational.list_sessions(limit=limit)
            return [
                s
                for s in sessions
                if s.context_metadata.get("distributor_id") in (None, user.assigned_distributor)
            ]
        if has_permission(user, Permission.AGENT_SESSION_USE):
            return self._persistence.operational.list_sessions(user_id=user.id, limit=limit)
        raise AuthorizationError("Not authorized to list agent sessions")

    def transition_state(
        self,
        *,
        session: AgentSession,
        new_state: SessionState,
        metadata_updates: dict[str, Any] | None = None,
    ) -> AgentSession:
        session.session_status = new_state
        meta = dict(session.context_metadata)
        if metadata_updates:
            meta.update(metadata_updates)
        meta["last_activity_at"] = utc_now().isoformat()
        session.context_metadata = meta
        return self._persistence.operational.update_session(session)

    def append_transcript(
        self,
        *,
        session: AgentSession,
        speaker: str,
        text: str,
        language_hint: str | None = None,
        interrupted: bool = False,
    ) -> AgentSession:
        meta = dict(session.context_metadata)
        transcript = list(meta.get("transcript") or [])
        transcript.append(
            {
                "speaker": speaker,
                "text": text,
                "language_hint": language_hint,
                "interrupted": interrupted,
                "timestamp": utc_now().isoformat(),
            }
        )
        # Keep bounded transcript window in session metadata
        meta["transcript"] = transcript[-100:]
        meta["last_activity_at"] = utc_now().isoformat()
        session.context_metadata = meta
        return self._persistence.operational.update_session(session)

    def close_session(self, *, session_id: str, user: User, reason: str = "USER_CLOSED") -> AgentSession:
        session = self._persistence.operational.get_session(session_id)
        if session is None:
            raise EntityNotFoundError("AgentSession", session_id)
        if session.user_id != user.id:
            raise AuthorizationError("Cannot close another user's agent session")
        if session.ended_at is not None:
            return session

        session.ended_at = utc_now()
        meta = dict(session.context_metadata)
        meta["close_reason"] = reason
        meta["last_activity_at"] = utc_now().isoformat()
        session.context_metadata = meta
        saved = self._persistence.operational.update_session(session)

        self._audit.record(
            actor_type=ActorType.USER,
            actor_id=user.id,
            session_id=saved.id,
            transaction_id=saved.current_transaction_id,
            retailer_id=saved.retailer_id,
            event_type="AGENT_SESSION_CLOSED",
            result_status="SUCCESS",
            request_metadata={"reason": reason, "final_state": saved.session_status.value},
        )
        return saved

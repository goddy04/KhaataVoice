"""Tamper-evident SHA-256 hash-chained Audit Service (masterPrompt.md Section F.8).

Every AuditEvent is scrubbed of sensitive keys, linked cryptographically to the
preceding event's `event_hash` (starting from `GENESIS`), and appended to BigQuery
(`khaatavoice_audit.audit_events`) in GCP_LIVE mode or SQLite in offline unit tests.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any

from app.core.logging import redact_payload
from app.models.entities import AuditEvent
from app.models.enums import ActorType
from app.persistence.interfaces import AnalyticsRepository

logger = logging.getLogger(__name__)

GENESIS_HASH = "GENESIS"


def _normalize_timestamp(ts: datetime) -> str:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    else:
        ts = ts.astimezone(timezone.utc)
    return ts.isoformat(timespec="microseconds")


def compute_event_hash(event: AuditEvent, previous_hash: str) -> str:
    """Compute canonical SHA-256 digest over an AuditEvent's immutable compliance fields."""
    canonical_payload = {
        "id": event.id,
        "actor_type": event.actor_type.value,
        "actor_id": event.actor_id,
        "session_id": event.session_id,
        "transaction_id": event.transaction_id,
        "retailer_id": event.retailer_id,
        "event_type": event.event_type,
        "tool_name": event.tool_name,
        "request_metadata": redact_payload(event.request_metadata),
        "response_metadata": redact_payload(event.response_metadata),
        "result_status": event.result_status,
        "previous_hash": previous_hash,
        "timestamp": _normalize_timestamp(event.timestamp),
    }
    encoded = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class AuditService:
    """Thread-safe tamper-evident audit emitter and chain verifier."""

    def __init__(self, analytics_repo: AnalyticsRepository) -> None:
        self._repo = analytics_repo
        self._lock = threading.RLock()
        self._last_hash: str | None = None

    def _get_previous_hash_locked(self) -> str:
        if self._last_hash is not None:
            return self._last_hash
        try:
            recent = self._repo.query_audit_events(limit=1)
            if recent and recent[0].event_hash:
                self._last_hash = recent[0].event_hash
                return self._last_hash
        except Exception as exc:
            logger.warning("Could not seed audit chain tip from analytics store: %s", exc)
        self._last_hash = GENESIS_HASH
        return self._last_hash

    def record(
        self,
        *,
        actor_type: ActorType,
        actor_id: str,
        event_type: str,
        result_status: str,
        session_id: str | None = None,
        transaction_id: str | None = None,
        retailer_id: str | None = None,
        tool_name: str | None = None,
        request_metadata: dict[str, Any] | None = None,
        response_metadata: dict[str, Any] | None = None,
        strict: bool = False,
    ) -> AuditEvent | None:
        """Scrub, SHA-256 chain-hash, and append an AuditEvent.

        By default (`strict=False`), transient analytics write failures are logged
        without crashing live user flows; set `strict=True` to propagate errors.
        """
        redacted_req = redact_payload(request_metadata or {})
        redacted_res = redact_payload(response_metadata or {})
        with self._lock:
            prev_hash = self._get_previous_hash_locked()
            event = AuditEvent(
                actor_type=actor_type,
                actor_id=actor_id,
                session_id=session_id,
                transaction_id=transaction_id,
                retailer_id=retailer_id,
                event_type=event_type,
                tool_name=tool_name,
                request_metadata=redacted_req,
                response_metadata=redacted_res,
                result_status=result_status,
                previous_hash=prev_hash,
            )
            event.event_hash = compute_event_hash(event, prev_hash)
            try:
                persisted = self._repo.append_audit_event(event)
                self._last_hash = persisted.event_hash
                return persisted
            except Exception as exc:
                logger.warning("Failed to persist hash-chained audit event '%s': %s", event_type, exc)
                if strict:
                    raise
                return None

    def query(
        self,
        *,
        actor_id: str | None = None,
        retailer_id: str | None = None,
        transaction_id: str | None = None,
        event_type: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 100,
    ) -> list[AuditEvent]:
        return self._repo.query_audit_events(
            actor_id=actor_id,
            retailer_id=retailer_id,
            transaction_id=transaction_id,
            event_type=event_type,
            start_time=start_time,
            end_time=end_time,
            limit=limit,
        )

    @staticmethod
    def verify_chain(events: list[AuditEvent]) -> dict[str, Any]:
        """Verify cryptographic hash integrity across a list of AuditEvents.

        Accepts events in any order; sorts chronologically (`timestamp` asc) before verifying.
        Verifies:
        1. Every hashed event's `event_hash` matches `compute_event_hash(event, event.previous_hash)`.
        2. Consecutive hashed events satisfy `current.previous_hash == prior.event_hash`.
        """
        ordered = sorted(events, key=lambda e: (_normalize_timestamp(e.timestamp), e.id))
        broken: list[str] = []
        prior_hash: str | None = None
        checked = 0

        for ev in ordered:
            if not ev.event_hash or not ev.previous_hash:
                # Legacy/unhashed record before hash chaining
                continue
            checked += 1
            expected = compute_event_hash(ev, ev.previous_hash)
            if ev.event_hash != expected:
                broken.append(ev.id)
            elif prior_hash is not None and ev.previous_hash != prior_hash:
                broken.append(ev.id)
            prior_hash = ev.event_hash

        return {
            "checked_count": checked,
            "total_events": len(ordered),
            "intact": len(broken) == 0,
            "broken_event_ids": broken,
        }

"""SQLite operational & analytics repositories — strictly for offline unit testing.

Selected ONLY when `DATA_BACKEND=sqlite`. Never presented as GCP live mode.
Enforces identical domain contracts, indexes, and unique idempotency constraints.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.exceptions import (
    DuplicateEntityError,
    DuplicateIdempotencyKeyError,
    EntityNotFoundError,
)
from app.core.logging import redact_payload
from app.models.entities import (
    AgentSession,
    AuditEvent,
    CostAssumptions,
    HITLException,
    Notification,
    PolicyRule,
    Retailer,
    Transaction,
    TransactionConfirmation,
    TransactionUsageCost,
    User,
    utc_now,
)
from app.models.enums import ApprovalStatus, TransactionStatus
from app.persistence.interfaces import AnalyticsRepository, OperationalRepository

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    assigned_distributor TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_users_distributor ON users(assigned_distributor);

CREATE TABLE IF NOT EXISTS retailers (
    id TEXT PRIMARY KEY,
    external_erp_id TEXT NOT NULL UNIQUE,
    distributor_id TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_retailers_distributor ON retailers(distributor_id);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    retailer_id TEXT NOT NULL,
    representative_id TEXT NOT NULL,
    transaction_status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transactions_retailer ON transactions(retailer_id);
CREATE INDEX IF NOT EXISTS idx_transactions_rep ON transactions(representative_id);
CREATE INDEX IF NOT EXISTS idx_transactions_status ON transactions(transaction_status);

CREATE TABLE IF NOT EXISTS agent_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON agent_sessions(user_id);

CREATE TABLE IF NOT EXISTS transaction_confirmations (
    id TEXT PRIMARY KEY,
    transaction_id TEXT NOT NULL,
    transaction_version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_confirmations_txn ON transaction_confirmations(transaction_id);

CREATE TABLE IF NOT EXISTS policy_rules (
    id TEXT PRIMARY KEY,
    active_status INTEGER NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_policies_active ON policy_rules(active_status);

CREATE TABLE IF NOT EXISTS hitl_exceptions (
    id TEXT PRIMARY KEY,
    transaction_id TEXT NOT NULL,
    assigned_manager_id TEXT NOT NULL,
    representative_id TEXT NOT NULL,
    approval_status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hitl_manager ON hitl_exceptions(assigned_manager_id);
CREATE INDEX IF NOT EXISTS idx_hitl_status ON hitl_exceptions(approval_status);

CREATE TABLE IF NOT EXISTS audit_events (
    id TEXT PRIMARY KEY,
    actor_id TEXT NOT NULL,
    retailer_id TEXT,
    transaction_id TEXT,
    event_type TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_events(timestamp);
CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_events(actor_id);
CREATE INDEX IF NOT EXISTS idx_audit_txn ON audit_events(transaction_id);

CREATE TABLE IF NOT EXISTS transaction_usage_costs (
    id TEXT PRIMARY KEY,
    transaction_id TEXT NOT NULL,
    session_id TEXT,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_costs_txn ON transaction_usage_costs(transaction_id);
CREATE INDEX IF NOT EXISTS idx_costs_created ON transaction_usage_costs(created_at);

CREATE TABLE IF NOT EXISTS revoked_tokens (
    jti TEXT PRIMARY KEY,
    expires_at TEXT NOT NULL,
    revoked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    is_read INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id);

CREATE TABLE IF NOT EXISTS cost_assumptions (
    distributor_id TEXT PRIMARY KEY,
    updated_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
"""


class SQLiteConnectionManager:
    """Thread-safe SQLite connection manager for offline unit tests."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

    @property
    def lock(self) -> threading.RLock:
        return self._lock

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    def initialize(self) -> None:
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class SQLiteOperationalRepository(OperationalRepository):
    """Offline test SQLite implementation of OperationalRepository."""

    def __init__(self, manager: SQLiteConnectionManager) -> None:
        self._mgr = manager

    def initialize(self) -> None:
        self._mgr.initialize()

    def health_check(self) -> dict[str, Any]:
        try:
            with self._mgr.lock:
                self._mgr.conn.execute("SELECT 1").fetchone()
            return {
                "status": "healthy",
                "engine": "sqlite-offline-test",
                "db_path": self._mgr.db_path,
            }
        except Exception as exc:
            return {"status": "degraded", "engine": "sqlite-offline-test", "error": str(exc)}

    def close(self) -> None:
        self._mgr.close()

    # ------------------------------------------------------------------ Users
    def create_user(self, user: User) -> User:
        try:
            with self._mgr.lock:
                self._mgr.conn.execute(
                    "INSERT INTO users (id, email, assigned_distributor, payload) VALUES (?, ?, ?, ?)",
                    (user.id, user.email, user.assigned_distributor, user.model_dump_json()),
                )
                self._mgr.conn.commit()
            return user
        except sqlite3.IntegrityError as exc:
            raise DuplicateEntityError("User", "email", user.email) from exc

    def get_user(self, user_id: str) -> User | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute("SELECT payload FROM users WHERE id = ?", (user_id,)).fetchone()
        return User.model_validate_json(row["payload"]) if row else None

    def get_user_by_email(self, email: str) -> User | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT payload FROM users WHERE email = ?", (email.lower(),)
            ).fetchone()
        return User.model_validate_json(row["payload"]) if row else None

    def list_users(self, distributor_id: str | None = None) -> list[User]:
        with self._mgr.lock:
            if distributor_id:
                rows = self._mgr.conn.execute(
                    "SELECT payload FROM users WHERE assigned_distributor = ?", (distributor_id,)
                ).fetchall()
            else:
                rows = self._mgr.conn.execute("SELECT payload FROM users").fetchall()
        return [User.model_validate_json(r["payload"]) for r in rows]

    def update_user(self, user: User) -> User:
        user.updated_at = utc_now()
        with self._mgr.lock:
            cur = self._mgr.conn.execute(
                "UPDATE users SET email = ?, assigned_distributor = ?, payload = ? WHERE id = ?",
                (user.email, user.assigned_distributor, user.model_dump_json(), user.id),
            )
            self._mgr.conn.commit()
        if cur.rowcount == 0:
            raise EntityNotFoundError("User", user.id)
        return user

    # -------------------------------------------------------------- Retailers
    def upsert_retailer(self, retailer: Retailer) -> Retailer:
        retailer.updated_at = utc_now()
        with self._mgr.lock:
            self._mgr.conn.execute(
                """
                INSERT INTO retailers (id, external_erp_id, distributor_id, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    external_erp_id = excluded.external_erp_id,
                    distributor_id = excluded.distributor_id,
                    payload = excluded.payload
                """,
                (
                    retailer.id,
                    retailer.external_erp_id,
                    retailer.distributor_id,
                    retailer.model_dump_json(),
                ),
            )
            self._mgr.conn.commit()
        return retailer

    def get_retailer(self, retailer_id: str) -> Retailer | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT payload FROM retailers WHERE id = ?", (retailer_id,)
            ).fetchone()
        return Retailer.model_validate_json(row["payload"]) if row else None

    def get_retailer_by_external_id(self, external_erp_id: str) -> Retailer | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT payload FROM retailers WHERE external_erp_id = ?", (external_erp_id,)
            ).fetchone()
        return Retailer.model_validate_json(row["payload"]) if row else None

    def list_retailers(self, distributor_id: str | None = None) -> list[Retailer]:
        with self._mgr.lock:
            if distributor_id:
                rows = self._mgr.conn.execute(
                    "SELECT payload FROM retailers WHERE distributor_id = ?", (distributor_id,)
                ).fetchall()
            else:
                rows = self._mgr.conn.execute("SELECT payload FROM retailers").fetchall()
        return [Retailer.model_validate_json(r["payload"]) for r in rows]

    # ----------------------------------------------------------- Transactions
    def create_transaction(self, txn: Transaction) -> Transaction:
        try:
            with self._mgr.lock:
                self._mgr.conn.execute(
                    """
                    INSERT INTO transactions
                        (id, idempotency_key, retailer_id, representative_id, transaction_status, created_at, payload)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        txn.id,
                        txn.idempotency_key,
                        txn.retailer_id,
                        txn.representative_id,
                        txn.transaction_status.value,
                        txn.created_at.isoformat(),
                        txn.model_dump_json(),
                    ),
                )
                self._mgr.conn.commit()
            return txn
        except sqlite3.IntegrityError as exc:
            raise DuplicateIdempotencyKeyError(txn.idempotency_key) from exc

    def get_transaction(self, transaction_id: str) -> Transaction | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT payload FROM transactions WHERE id = ?", (transaction_id,)
            ).fetchone()
        return Transaction.model_validate_json(row["payload"]) if row else None

    def get_transaction_by_idempotency_key(self, idempotency_key: str) -> Transaction | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT payload FROM transactions WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
        return Transaction.model_validate_json(row["payload"]) if row else None

    def list_transactions(
        self,
        *,
        retailer_id: str | None = None,
        representative_id: str | None = None,
        status: TransactionStatus | None = None,
        limit: int = 100,
    ) -> list[Transaction]:
        clauses = ["1 = 1"]
        params: list[Any] = []
        if retailer_id:
            clauses.append("retailer_id = ?")
            params.append(retailer_id)
        if representative_id:
            clauses.append("representative_id = ?")
            params.append(representative_id)
        if status:
            clauses.append("transaction_status = ?")
            params.append(status.value)
        params.append(limit)
        sql = (
            f"SELECT payload FROM transactions WHERE {' AND '.join(clauses)} "
            f"ORDER BY created_at DESC LIMIT ?"
        )
        with self._mgr.lock:
            rows = self._mgr.conn.execute(sql, params).fetchall()
        return [Transaction.model_validate_json(r["payload"]) for r in rows]

    def update_transaction(self, txn: Transaction) -> Transaction:
        txn.updated_at = utc_now()
        with self._mgr.lock:
            cur = self._mgr.conn.execute(
                """
                UPDATE transactions
                SET retailer_id = ?, representative_id = ?, transaction_status = ?, payload = ?
                WHERE id = ?
                """,
                (
                    txn.retailer_id,
                    txn.representative_id,
                    txn.transaction_status.value,
                    txn.model_dump_json(),
                    txn.id,
                ),
            )
            self._mgr.conn.commit()
        if cur.rowcount == 0:
            raise EntityNotFoundError("Transaction", txn.id)
        return txn

    # --------------------------------------------------------- Agent Sessions
    def create_session(self, session: AgentSession) -> AgentSession:
        with self._mgr.lock:
            self._mgr.conn.execute(
                "INSERT INTO agent_sessions (id, user_id, started_at, payload) VALUES (?, ?, ?, ?)",
                (session.id, session.user_id, session.started_at.isoformat(), session.model_dump_json()),
            )
            self._mgr.conn.commit()
        return session

    def get_session(self, session_id: str) -> AgentSession | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT payload FROM agent_sessions WHERE id = ?", (session_id,)
            ).fetchone()
        return AgentSession.model_validate_json(row["payload"]) if row else None

    def update_session(self, session: AgentSession) -> AgentSession:
        with self._mgr.lock:
            cur = self._mgr.conn.execute(
                "UPDATE agent_sessions SET payload = ? WHERE id = ?",
                (session.model_dump_json(), session.id),
            )
            self._mgr.conn.commit()
        if cur.rowcount == 0:
            raise EntityNotFoundError("AgentSession", session.id)
        return session

    def list_sessions(self, user_id: str | None = None, limit: int = 50) -> list[AgentSession]:
        with self._mgr.lock:
            if user_id:
                rows = self._mgr.conn.execute(
                    "SELECT payload FROM agent_sessions WHERE user_id = ? ORDER BY started_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
            else:
                rows = self._mgr.conn.execute(
                    "SELECT payload FROM agent_sessions ORDER BY started_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [AgentSession.model_validate_json(r["payload"]) for r in rows]

    # ---------------------------------------------- Transaction Confirmations
    def create_confirmation(self, confirmation: TransactionConfirmation) -> TransactionConfirmation:
        with self._mgr.lock:
            self._mgr.conn.execute(
                """
                INSERT INTO transaction_confirmations
                    (id, transaction_id, transaction_version, created_at, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    confirmation.id,
                    confirmation.transaction_id,
                    confirmation.transaction_version,
                    confirmation.created_at.isoformat(),
                    confirmation.model_dump_json(),
                ),
            )
            self._mgr.conn.commit()
        return confirmation

    def get_confirmation(self, confirmation_id: str) -> TransactionConfirmation | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT payload FROM transaction_confirmations WHERE id = ?", (confirmation_id,)
            ).fetchone()
        return TransactionConfirmation.model_validate_json(row["payload"]) if row else None

    def list_confirmations_for_transaction(self, transaction_id: str) -> list[TransactionConfirmation]:
        with self._mgr.lock:
            rows = self._mgr.conn.execute(
                "SELECT payload FROM transaction_confirmations WHERE transaction_id = ? ORDER BY created_at DESC",
                (transaction_id,),
            ).fetchall()
        return [TransactionConfirmation.model_validate_json(r["payload"]) for r in rows]

    def update_confirmation(self, confirmation: TransactionConfirmation) -> TransactionConfirmation:
        with self._mgr.lock:
            cur = self._mgr.conn.execute(
                "UPDATE transaction_confirmations SET payload = ? WHERE id = ?",
                (confirmation.model_dump_json(), confirmation.id),
            )
            self._mgr.conn.commit()
        if cur.rowcount == 0:
            raise EntityNotFoundError("TransactionConfirmation", confirmation.id)
        return confirmation

    # ----------------------------------------------------------- Policy Rules
    def create_policy_rule(self, rule: PolicyRule) -> PolicyRule:
        with self._mgr.lock:
            self._mgr.conn.execute(
                "INSERT INTO policy_rules (id, active_status, payload) VALUES (?, ?, ?)",
                (rule.id, int(rule.active_status), rule.model_dump_json()),
            )
            self._mgr.conn.commit()
        return rule

    def get_policy_rule(self, policy_id: str) -> PolicyRule | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT payload FROM policy_rules WHERE id = ?", (policy_id,)
            ).fetchone()
        return PolicyRule.model_validate_json(row["payload"]) if row else None

    def list_policy_rules(self, active_only: bool = False) -> list[PolicyRule]:
        with self._mgr.lock:
            if active_only:
                rows = self._mgr.conn.execute(
                    "SELECT payload FROM policy_rules WHERE active_status = 1"
                ).fetchall()
            else:
                rows = self._mgr.conn.execute("SELECT payload FROM policy_rules").fetchall()
        return [PolicyRule.model_validate_json(r["payload"]) for r in rows]

    def update_policy_rule(self, rule: PolicyRule) -> PolicyRule:
        rule.updated_at = utc_now()
        with self._mgr.lock:
            cur = self._mgr.conn.execute(
                "UPDATE policy_rules SET active_status = ?, payload = ? WHERE id = ?",
                (int(rule.active_status), rule.model_dump_json(), rule.id),
            )
            self._mgr.conn.commit()
        if cur.rowcount == 0:
            raise EntityNotFoundError("PolicyRule", rule.id)
        return rule

    # -------------------------------------------------------- HITL Exceptions
    def create_hitl_exception(self, exc: HITLException) -> HITLException:
        with self._mgr.lock:
            self._mgr.conn.execute(
                """
                INSERT INTO hitl_exceptions
                    (id, transaction_id, assigned_manager_id, representative_id, approval_status, created_at, payload)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    exc.id,
                    exc.transaction_id,
                    exc.assigned_manager_id,
                    exc.representative_id,
                    exc.approval_status.value,
                    exc.created_at.isoformat(),
                    exc.model_dump_json(),
                ),
            )
            self._mgr.conn.commit()
        return exc

    def get_hitl_exception(self, exception_id: str) -> HITLException | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT payload FROM hitl_exceptions WHERE id = ?", (exception_id,)
            ).fetchone()
        return HITLException.model_validate_json(row["payload"]) if row else None

    def list_hitl_exceptions(
        self,
        *,
        assigned_manager_id: str | None = None,
        representative_id: str | None = None,
        approval_status: ApprovalStatus | None = None,
        limit: int = 100,
    ) -> list[HITLException]:
        clauses = ["1 = 1"]
        params: list[Any] = []
        if assigned_manager_id:
            clauses.append("assigned_manager_id = ?")
            params.append(assigned_manager_id)
        if representative_id:
            clauses.append("representative_id = ?")
            params.append(representative_id)
        if approval_status:
            clauses.append("approval_status = ?")
            params.append(approval_status.value)
        params.append(limit)
        sql = (
            f"SELECT payload FROM hitl_exceptions WHERE {' AND '.join(clauses)} "
            f"ORDER BY created_at DESC LIMIT ?"
        )
        with self._mgr.lock:
            rows = self._mgr.conn.execute(sql, params).fetchall()
        return [HITLException.model_validate_json(r["payload"]) for r in rows]

    def update_hitl_exception(self, exc: HITLException) -> HITLException:
        with self._mgr.lock:
            cur = self._mgr.conn.execute(
                """
                UPDATE hitl_exceptions
                SET assigned_manager_id = ?, approval_status = ?, payload = ?
                WHERE id = ?
                """,
                (exc.assigned_manager_id, exc.approval_status.value, exc.model_dump_json(), exc.id),
            )
            self._mgr.conn.commit()
        if cur.rowcount == 0:
            raise EntityNotFoundError("HITLException", exc.id)
        return exc

    # ------------------------------------------------------- Token Revocation
    def revoke_token(self, jti: str, expires_at: datetime) -> None:
        with self._mgr.lock:
            self._mgr.conn.execute(
                """
                INSERT INTO revoked_tokens (jti, expires_at, revoked_at)
                VALUES (?, ?, ?)
                ON CONFLICT(jti) DO UPDATE SET
                    expires_at = excluded.expires_at,
                    revoked_at = excluded.revoked_at
                """,
                (jti, expires_at.isoformat(), utc_now().isoformat()),
            )
            self._mgr.conn.commit()

    def is_token_revoked(self, jti: str) -> bool:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT 1 FROM revoked_tokens WHERE jti = ?", (jti,)
            ).fetchone()
        return row is not None

    # ---------------------------------------------------------- Notifications
    def create_notification(self, notification: Notification) -> Notification:
        with self._mgr.lock:
            self._mgr.conn.execute(
                """
                INSERT INTO notifications (id, user_id, is_read, created_at, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    notification.id,
                    notification.user_id,
                    int(notification.read),
                    notification.created_at.isoformat(),
                    notification.model_dump_json(),
                ),
            )
            self._mgr.conn.commit()
        return notification

    def get_notification(self, notification_id: str) -> Notification | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT payload FROM notifications WHERE id = ?", (notification_id,)
            ).fetchone()
        return Notification.model_validate_json(row["payload"]) if row else None

    def list_notifications(
        self,
        *,
        user_id: str,
        unread_only: bool = False,
        limit: int = 50,
    ) -> list[Notification]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if unread_only:
            clauses.append("is_read = 0")
        params.append(limit)
        sql = (
            f"SELECT payload FROM notifications WHERE {' AND '.join(clauses)} "
            f"ORDER BY created_at DESC LIMIT ?"
        )
        with self._mgr.lock:
            rows = self._mgr.conn.execute(sql, params).fetchall()
        return [Notification.model_validate_json(r["payload"]) for r in rows]

    def mark_notification_read(self, notification_id: str) -> Notification:
        existing = self.get_notification(notification_id)
        if existing is None:
            raise EntityNotFoundError("Notification", notification_id)
        existing.read = True
        with self._mgr.lock:
            self._mgr.conn.execute(
                "UPDATE notifications SET is_read = 1, payload = ? WHERE id = ?",
                (existing.model_dump_json(), existing.id),
            )
            self._mgr.conn.commit()
        return existing

    # -------------------------------------------------------- Cost Assumptions
    def get_cost_assumptions(self, distributor_id: str) -> CostAssumptions | None:
        with self._mgr.lock:
            row = self._mgr.conn.execute(
                "SELECT payload FROM cost_assumptions WHERE distributor_id = ?",
                (distributor_id,),
            ).fetchone()
        return CostAssumptions.model_validate_json(row["payload"]) if row else None

    def upsert_cost_assumptions(self, assumptions: CostAssumptions) -> CostAssumptions:
        assumptions.updated_at = utc_now()
        with self._mgr.lock:
            self._mgr.conn.execute(
                """
                INSERT INTO cost_assumptions (distributor_id, updated_at, payload)
                VALUES (?, ?, ?)
                ON CONFLICT(distributor_id) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    payload = excluded.payload
                """,
                (
                    assumptions.distributor_id,
                    assumptions.updated_at.isoformat(),
                    assumptions.model_dump_json(),
                ),
            )
            self._mgr.conn.commit()
        return assumptions


class SQLiteAnalyticsRepository(AnalyticsRepository):
    """Offline test SQLite implementation of AnalyticsRepository."""

    def __init__(self, manager: SQLiteConnectionManager) -> None:
        self._mgr = manager

    def initialize(self) -> None:
        self._mgr.initialize()

    def health_check(self) -> dict[str, Any]:
        try:
            with self._mgr.lock:
                self._mgr.conn.execute("SELECT 1").fetchone()
            return {
                "status": "healthy",
                "engine": "sqlite-offline-test",
                "db_path": self._mgr.db_path,
            }
        except Exception as exc:
            return {"status": "degraded", "engine": "sqlite-offline-test", "error": str(exc)}

    def close(self) -> None:
        # Shared connection closed by SQLiteOperationalRepository
        pass

    def append_audit_event(self, event: AuditEvent) -> AuditEvent:
        redacted = event.model_copy(
            update={
                "request_metadata": redact_payload(event.request_metadata),
                "response_metadata": redact_payload(event.response_metadata),
            }
        )
        with self._mgr.lock:
            self._mgr.conn.execute(
                """
                INSERT INTO audit_events
                    (id, actor_id, retailer_id, transaction_id, event_type, timestamp, payload)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    redacted.id,
                    redacted.actor_id,
                    redacted.retailer_id,
                    redacted.transaction_id,
                    redacted.event_type,
                    redacted.timestamp.isoformat(),
                    redacted.model_dump_json(),
                ),
            )
            self._mgr.conn.commit()
        return redacted

    def query_audit_events(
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
        clauses = ["1 = 1"]
        params: list[Any] = []
        if actor_id:
            clauses.append("actor_id = ?")
            params.append(actor_id)
        if retailer_id:
            clauses.append("retailer_id = ?")
            params.append(retailer_id)
        if transaction_id:
            clauses.append("transaction_id = ?")
            params.append(transaction_id)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        if start_time:
            clauses.append("timestamp >= ?")
            params.append(start_time.isoformat())
        if end_time:
            clauses.append("timestamp <= ?")
            params.append(end_time.isoformat())
        params.append(limit)
        sql = (
            f"SELECT payload FROM audit_events WHERE {' AND '.join(clauses)} "
            f"ORDER BY timestamp DESC LIMIT ?"
        )
        with self._mgr.lock:
            rows = self._mgr.conn.execute(sql, params).fetchall()
        return [AuditEvent.model_validate_json(r["payload"]) for r in rows]

    def append_usage_cost(self, record: TransactionUsageCost) -> TransactionUsageCost:
        with self._mgr.lock:
            self._mgr.conn.execute(
                """
                INSERT INTO transaction_usage_costs
                    (id, transaction_id, session_id, created_at, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.transaction_id,
                    record.session_id,
                    record.created_at.isoformat(),
                    record.model_dump_json(),
                ),
            )
            self._mgr.conn.commit()
        return record

    def query_usage_costs(
        self,
        *,
        transaction_id: str | None = None,
        session_id: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 200,
    ) -> list[TransactionUsageCost]:
        clauses = ["1 = 1"]
        params: list[Any] = []
        if transaction_id:
            clauses.append("transaction_id = ?")
            params.append(transaction_id)
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if start_time:
            clauses.append("created_at >= ?")
            params.append(start_time.isoformat())
        if end_time:
            clauses.append("created_at <= ?")
            params.append(end_time.isoformat())
        params.append(limit)
        sql = (
            f"SELECT payload FROM transaction_usage_costs WHERE {' AND '.join(clauses)} "
            f"ORDER BY created_at DESC LIMIT ?"
        )
        with self._mgr.lock:
            rows = self._mgr.conn.execute(sql, params).fetchall()
        return [TransactionUsageCost.model_validate_json(r["payload"]) for r in rows]

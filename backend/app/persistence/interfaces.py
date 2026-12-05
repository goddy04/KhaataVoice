"""Abstract repository contracts for operational storage and compliance analytics."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any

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
)
from app.models.enums import ApprovalStatus, TransactionStatus


class OperationalRepository(ABC):
    """Contract for operational entities (Cloud Firestore in GCP mode; SQLite in offline test mode)."""

    @abstractmethod
    def initialize(self) -> None:
        """Ensure underlying storage structures are ready."""

    @abstractmethod
    def health_check(self) -> dict[str, Any]:
        """Verify live operational storage connectivity without leaking credentials."""

    @abstractmethod
    def close(self) -> None:
        """Release underlying connections cleanly."""

    # --- Users ---
    @abstractmethod
    def create_user(self, user: User) -> User: ...

    @abstractmethod
    def get_user(self, user_id: str) -> User | None: ...

    @abstractmethod
    def get_user_by_email(self, email: str) -> User | None: ...

    @abstractmethod
    def list_users(self, distributor_id: str | None = None) -> list[User]: ...

    @abstractmethod
    def update_user(self, user: User) -> User: ...

    # --- Retailers (ERP reference metadata) ---
    @abstractmethod
    def upsert_retailer(self, retailer: Retailer) -> Retailer: ...

    @abstractmethod
    def get_retailer(self, retailer_id: str) -> Retailer | None: ...

    @abstractmethod
    def get_retailer_by_external_id(self, external_erp_id: str) -> Retailer | None: ...

    @abstractmethod
    def list_retailers(self, distributor_id: str | None = None) -> list[Retailer]: ...

    # --- Transactions ---
    @abstractmethod
    def create_transaction(self, txn: Transaction) -> Transaction: ...

    @abstractmethod
    def get_transaction(self, transaction_id: str) -> Transaction | None: ...

    @abstractmethod
    def get_transaction_by_idempotency_key(self, idempotency_key: str) -> Transaction | None: ...

    @abstractmethod
    def list_transactions(
        self,
        *,
        retailer_id: str | None = None,
        representative_id: str | None = None,
        status: TransactionStatus | None = None,
        limit: int = 100,
    ) -> list[Transaction]: ...

    @abstractmethod
    def update_transaction(self, txn: Transaction) -> Transaction: ...

    # --- Agent Sessions ---
    @abstractmethod
    def create_session(self, session: AgentSession) -> AgentSession: ...

    @abstractmethod
    def get_session(self, session_id: str) -> AgentSession | None: ...

    @abstractmethod
    def update_session(self, session: AgentSession) -> AgentSession: ...

    @abstractmethod
    def list_sessions(self, user_id: str | None = None, limit: int = 50) -> list[AgentSession]: ...

    # --- Transaction Confirmations ---
    @abstractmethod
    def create_confirmation(self, confirmation: TransactionConfirmation) -> TransactionConfirmation: ...

    @abstractmethod
    def get_confirmation(self, confirmation_id: str) -> TransactionConfirmation | None: ...

    @abstractmethod
    def list_confirmations_for_transaction(self, transaction_id: str) -> list[TransactionConfirmation]: ...

    @abstractmethod
    def update_confirmation(self, confirmation: TransactionConfirmation) -> TransactionConfirmation: ...

    # --- Policy Rules ---
    @abstractmethod
    def create_policy_rule(self, rule: PolicyRule) -> PolicyRule: ...

    @abstractmethod
    def get_policy_rule(self, policy_id: str) -> PolicyRule | None: ...

    @abstractmethod
    def list_policy_rules(self, active_only: bool = False) -> list[PolicyRule]: ...

    @abstractmethod
    def update_policy_rule(self, rule: PolicyRule) -> PolicyRule: ...

    # --- HITL Exceptions ---
    @abstractmethod
    def create_hitl_exception(self, exc: HITLException) -> HITLException: ...

    @abstractmethod
    def get_hitl_exception(self, exception_id: str) -> HITLException | None: ...

    @abstractmethod
    def list_hitl_exceptions(
        self,
        *,
        assigned_manager_id: str | None = None,
        representative_id: str | None = None,
        approval_status: ApprovalStatus | None = None,
        limit: int = 100,
    ) -> list[HITLException]: ...

    @abstractmethod
    def update_hitl_exception(self, exc: HITLException) -> HITLException: ...

    # --- Token Revocation (Persistent Logout / Session Invalidation) ---
    @abstractmethod
    def revoke_token(self, jti: str, expires_at: datetime) -> None: ...

    @abstractmethod
    def is_token_revoked(self, jti: str) -> bool: ...

    # --- In-App Notifications (F06 HITL Updates) ---
    @abstractmethod
    def create_notification(self, notification: Notification) -> Notification: ...

    @abstractmethod
    def get_notification(self, notification_id: str) -> Notification | None: ...

    @abstractmethod
    def list_notifications(
        self,
        *,
        user_id: str,
        unread_only: bool = False,
        limit: int = 50,
    ) -> list[Notification]: ...

    @abstractmethod
    def mark_notification_read(self, notification_id: str) -> Notification: ...

    # --- Unit Economics Cost Assumptions (F10) ---
    @abstractmethod
    def get_cost_assumptions(self, distributor_id: str) -> CostAssumptions | None: ...

    @abstractmethod
    def upsert_cost_assumptions(self, assumptions: CostAssumptions) -> CostAssumptions: ...


class AnalyticsRepository(ABC):
    """Contract for compliance audit logs & unit economics (BigQuery in GCP mode; SQLite in offline test mode)."""

    @abstractmethod
    def initialize(self) -> None:
        """Ensure analytics dataset/tables exist."""

    @abstractmethod
    def health_check(self) -> dict[str, Any]:
        """Verify live analytics storage connectivity."""

    @abstractmethod
    def close(self) -> None:
        """Release underlying connections cleanly."""

    @abstractmethod
    def append_audit_event(self, event: AuditEvent) -> AuditEvent: ...

    @abstractmethod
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
    ) -> list[AuditEvent]: ...

    @abstractmethod
    def append_usage_cost(self, record: TransactionUsageCost) -> TransactionUsageCost: ...

    @abstractmethod
    def query_usage_costs(
        self,
        *,
        transaction_id: str | None = None,
        session_id: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 200,
    ) -> list[TransactionUsageCost]: ...


@dataclass
class PersistenceBundle:
    """Bundled operational + analytics repositories with explicit mode label."""

    mode: str  # "GCP_LIVE" | "SQLITE_TEST"
    operational: OperationalRepository
    analytics: AnalyticsRepository

    def initialize(self) -> None:
        self.operational.initialize()
        self.analytics.initialize()

    def health_check(self) -> dict[str, Any]:
        return {
            "persistence_mode": self.mode,
            "operational": self.operational.health_check(),
            "analytics": self.analytics.health_check(),
        }

    def close(self) -> None:
        self.operational.close()
        self.analytics.close()

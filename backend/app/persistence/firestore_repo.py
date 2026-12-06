"""Cloud Firestore operational repository (Keyless ADC, Native-mode asia-south1).

Connects using `firestore.Client(project=..., database=...)` with zero hardcoded
JSON key paths — relying on Application Default Credentials (ADC) locally and
the attached `khaatavoice-backend` Service Account on Cloud Run.
"""

from __future__ import annotations

from datetime import datetime
import logging
from typing import Any

from google.cloud import firestore

from app.core.exceptions import (
    DuplicateEntityError,
    DuplicateIdempotencyKeyError,
    EntityNotFoundError,
    PersistenceError,
)
from app.models.entities import (
    AgentSession,
    CostAssumptions,
    HITLException,
    Notification,
    PolicyRule,
    Retailer,
    Transaction,
    TransactionConfirmation,
    User,
    utc_now,
)
from app.models.enums import ApprovalStatus, TransactionStatus
from app.persistence.interfaces import OperationalRepository

logger = logging.getLogger(__name__)


class FirestoreOperationalRepository(OperationalRepository):
    """Production Cloud Firestore implementation for operational entities."""

    COLLECTIONS = {
        "users": "users",
        "retailers": "retailers",
        "transactions": "transactions",
        "idempotency_keys": "idempotency_keys",
        "agent_sessions": "agent_sessions",
        "transaction_confirmations": "transaction_confirmations",
        "policy_rules": "policy_rules",
        "hitl_exceptions": "hitl_exceptions",
        "revoked_tokens": "revoked_tokens",
        "notifications": "notifications",
        "cost_assumptions": "cost_assumptions",
    }

    def __init__(
        self,
        *,
        project: str,
        database: str = "(default)",
        client: Any | None = None,
    ) -> None:
        self._project = project
        self._database = database
        # Keyless ADC initialization — no JSON key file paths
        self._client = client if client is not None else firestore.Client(
            project=project,
            database=database,
        )

    def initialize(self) -> None:
        """Firestore creates collections lazily; verify client readiness."""
        logger.info(
            "Initialized Firestore operational repository",
            extra={
                "context": {
                    "project": self._project,
                    "database": self._database,
                    "auth_mode": "ADC_KEYLESS",
                }
            },
        )

    def health_check(self) -> dict[str, Any]:
        try:
            # Lightweight read check against Firestore database
            list(self._client.collection(self.COLLECTIONS["policy_rules"]).limit(1).stream())
            return {
                "status": "healthy",
                "engine": "google-cloud-firestore",
                "project": self._project,
                "database": self._database,
                "auth_mode": "ADC_KEYLESS",
            }
        except Exception as exc:
            logger.warning("Firestore health check failed: %s", exc)
            return {
                "status": "degraded",
                "engine": "google-cloud-firestore",
                "project": self._project,
                "database": self._database,
                "auth_mode": "ADC_KEYLESS",
                "error": str(exc),
            }

    def close(self) -> None:
        close_fn = getattr(self._client, "close", None)
        if callable(close_fn):
            close_fn()

    @staticmethod
    def _serialize(model: Any) -> dict[str, Any]:
        return model.model_dump(mode="json")

    @staticmethod
    def _safe_validate(
        model_cls: type[Any],
        data: dict[str, Any] | None,
        *,
        doc_id: str = "",
    ) -> Any | None:
        if not data:
            return None
        try:
            return model_cls.model_validate(data)
        except Exception as exc:
            logger.warning(
                "Skipping unreadable %s document '%s' (schema mismatch): %s",
                model_cls.__name__,
                doc_id or data.get("id", "?"),
                exc,
            )
            return None

    @classmethod
    def _safe_validate_stream(cls, model_cls: type[Any], docs: Any) -> list[Any]:
        items: list[Any] = []
        for doc in docs:
            parsed = cls._safe_validate(model_cls, doc.to_dict(), doc_id=getattr(doc, "id", ""))
            if parsed is not None:
                items.append(parsed)
        return items

    # ------------------------------------------------------------------ Users
    def create_user(self, user: User) -> User:
        existing = self.get_user_by_email(user.email)
        if existing is not None:
            raise DuplicateEntityError("User", "email", user.email)
        try:
            self._client.collection(self.COLLECTIONS["users"]).document(user.id).set(
                self._serialize(user)
            )
            return user
        except Exception as exc:
            raise PersistenceError(f"Failed to create user: {exc}") from exc

    def get_user(self, user_id: str) -> User | None:
        doc = self._client.collection(self.COLLECTIONS["users"]).document(user_id).get()
        return self._safe_validate(User, doc.to_dict(), doc_id=doc.id) if doc.exists else None

    def get_user_by_email(self, email: str) -> User | None:
        query = (
            self._client.collection(self.COLLECTIONS["users"])
            .where("email", "==", email.lower())
            .limit(1)
        )
        for doc in query.stream():
            return self._safe_validate(User, doc.to_dict(), doc_id=doc.id)
        return None

    def list_users(self, distributor_id: str | None = None) -> list[User]:
        ref = self._client.collection(self.COLLECTIONS["users"])
        if distributor_id:
            ref = ref.where("assigned_distributor", "==", distributor_id)
        return self._safe_validate_stream(User, ref.stream())

    def update_user(self, user: User) -> User:
        ref = self._client.collection(self.COLLECTIONS["users"]).document(user.id)
        if not ref.get().exists:
            raise EntityNotFoundError("User", user.id)
        user.updated_at = utc_now()
        ref.set(self._serialize(user))
        return user

    # -------------------------------------------------------------- Retailers
    def upsert_retailer(self, retailer: Retailer) -> Retailer:
        retailer.updated_at = utc_now()
        self._client.collection(self.COLLECTIONS["retailers"]).document(retailer.id).set(
            self._serialize(retailer)
        )
        return retailer

    def get_retailer(self, retailer_id: str) -> Retailer | None:
        doc = self._client.collection(self.COLLECTIONS["retailers"]).document(retailer_id).get()
        return self._safe_validate(Retailer, doc.to_dict(), doc_id=doc.id) if doc.exists else None

    def get_retailer_by_external_id(self, external_erp_id: str) -> Retailer | None:
        query = (
            self._client.collection(self.COLLECTIONS["retailers"])
            .where("external_erp_id", "==", external_erp_id)
            .limit(1)
        )
        for doc in query.stream():
            return self._safe_validate(Retailer, doc.to_dict(), doc_id=doc.id)
        return None

    def list_retailers(self, distributor_id: str | None = None) -> list[Retailer]:
        ref = self._client.collection(self.COLLECTIONS["retailers"])
        if distributor_id:
            ref = ref.where("distributor_id", "==", distributor_id)
        return self._safe_validate_stream(Retailer, ref.stream())

    # ----------------------------------------------------------- Transactions
    def create_transaction(self, txn: Transaction) -> Transaction:
        """Atomically enforce idempotency_key uniqueness via a Firestore transaction."""
        idem_ref = self._client.collection(self.COLLECTIONS["idempotency_keys"]).document(
            txn.idempotency_key
        )
        txn_ref = self._client.collection(self.COLLECTIONS["transactions"]).document(txn.id)
        payload = self._serialize(txn)

        @firestore.transactional
        def _create_atomic(fs_txn: firestore.Transaction) -> None:
            snapshot = idem_ref.get(transaction=fs_txn)
            if snapshot.exists:
                raise DuplicateIdempotencyKeyError(txn.idempotency_key)
            fs_txn.set(
                idem_ref,
                {
                    "idempotency_key": txn.idempotency_key,
                    "transaction_id": txn.id,
                    "created_at": payload["created_at"],
                },
            )
            fs_txn.set(txn_ref, payload)

        try:
            _create_atomic(self._client.transaction())
            return txn
        except DuplicateIdempotencyKeyError:
            raise
        except Exception as exc:
            raise PersistenceError(f"Failed to create transaction: {exc}") from exc

    def get_transaction(self, transaction_id: str) -> Transaction | None:
        doc = self._client.collection(self.COLLECTIONS["transactions"]).document(transaction_id).get()
        return self._safe_validate(Transaction, doc.to_dict(), doc_id=doc.id) if doc.exists else None

    def get_transaction_by_idempotency_key(self, idempotency_key: str) -> Transaction | None:
        lock_doc = (
            self._client.collection(self.COLLECTIONS["idempotency_keys"])
            .document(idempotency_key)
            .get()
        )
        if lock_doc.exists:
            data = lock_doc.to_dict() or {}
            txn_id = data.get("transaction_id")
            if txn_id:
                return self.get_transaction(txn_id)
        query = (
            self._client.collection(self.COLLECTIONS["transactions"])
            .where("idempotency_key", "==", idempotency_key)
            .limit(1)
        )
        for doc in query.stream():
            return self._safe_validate(Transaction, doc.to_dict(), doc_id=doc.id)
        return None

    def list_transactions(
        self,
        *,
        retailer_id: str | None = None,
        representative_id: str | None = None,
        status: TransactionStatus | None = None,
        limit: int = 100,
    ) -> list[Transaction]:
        ref = self._client.collection(self.COLLECTIONS["transactions"])
        if retailer_id:
            ref = ref.where("retailer_id", "==", retailer_id)
        if representative_id:
            ref = ref.where("representative_id", "==", representative_id)
        if status:
            ref = ref.where("transaction_status", "==", status.value)
        ref = ref.limit(limit)
        items = self._safe_validate_stream(Transaction, ref.stream())
        items.sort(key=lambda item: item.created_at, reverse=True)
        return items

    def update_transaction(self, txn: Transaction) -> Transaction:
        ref = self._client.collection(self.COLLECTIONS["transactions"]).document(txn.id)
        if not ref.get().exists:
            raise EntityNotFoundError("Transaction", txn.id)
        txn.updated_at = utc_now()
        ref.set(self._serialize(txn))
        return txn

    # --------------------------------------------------------- Agent Sessions
    def create_session(self, session: AgentSession) -> AgentSession:
        self._client.collection(self.COLLECTIONS["agent_sessions"]).document(session.id).set(
            self._serialize(session)
        )
        return session

    def get_session(self, session_id: str) -> AgentSession | None:
        doc = self._client.collection(self.COLLECTIONS["agent_sessions"]).document(session_id).get()
        return self._safe_validate(AgentSession, doc.to_dict(), doc_id=doc.id) if doc.exists else None

    def update_session(self, session: AgentSession) -> AgentSession:
        ref = self._client.collection(self.COLLECTIONS["agent_sessions"]).document(session.id)
        if not ref.get().exists:
            raise EntityNotFoundError("AgentSession", session.id)
        ref.set(self._serialize(session))
        return session

    def list_sessions(self, user_id: str | None = None, limit: int = 50) -> list[AgentSession]:
        ref = self._client.collection(self.COLLECTIONS["agent_sessions"])
        if user_id:
            ref = ref.where("user_id", "==", user_id)
        items = self._safe_validate_stream(AgentSession, ref.limit(limit).stream())
        items.sort(key=lambda item: item.started_at, reverse=True)
        return items

    # ---------------------------------------------- Transaction Confirmations
    def create_confirmation(self, confirmation: TransactionConfirmation) -> TransactionConfirmation:
        self._client.collection(self.COLLECTIONS["transaction_confirmations"]).document(
            confirmation.id
        ).set(self._serialize(confirmation))
        return confirmation

    def get_confirmation(self, confirmation_id: str) -> TransactionConfirmation | None:
        doc = (
            self._client.collection(self.COLLECTIONS["transaction_confirmations"])
            .document(confirmation_id)
            .get()
        )
        return (
            self._safe_validate(TransactionConfirmation, doc.to_dict(), doc_id=doc.id)
            if doc.exists
            else None
        )

    def list_confirmations_for_transaction(self, transaction_id: str) -> list[TransactionConfirmation]:
        query = self._client.collection(self.COLLECTIONS["transaction_confirmations"]).where(
            "transaction_id", "==", transaction_id
        )
        items = self._safe_validate_stream(TransactionConfirmation, query.stream())
        items.sort(key=lambda item: item.created_at, reverse=True)
        return items

    def update_confirmation(self, confirmation: TransactionConfirmation) -> TransactionConfirmation:
        ref = self._client.collection(self.COLLECTIONS["transaction_confirmations"]).document(
            confirmation.id
        )
        if not ref.get().exists:
            raise EntityNotFoundError("TransactionConfirmation", confirmation.id)
        ref.set(self._serialize(confirmation))
        return confirmation

    # ----------------------------------------------------------- Policy Rules
    def create_policy_rule(self, rule: PolicyRule) -> PolicyRule:
        self._client.collection(self.COLLECTIONS["policy_rules"]).document(rule.id).set(
            self._serialize(rule)
        )
        return rule

    def get_policy_rule(self, policy_id: str) -> PolicyRule | None:
        doc = self._client.collection(self.COLLECTIONS["policy_rules"]).document(policy_id).get()
        return self._safe_validate(PolicyRule, doc.to_dict(), doc_id=doc.id) if doc.exists else None

    def list_policy_rules(self, active_only: bool = False) -> list[PolicyRule]:
        ref = self._client.collection(self.COLLECTIONS["policy_rules"])
        if active_only:
            ref = ref.where("active_status", "==", True)
        return self._safe_validate_stream(PolicyRule, ref.stream())

    def update_policy_rule(self, rule: PolicyRule) -> PolicyRule:
        ref = self._client.collection(self.COLLECTIONS["policy_rules"]).document(rule.id)
        if not ref.get().exists:
            raise EntityNotFoundError("PolicyRule", rule.id)
        rule.updated_at = utc_now()
        ref.set(self._serialize(rule))
        return rule

    # -------------------------------------------------------- HITL Exceptions
    def create_hitl_exception(self, exc: HITLException) -> HITLException:
        self._client.collection(self.COLLECTIONS["hitl_exceptions"]).document(exc.id).set(
            self._serialize(exc)
        )
        return exc

    def get_hitl_exception(self, exception_id: str) -> HITLException | None:
        doc = (
            self._client.collection(self.COLLECTIONS["hitl_exceptions"])
            .document(exception_id)
            .get()
        )
        return self._safe_validate(HITLException, doc.to_dict(), doc_id=doc.id) if doc.exists else None

    def list_hitl_exceptions(
        self,
        *,
        assigned_manager_id: str | None = None,
        representative_id: str | None = None,
        approval_status: ApprovalStatus | None = None,
        limit: int = 100,
    ) -> list[HITLException]:
        ref = self._client.collection(self.COLLECTIONS["hitl_exceptions"])
        if assigned_manager_id:
            ref = ref.where("assigned_manager_id", "==", assigned_manager_id)
        if representative_id:
            ref = ref.where("representative_id", "==", representative_id)
        if approval_status:
            ref = ref.where("approval_status", "==", approval_status.value)
        items = self._safe_validate_stream(HITLException, ref.limit(limit).stream())
        items.sort(key=lambda item: item.created_at, reverse=True)
        return items

    def update_hitl_exception(self, exc: HITLException) -> HITLException:
        ref = self._client.collection(self.COLLECTIONS["hitl_exceptions"]).document(exc.id)
        if not ref.get().exists:
            raise EntityNotFoundError("HITLException", exc.id)
        ref.set(self._serialize(exc))
        return exc

    # ------------------------------------------------------- Token Revocation
    def revoke_token(self, jti: str, expires_at: datetime) -> None:
        self._client.collection(self.COLLECTIONS["revoked_tokens"]).document(jti).set(
            {
                "jti": jti,
                "expires_at": expires_at.isoformat(),
                "revoked_at": utc_now().isoformat(),
            }
        )

    def is_token_revoked(self, jti: str) -> bool:
        doc = self._client.collection(self.COLLECTIONS["revoked_tokens"]).document(jti).get()
        return bool(doc.exists)

    # ---------------------------------------------------------- Notifications
    def create_notification(self, notification: Notification) -> Notification:
        self._client.collection(self.COLLECTIONS["notifications"]).document(notification.id).set(
            self._serialize(notification)
        )
        return notification

    def get_notification(self, notification_id: str) -> Notification | None:
        doc = self._client.collection(self.COLLECTIONS["notifications"]).document(notification_id).get()
        return self._safe_validate(Notification, doc.to_dict(), doc_id=doc.id) if doc.exists else None

    def list_notifications(
        self,
        *,
        user_id: str,
        unread_only: bool = False,
        limit: int = 50,
    ) -> list[Notification]:
        ref = self._client.collection(self.COLLECTIONS["notifications"]).where("user_id", "==", user_id)
        if unread_only:
            ref = ref.where("read", "==", False)
        items = self._safe_validate_stream(Notification, ref.limit(limit).stream())
        items.sort(key=lambda n: n.created_at, reverse=True)
        return items

    def mark_notification_read(self, notification_id: str) -> Notification:
        ref = self._client.collection(self.COLLECTIONS["notifications"]).document(notification_id)
        doc = ref.get()
        if not doc.exists:
            raise EntityNotFoundError("Notification", notification_id)
        notification = self._safe_validate(Notification, doc.to_dict(), doc_id=doc.id)
        if notification is None:
            raise EntityNotFoundError("Notification", notification_id)
        notification.read = True
        ref.set(self._serialize(notification))
        return notification

    # -------------------------------------------------------- Cost Assumptions
    def get_cost_assumptions(self, distributor_id: str) -> CostAssumptions | None:
        doc = (
            self._client.collection(self.COLLECTIONS["cost_assumptions"])
            .document(distributor_id)
            .get()
        )
        return self._safe_validate(CostAssumptions, doc.to_dict(), doc_id=doc.id) if doc.exists else None

    def upsert_cost_assumptions(self, assumptions: CostAssumptions) -> CostAssumptions:
        assumptions.updated_at = utc_now()
        self._client.collection(self.COLLECTIONS["cost_assumptions"]).document(
            assumptions.distributor_id
        ).set(self._serialize(assumptions))
        return assumptions

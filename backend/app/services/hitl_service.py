"""Human-in-the-Loop (HITL) Exception Routing & Manager Approval Service (Section B.9).

Enforces:
- Exception creation linked to violated policy, retailer, rep, and authorized SALES_MANAGER
- Strict manager authorization scoping (role, assignment, distributor)
- Mandatory decision comment on approvals and rejections
- Controlled post-approval execution: approval defaults to `auto_commit=False` (never silently
  commits without explicit authorization); when `auto_commit=True` is explicitly requested,
  verifies representative confirmation and revalidates live Odoo policy before posting
- Hash-chained audit logging and persistent in-app notifications
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.config import Settings
from app.core.exceptions import (
    AuthorizationError,
    ConfirmationRequiredError,
    EntityNotFoundError,
    InvalidStateTransitionError,
    PolicyViolationError,
)
from app.erp.interfaces import ERPIntegrationAdapter
from app.erp.schemas import ERPLedgerSnapshot, ERPPostingResult
from app.models.entities import (
    HITLException,
    Notification,
    Transaction,
    User,
    utc_now,
)
from app.models.enums import (
    ActorType,
    ApprovalStatus,
    TransactionStatus,
    UserRole,
    UserStatus,
)
from app.persistence.interfaces import PersistenceBundle
from app.security.rbac import Permission, assert_distributor_scope, has_permission
from app.services.audit_service import AuditService
from app.services.policy_engine import PolicyEngine
from app.services.transaction_service import TERMINAL_OR_LOCKED_STATUSES, TransactionService
from app.services.unit_economics_service import UnitEconomicsService

logger = logging.getLogger(__name__)


class HITLService:
    """Orchestrates HITL escalation, manager decisioning, and notifications."""

    def __init__(
        self,
        *,
        persistence: PersistenceBundle,
        erp: ERPIntegrationAdapter,
        settings: Settings,
        audit_service: AuditService | None = None,
        policy_engine: PolicyEngine | None = None,
    ) -> None:
        self._persistence = persistence
        self._erp = erp
        self._settings = settings
        self._audit = audit_service or AuditService(persistence.analytics)
        self._policy_engine = policy_engine or PolicyEngine()
        self._unit_economics = UnitEconomicsService(
            persistence=persistence,
            settings=settings,
            audit_service=self._audit,
        )

    def _notify(
        self,
        *,
        user_id: str,
        notification_type: str,
        title: str,
        message: str,
        transaction_id: str | None = None,
        exception_id: str | None = None,
    ) -> Notification | None:
        try:
            return self._persistence.operational.create_notification(
                Notification(
                    user_id=user_id,
                    notification_type=notification_type,
                    title=title,
                    message=message,
                    transaction_id=transaction_id,
                    exception_id=exception_id,
                )
            )
        except Exception as exc:
            logger.warning("Failed to create notification for user %s: %s", user_id, exc)
            return None

    def _resolve_manager(
        self,
        *,
        distributor_id: str,
        requested_manager_id: str | None = None,
    ) -> User:
        if requested_manager_id:
            mgr = self._persistence.operational.get_user(requested_manager_id)
            if mgr is None:
                raise EntityNotFoundError("SalesManager", requested_manager_id)
            if mgr.role != UserRole.SALES_MANAGER or mgr.status != UserStatus.ACTIVE:
                raise AuthorizationError("Assigned approver must be an active SALES_MANAGER")
            if mgr.assigned_distributor != distributor_id:
                raise AuthorizationError("Assigned manager does not belong to representative's distributor")
            return mgr

        users = self._persistence.operational.list_users(distributor_id=distributor_id)
        managers = [
            u for u in users if u.role == UserRole.SALES_MANAGER and u.status == UserStatus.ACTIVE
        ]
        if not managers:
            raise EntityNotFoundError(
                "SalesManager",
                f"active SALES_MANAGER in distributor '{distributor_id}'",
            )
        managers.sort(key=lambda u: u.id)
        return managers[0]

    # --------------------------------------------------------- Escalate HITL
    def escalate_hitl(
        self,
        *,
        transaction_id: str,
        actor: User,
        confirmation_id: str | None = None,
        policy_violation: str | None = None,
        reason: str | None = None,
        assigned_manager_id: str | None = None,
        actor_type: ActorType = ActorType.USER,
    ) -> HITLException:
        txn = self._persistence.operational.get_transaction(transaction_id)
        if txn is None:
            raise EntityNotFoundError("Transaction", transaction_id)

        if txn.representative_id != actor.id:
            raise AuthorizationError("Only the owning representative can escalate this transaction")

        if txn.transaction_status in TERMINAL_OR_LOCKED_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot escalate transaction in '{txn.transaction_status.value}' status"
            )

        # Require active version-matched representative confirmation prior to manager escalation
        resolved_conf_id = confirmation_id or txn.confirmation_id or ""
        txn_svc = TransactionService(
            persistence=self._persistence,
            erp=self._erp,
            settings=self._settings,
            audit_service=self._audit,
            policy_engine=self._policy_engine,
        )
        verified_conf = txn_svc.verify_active_confirmation(
            txn=txn,
            user=actor,
            confirmation_id=resolved_conf_id,
            action_label="escalate a transaction for manager approval",
        )

        # Idempotent guard: return existing PENDING exception for this transaction if already open
        existing_pending = [
            e
            for e in self._persistence.operational.list_hitl_exceptions(
                representative_id=actor.id,
                approval_status=ApprovalStatus.PENDING,
            )
            if e.transaction_id == txn.id
        ]
        if existing_pending:
            return existing_pending[0]

        # Authoritative live policy check to confirm an escalatable policy violation exists
        ledger = self._erp.get_retailer_ledger(txn.retailer_id)
        active_rules = self._persistence.operational.list_policy_rules(active_only=True)
        policy_res = self._policy_engine.check_policy(
            transaction=txn,
            ledger=ledger,
            actor=actor,
            active_rules=active_rules,
        )
        if policy_res.decision == "BLOCKED":
            raise PolicyViolationError(
                f"Hard-blocked transactions cannot be escalated for approval: {policy_res.explanation}"
            )
        if policy_res.decision == "ALLOWED":
            raise InvalidStateTransitionError(
                "Transaction passes all policies and does not require HITL escalation"
            )

        primary_violation = policy_res.violated_policies[0]
        resolved_policy_id = policy_violation or primary_violation.policy_id
        resolved_reason = (reason or "").strip() or policy_res.explanation

        manager = self._resolve_manager(
            distributor_id=actor.assigned_distributor,
            requested_manager_id=assigned_manager_id,
        )

        exc = HITLException(
            transaction_id=txn.id,
            policy_id=resolved_policy_id,
            retailer_id=txn.retailer_id,
            representative_id=actor.id,
            assigned_manager_id=manager.id,
            exception_reason=resolved_reason,
            approval_status=ApprovalStatus.PENDING,
        )
        saved_exc = self._persistence.operational.create_hitl_exception(exc)

        txn.transaction_status = TransactionStatus.AWAITING_MANAGER_APPROVAL
        txn.policy_validation_id = policy_res.validation_id
        self._persistence.operational.update_transaction(txn)

        self._audit.record(
            actor_type=actor_type,
            actor_id=actor.id,
            transaction_id=txn.id,
            retailer_id=txn.retailer_id,
            event_type="HITL_ESCALATED",
            tool_name="escalate_hitl",
            result_status="PENDING",
            request_metadata={
                "policy_id": resolved_policy_id,
                "assigned_manager_id": manager.id,
                "confirmation_id": verified_conf.id,
                "transaction_version": txn.transaction_version,
            },
            response_metadata={
                "exception_id": saved_exc.id,
                "reason": resolved_reason,
            },
        )

        self._notify(
            user_id=manager.id,
            notification_type="HITL_ESCALATED",
            title=f"Approval Needed: {ledger.retailer.name}",
            message=(
                f"{actor.name} escalated transaction {txn.id} "
                f"(Cash ₹{txn.cash_received}, Return ₹{txn.return_amount}): {resolved_reason}"
            ),
            transaction_id=txn.id,
            exception_id=saved_exc.id,
        )
        return saved_exc

    # ---------------------------------------------------- RBAC-Scoped Queries
    def list_exceptions(
        self,
        *,
        user: User,
        approval_status: ApprovalStatus | None = None,
        limit: int = 100,
    ) -> list[HITLException]:
        if user.role == UserRole.SALES_MANAGER:
            return self._persistence.operational.list_hitl_exceptions(
                assigned_manager_id=user.id,
                approval_status=approval_status,
                limit=limit,
            )
        if user.role in (UserRole.FIELD_REPRESENTATIVE, UserRole.DELIVERY_REPRESENTATIVE):
            return self._persistence.operational.list_hitl_exceptions(
                representative_id=user.id,
                approval_status=approval_status,
                limit=limit,
            )
        if has_permission(user, Permission.APPROVAL_READ_DISTRIBUTOR):
            all_items = self._persistence.operational.list_hitl_exceptions(
                approval_status=approval_status,
                limit=limit,
            )
            dist_user_ids = {
                u.id
                for u in self._persistence.operational.list_users(
                    distributor_id=user.assigned_distributor
                )
            }
            return [e for e in all_items if e.representative_id in dist_user_ids]
        raise AuthorizationError("Not authorized to view HITL approval exceptions")

    def _enforce_exception_read_access(self, user: User, exc: HITLException) -> None:
        if user.role == UserRole.SALES_MANAGER:
            if exc.assigned_manager_id != user.id:
                raise AuthorizationError("Manager is not assigned to this exception")
            return
        if user.role in (UserRole.FIELD_REPRESENTATIVE, UserRole.DELIVERY_REPRESENTATIVE):
            if exc.representative_id != user.id:
                raise AuthorizationError("Representative can only view their own exceptions")
            return
        if has_permission(user, Permission.APPROVAL_READ_DISTRIBUTOR):
            rep = self._persistence.operational.get_user(exc.representative_id)
            if rep is not None:
                assert_distributor_scope(user, rep.assigned_distributor)
            return
        raise AuthorizationError("Not authorized to access this exception")

    def get_exception_detail(
        self,
        *,
        exception_id: str,
        user: User,
    ) -> dict[str, Any]:
        exc = self._persistence.operational.get_hitl_exception(exception_id)
        if exc is None:
            raise EntityNotFoundError("HITLException", exception_id)
        self._enforce_exception_read_access(user, exc)

        txn = self._persistence.operational.get_transaction(exc.transaction_id)
        rep = self._persistence.operational.get_user(exc.representative_id)

        ledger: ERPLedgerSnapshot | None = None
        try:
            ledger = self._erp.get_retailer_ledger(exc.retailer_id)
        except Exception as exc_err:
            logger.warning("Could not enrich HITL detail with live ledger: %s", exc_err)

        return {
            "exception": exc,
            "transaction": txn,
            "representative": (
                {"id": rep.id, "name": rep.name, "email": rep.email, "role": rep.role.value}
                if rep
                else None
            ),
            "ledger": ledger,
        }

    # ---------------------------------------------- Manager Decision Scoping
    def _enforce_manager_decision_scope(self, manager: User, exc: HITLException) -> User:
        if not has_permission(manager, Permission.APPROVAL_DECIDE):
            raise AuthorizationError(
                f"Role '{manager.role.value}' is not authorized to approve or reject exceptions"
            )
        if exc.assigned_manager_id != manager.id:
            raise AuthorizationError(
                "Manager is outside authorization scope: exception is assigned to another manager"
            )
        rep = self._persistence.operational.get_user(exc.representative_id)
        if rep is None:
            raise EntityNotFoundError("User", exc.representative_id)
        assert_distributor_scope(manager, rep.assigned_distributor)
        if exc.approval_status != ApprovalStatus.PENDING:
            raise InvalidStateTransitionError(
                f"Exception is already '{exc.approval_status.value}' and cannot be decided again"
            )
        return rep

    # -------------------------------------------------------- Approve HITL
    def approve_exception(
        self,
        *,
        exception_id: str,
        manager: User,
        comment: str,
        auto_commit: bool = False,
    ) -> tuple[HITLException, Transaction, ERPPostingResult | None]:
        exc = self._persistence.operational.get_hitl_exception(exception_id)
        if exc is None:
            raise EntityNotFoundError("HITLException", exception_id)

        rep = self._enforce_manager_decision_scope(manager, exc)

        txn = self._persistence.operational.get_transaction(exc.transaction_id)
        if txn is None:
            raise EntityNotFoundError("Transaction", exc.transaction_id)
        if txn.transaction_status in TERMINAL_OR_LOCKED_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot approve exception for transaction in '{txn.transaction_status.value}' status"
            )

        # If manager explicitly requests auto_commit=True, verify confirmation exists BEFORE approving
        if auto_commit and not txn.confirmation_id:
            raise ConfirmationRequiredError(
                "Cannot auto-commit without an active representative confirmation on the transaction"
            )

        exc.approval_status = ApprovalStatus.APPROVED
        exc.manager_comment = comment.strip()
        exc.approved_at = utc_now()
        updated_exc = self._persistence.operational.update_hitl_exception(exc)

        txn.transaction_status = TransactionStatus.APPROVED
        updated_txn = self._persistence.operational.update_transaction(txn)

        self._audit.record(
            actor_type=ActorType.MANAGER,
            actor_id=manager.id,
            transaction_id=updated_txn.id,
            retailer_id=updated_txn.retailer_id,
            event_type="HITL_APPROVED",
            result_status="APPROVED",
            request_metadata={
                "exception_id": updated_exc.id,
                "auto_commit": auto_commit,
                "manager_comment": updated_exc.manager_comment,
            },
            response_metadata={"transaction_status": updated_txn.transaction_status.value},
        )
        self._unit_economics.record_hitl_decision_cost(
            exception=updated_exc,
            distributor_id=manager.assigned_distributor,
        )

        erp_result: ERPPostingResult | None = None
        if auto_commit:
            txn_service = TransactionService(
                persistence=self._persistence,
                erp=self._erp,
                settings=self._settings,
                policy_engine=self._policy_engine,
                audit_service=self._audit,
            )
            updated_txn, erp_result = txn_service.commit_transaction(
                transaction_id=updated_txn.id,
                user=rep,
                confirmation_id=updated_txn.confirmation_id or "",
                idempotency_key=updated_txn.idempotency_key,
            )

        self._notify(
            user_id=rep.id,
            notification_type="HITL_APPROVED",
            title=f"Exception Approved for {updated_txn.retailer_id}",
            message=(
                f"{manager.name} approved transaction {updated_txn.id} "
                f"({'committed to Odoo: ' + erp_result.erp_document_number if erp_result else 'ready to commit'}). "
                f"Comment: {updated_exc.manager_comment}"
            ),
            transaction_id=updated_txn.id,
            exception_id=updated_exc.id,
        )

        return updated_exc, updated_txn, erp_result

    # --------------------------------------------------------- Reject HITL
    def reject_exception(
        self,
        *,
        exception_id: str,
        manager: User,
        comment: str,
    ) -> tuple[HITLException, Transaction]:
        exc = self._persistence.operational.get_hitl_exception(exception_id)
        if exc is None:
            raise EntityNotFoundError("HITLException", exception_id)

        rep = self._enforce_manager_decision_scope(manager, exc)

        txn = self._persistence.operational.get_transaction(exc.transaction_id)
        if txn is None:
            raise EntityNotFoundError("Transaction", exc.transaction_id)

        exc.approval_status = ApprovalStatus.REJECTED
        exc.manager_comment = comment.strip()
        exc.rejected_at = utc_now()
        updated_exc = self._persistence.operational.update_hitl_exception(exc)

        txn.transaction_status = TransactionStatus.REJECTED
        updated_txn = self._persistence.operational.update_transaction(txn)

        self._audit.record(
            actor_type=ActorType.MANAGER,
            actor_id=manager.id,
            transaction_id=updated_txn.id,
            retailer_id=updated_txn.retailer_id,
            event_type="HITL_REJECTED",
            result_status="REJECTED",
            request_metadata={
                "exception_id": updated_exc.id,
                "manager_comment": updated_exc.manager_comment,
            },
            response_metadata={"transaction_status": updated_txn.transaction_status.value},
        )
        self._unit_economics.record_hitl_decision_cost(
            exception=updated_exc,
            distributor_id=manager.assigned_distributor,
        )

        self._notify(
            user_id=rep.id,
            notification_type="HITL_REJECTED",
            title=f"Exception Rejected for {updated_txn.retailer_id}",
            message=(
                f"{manager.name} rejected transaction {updated_txn.id}. "
                f"Reason: {updated_exc.manager_comment}"
            ),
            transaction_id=updated_txn.id,
            exception_id=updated_exc.id,
        )

        return updated_exc, updated_txn

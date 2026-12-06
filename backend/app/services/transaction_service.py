"""Authoritative Transaction Lifecycle, Confirmation & ERP Commit Service (F04).

Enforces:
- Strict transaction schema validation & live retailer resolution
- Versioned pre-commit edits that automatically invalidate prior confirmations
- Dynamic policy validation against live Odoo ERP + DB PolicyRules
- Backend-enforced version-bound, unexpired confirmation before any financial write
- Idempotent, revalidated ERP commit execution via ERPIntegrationAdapter
- Redacted audit event emission on every state transition and failure
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.core.config import Settings
from app.core.exceptions import (
    AuthorizationError,
    ConfirmationRequiredError,
    EntityNotFoundError,
    ERPIntegrationError,
    InvalidStateTransitionError,
    PolicyViolationError,
)
from app.erp.interfaces import ERPIntegrationAdapter
from app.erp.schemas import ERPPostingResult
from app.models.entities import (
    AgentSession,
    AuditEvent,
    SalesOrderItem,
    Transaction,
    TransactionConfirmation,
    User,
    utc_now,
)
from app.models.enums import (
    ActorType,
    ConfirmationStatus,
    ReturnType,
    TransactionStatus,
    TransactionType,
    UserRole,
)
from app.persistence.interfaces import PersistenceBundle
from app.security.rbac import Permission, has_permission
from app.services.audit_service import AuditService
from app.services.policy_engine import PolicyEngine, PolicyValidationResult
from app.services.unit_economics_service import UnitEconomicsService

logger = logging.getLogger(__name__)

TERMINAL_OR_LOCKED_STATUSES = frozenset(
    {
        TransactionStatus.COMMITTING,
        TransactionStatus.COMPLETED,
        TransactionStatus.CANCELLED,
    }
)


def infer_transaction_type(
    cash_received: Decimal,
    return_amount: Decimal,
    return_type: ReturnType,
    explicit_type: TransactionType | None = None,
    order_items: list[SalesOrderItem] | None = None,
) -> TransactionType:
    """Infer or validate consistency of transaction_type against monetary/order fields."""
    if order_items:
        if cash_received > Decimal("0") or return_amount > Decimal("0"):
            raise ValueError(
                "Sales orders must be recorded separately from cash/return collections"
            )
        inferred = TransactionType.SALES_ORDER
    elif cash_received > Decimal("0") and return_amount > Decimal("0"):
        inferred = TransactionType.COMBINED_PAYMENT_AND_RETURN
    elif cash_received > Decimal("0"):
        inferred = TransactionType.CASH_PAYMENT
    elif return_type == ReturnType.DAMAGED_GOODS:
        inferred = TransactionType.DAMAGED_GOODS_RETURN
    else:
        inferred = TransactionType.PRODUCT_RETURN

    if explicit_type is not None and explicit_type != inferred:
        raise ValueError(
            f"transaction_type '{explicit_type.value}' does not match amounts/order_items "
            f"(expected '{inferred.value}')"
        )
    return inferred


class TransactionService:
    """Orchestrates the full backend transaction lifecycle."""

    def __init__(
        self,
        *,
        persistence: PersistenceBundle,
        erp: ERPIntegrationAdapter,
        settings: Settings,
        policy_engine: PolicyEngine | None = None,
        audit_service: AuditService | None = None,
    ) -> None:
        self._persistence = persistence
        self._erp = erp
        self._settings = settings
        self._policy_engine = policy_engine or PolicyEngine()
        self._audit = audit_service or AuditService(persistence.analytics)
        self._unit_economics = UnitEconomicsService(
            persistence=persistence,
            settings=settings,
            audit_service=self._audit,
        )

    def _emit_audit(
        self,
        *,
        actor_id: str,
        event_type: str,
        result_status: str,
        transaction_id: str | None = None,
        retailer_id: str | None = None,
        tool_name: str | None = None,
        request_metadata: dict[str, Any] | None = None,
        response_metadata: dict[str, Any] | None = None,
    ) -> None:
        self._audit.record(
            actor_type=ActorType.USER,
            actor_id=actor_id,
            transaction_id=transaction_id,
            retailer_id=retailer_id,
            event_type=event_type,
            tool_name=tool_name,
            request_metadata=request_metadata or {},
            response_metadata=response_metadata or {},
            result_status=result_status,
        )

    @staticmethod
    def _enforce_rep_retailer_scope(user: User, retailer_code: str, external_erp_id: str) -> None:
        if user.role in (UserRole.FIELD_REPRESENTATIVE, UserRole.DELIVERY_REPRESENTATIVE):
            assigned = set(user.assigned_retailer_ids)
            if retailer_code not in assigned and external_erp_id not in assigned:
                raise AuthorizationError(
                    f"Representative is not assigned to retailer '{retailer_code}'"
                )

    @staticmethod
    def _enforce_owner(user: User, txn: Transaction) -> None:
        if txn.representative_id != user.id:
            raise AuthorizationError("Representatives may only modify or commit their own transactions")

    def _invalidate_existing_confirmations(self, transaction_id: str) -> int:
        """Invalidate all prior active confirmations when a transaction is edited."""
        now = utc_now()
        invalidated = 0
        for conf in self._persistence.operational.list_confirmations_for_transaction(transaction_id):
            if conf.confirmation_status in (
                ConfirmationStatus.PENDING,
                ConfirmationStatus.CONFIRMED,
            ):
                conf.confirmation_status = ConfirmationStatus.INVALIDATED
                conf.invalidated_at = now
                self._persistence.operational.update_confirmation(conf)
                invalidated += 1
        return invalidated

    def _resolve_order_items(
        self, raw_items: list[dict[str, Any]] | None
    ) -> tuple[list[SalesOrderItem], Decimal]:
        """Resolve product IDs/SKUs/names against live Odoo catalog for authoritative prices & stock."""
        if not raw_items:
            return [], Decimal("0.00")
        resolved: list[SalesOrderItem] = []
        total = Decimal("0.00")
        for raw in raw_items:
            ident = raw.get("product") or raw.get("product_identifier") or raw.get("product_id")
            if ident is None or str(ident).strip() == "":
                raise ValueError("Each order item must specify a product identifier (ID, SKU, or name)")
            qty = Decimal(str(raw.get("quantity", 0)))
            if qty <= Decimal("0"):
                raise ValueError("Each order item quantity must be greater than zero")
            prod = self._erp.resolve_product(ident)
            subtotal = (qty * prod.unit_price).quantize(Decimal("0.01"))
            resolved.append(
                SalesOrderItem(
                    product_id=prod.id,
                    sku=prod.sku,
                    product_name=prod.name,
                    quantity=qty,
                    uom=prod.uom,
                    unit_price=prod.unit_price,
                    subtotal=subtotal,
                    available_qty=prod.qty_available,
                )
            )
            total += subtotal
        return resolved, total.quantize(Decimal("0.01"))

    # ------------------------------------------------------------ Create Draft
    def create_draft(
        self,
        *,
        user: User,
        retailer_identifier: str,
        cash_received: Decimal = Decimal("0.00"),
        return_amount: Decimal = Decimal("0.00"),
        return_type: ReturnType = ReturnType.NONE,
        order_items: list[dict[str, Any]] | None = None,
        transaction_type: TransactionType | None = None,
        currency: str = "INR",
        idempotency_key: str | None = None,
        notes: str | None = None,
    ) -> Transaction:
        if not has_permission(user, Permission.TRANSACTION_CREATE_DRAFT):
            raise AuthorizationError(f"Role '{user.role.value}' cannot create transaction drafts")

        retailer = self._erp.get_retailer(retailer_identifier)
        self._enforce_rep_retailer_scope(user, retailer.id, retailer.external_erp_id)

        resolved_items, order_total = self._resolve_order_items(order_items)
        resolved_type = infer_transaction_type(
            cash_received, return_amount, return_type, transaction_type, order_items=resolved_items
        )
        clean_notes = (notes or "").strip() or None
        kwargs: dict[str, Any] = {
            "retailer_id": retailer.id,
            "representative_id": user.id,
            "transaction_type": resolved_type,
            "cash_received": cash_received,
            "return_amount": return_amount,
            "return_type": return_type,
            "order_items": resolved_items,
            "order_total": order_total,
            "currency": currency,
            "transaction_status": TransactionStatus.DRAFT,
            "transaction_version": 1,
            "notes": clean_notes,
        }
        if idempotency_key:
            kwargs["idempotency_key"] = idempotency_key

        txn = Transaction(**kwargs)
        saved = self._persistence.operational.create_transaction(txn)
        self._emit_audit(
            actor_id=user.id,
            transaction_id=saved.id,
            retailer_id=saved.retailer_id,
            event_type="TRANSACTION_DRAFT_CREATED",
            result_status="SUCCESS",
            request_metadata={
                "transaction_type": saved.transaction_type.value,
                "cash_received": str(saved.cash_received),
                "return_amount": str(saved.return_amount),
                "order_total": str(saved.order_total),
                "order_item_count": len(saved.order_items),
                "version": saved.transaction_version,
            },
        )
        return saved

    # ---------------------------------------- Update Draft (Version Bump + Invalidation)
    def update_draft(
        self,
        *,
        transaction_id: str,
        user: User,
        cash_received: Decimal | None = None,
        return_amount: Decimal | None = None,
        return_type: ReturnType | None = None,
        order_items: list[dict[str, Any]] | None = None,
        notes: str | None = None,
    ) -> tuple[Transaction, int]:
        """Apply a pre-commit correction: bumps version and invalidates prior confirmations."""
        if not has_permission(user, Permission.TRANSACTION_UPDATE_OWN):
            raise AuthorizationError(f"Role '{user.role.value}' cannot update transactions")

        txn = self._persistence.operational.get_transaction(transaction_id)
        if txn is None:
            raise EntityNotFoundError("Transaction", transaction_id)
        self._enforce_owner(user, txn)

        if txn.transaction_status in TERMINAL_OR_LOCKED_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot modify transaction in '{txn.transaction_status.value}' status"
            )

        new_cash = cash_received if cash_received is not None else txn.cash_received
        new_ret = return_amount if return_amount is not None else txn.return_amount
        new_ret_type = return_type if return_type is not None else txn.return_type
        if new_ret == Decimal("0"):
            new_ret_type = ReturnType.NONE

        if order_items is not None:
            new_items, new_order_total = self._resolve_order_items(order_items)
        else:
            new_items, new_order_total = txn.order_items, txn.order_total

        new_type = infer_transaction_type(new_cash, new_ret, new_ret_type, order_items=new_items)

        clean_notes = (notes.strip() or None) if notes is not None else txn.notes
        # Validate full invariants via model construction before mutating persisted record
        validated_copy = txn.model_copy(
            update={
                "cash_received": new_cash,
                "return_amount": new_ret,
                "return_type": new_ret_type,
                "order_items": new_items,
                "order_total": new_order_total,
                "transaction_type": new_type,
                "notes": clean_notes,
                "transaction_version": txn.transaction_version + 1,
                "transaction_status": TransactionStatus.DRAFT,
                "confirmation_id": None,
                "policy_validation_id": None,
            }
        )
        # Re-run full Pydantic validators explicitly
        validated_copy = Transaction.model_validate(validated_copy.model_dump())

        invalidated_count = self._invalidate_existing_confirmations(txn.id)
        updated = self._persistence.operational.update_transaction(validated_copy)

        self._emit_audit(
            actor_id=user.id,
            transaction_id=updated.id,
            retailer_id=updated.retailer_id,
            event_type="TRANSACTION_CORRECTED",
            result_status="SUCCESS",
            request_metadata={
                "new_version": updated.transaction_version,
                "cash_received": str(updated.cash_received),
                "return_amount": str(updated.return_amount),
                "invalidated_confirmations": invalidated_count,
            },
        )
        return updated, invalidated_count

    # ------------------------------------------------------------ Validate Policy
    def validate_transaction(
        self,
        *,
        transaction_id: str,
        user: User,
    ) -> tuple[Transaction, PolicyValidationResult]:
        if not has_permission(user, Permission.TRANSACTION_VALIDATE_OWN):
            raise AuthorizationError(f"Role '{user.role.value}' cannot validate transactions")

        txn = self._persistence.operational.get_transaction(transaction_id)
        if txn is None:
            raise EntityNotFoundError("Transaction", transaction_id)
        self._enforce_owner(user, txn)

        if txn.transaction_status in TERMINAL_OR_LOCKED_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot validate transaction in '{txn.transaction_status.value}' status"
            )

        ledger = self._erp.get_retailer_ledger(txn.retailer_id)
        active_rules = self._persistence.operational.list_policy_rules(active_only=True)
        result = self._policy_engine.check_policy(
            transaction=txn,
            ledger=ledger,
            actor=user,
            active_rules=active_rules,
        )

        txn.policy_validation_id = result.validation_id
        if result.decision == "ALLOWED":
            txn.transaction_status = TransactionStatus.AWAITING_CONFIRMATION
        elif result.decision == "REQUIRES_APPROVAL":
            txn.transaction_status = TransactionStatus.AWAITING_MANAGER_APPROVAL
        else:
            txn.transaction_status = TransactionStatus.REJECTED

        updated = self._persistence.operational.update_transaction(txn)
        self._emit_audit(
            actor_id=user.id,
            transaction_id=updated.id,
            retailer_id=updated.retailer_id,
            event_type="POLICY_VALIDATION",
            tool_name="check_policy",
            result_status=result.decision,
            request_metadata={"transaction_version": updated.transaction_version},
            response_metadata={
                "validation_id": result.validation_id,
                "decision": result.decision,
                "violations": [v.policy_id for v in result.violated_policies],
            },
        )
        return updated, result

    # --------------------------------------------------------- Confirm Read-Back
    def confirm_transaction(
        self,
        *,
        transaction_id: str,
        user: User,
        confirmation_text: str,
        expected_version: int | None = None,
    ) -> tuple[Transaction, TransactionConfirmation]:
        if not has_permission(user, Permission.TRANSACTION_CONFIRM_OWN):
            raise AuthorizationError(f"Role '{user.role.value}' cannot confirm transactions")

        txn = self._persistence.operational.get_transaction(transaction_id)
        if txn is None:
            raise EntityNotFoundError("Transaction", transaction_id)
        self._enforce_owner(user, txn)

        if txn.transaction_status in TERMINAL_OR_LOCKED_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot confirm transaction in '{txn.transaction_status.value}' status"
            )
        if txn.transaction_status == TransactionStatus.REJECTED:
            raise PolicyViolationError("Cannot confirm a policy-blocked/rejected transaction")
        if not txn.policy_validation_id:
            raise InvalidStateTransitionError(
                "Transaction must pass policy validation before confirmation"
            )
        if expected_version is not None and expected_version != txn.transaction_version:
            raise InvalidStateTransitionError(
                f"Stale transaction version: expected v{expected_version}, current is v{txn.transaction_version}. "
                f"A fresh read-back confirmation is required."
            )

        # Invalidate any older pending/confirmed records for safety before recording new one
        self._invalidate_existing_confirmations(txn.id)

        conf = TransactionConfirmation(
            transaction_id=txn.id,
            transaction_version=txn.transaction_version,
            confirmation_text=confirmation_text,
            confirmation_status=ConfirmationStatus.CONFIRMED,
            confirmed_by=user.id,
            confirmed_at=utc_now(),
        )
        saved_conf = self._persistence.operational.create_confirmation(conf)

        txn.confirmation_id = saved_conf.id
        if txn.transaction_status == TransactionStatus.AWAITING_CONFIRMATION:
            txn.transaction_status = TransactionStatus.CONFIRMED
        updated = self._persistence.operational.update_transaction(txn)

        self._emit_audit(
            actor_id=user.id,
            transaction_id=updated.id,
            retailer_id=updated.retailer_id,
            event_type="TRANSACTION_CONFIRMED",
            result_status="SUCCESS",
            request_metadata={
                "confirmation_id": saved_conf.id,
                "transaction_version": saved_conf.transaction_version,
            },
        )
        return updated, saved_conf

    # ------------------------------------------ Commit to Live Odoo ERP (Guarded)
    def verify_active_confirmation(
        self,
        *,
        txn: Transaction,
        user: User,
        confirmation_id: str,
        action_label: str = "commit a transaction",
    ) -> TransactionConfirmation:
        if not confirmation_id:
            raise ConfirmationRequiredError(f"confirmation_id is required to {action_label}")

        conf = self._persistence.operational.get_confirmation(confirmation_id)
        if conf is None:
            raise ConfirmationRequiredError(f"Confirmation '{confirmation_id}' does not exist")
        if conf.transaction_id != txn.id:
            raise ConfirmationRequiredError(
                "Confirmation does not belong to this transaction"
            )
        if conf.confirmation_status != ConfirmationStatus.CONFIRMED:
            raise ConfirmationRequiredError(
                f"Confirmation '{confirmation_id}' is '{conf.confirmation_status.value}', not CONFIRMED"
            )
        if conf.transaction_version != txn.transaction_version:
            raise ConfirmationRequiredError(
                f"Confirmation '{confirmation_id}' is for v{conf.transaction_version}, "
                f"but transaction is now v{txn.transaction_version}. Re-confirmation is mandatory."
            )
        if conf.confirmed_by != user.id:
            raise ConfirmationRequiredError(
                "Confirmation was not issued by the acting representative"
            )
        if txn.confirmation_id != conf.id:
            raise ConfirmationRequiredError(
                "Confirmation is not the active confirmation bound to this transaction"
            )

        # Expiration check
        ttl = timedelta(minutes=self._settings.confirmation_ttl_minutes)
        confirmed_at = conf.confirmed_at or conf.created_at
        if confirmed_at.tzinfo is None:
            confirmed_at = confirmed_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - confirmed_at > ttl:
            conf.confirmation_status = ConfirmationStatus.EXPIRED
            conf.invalidated_at = utc_now()
            self._persistence.operational.update_confirmation(conf)
            raise ConfirmationRequiredError(
                "Confirmation has expired; please perform a fresh read-back confirmation"
            )

        return conf

    def _verify_confirmation_for_commit(
        self,
        *,
        txn: Transaction,
        user: User,
        confirmation_id: str,
    ) -> TransactionConfirmation:
        return self.verify_active_confirmation(
            txn=txn,
            user=user,
            confirmation_id=confirmation_id,
            action_label="commit a transaction",
        )

    def commit_transaction(
        self,
        *,
        transaction_id: str,
        user: User,
        confirmation_id: str,
        idempotency_key: str | None = None,
        session: AgentSession | None = None,
    ) -> tuple[Transaction, ERPPostingResult]:
        if not has_permission(user, Permission.TRANSACTION_COMMIT_OWN):
            raise AuthorizationError(f"Role '{user.role.value}' cannot commit transactions")

        txn = self._persistence.operational.get_transaction(transaction_id)
        if txn is None:
            raise EntityNotFoundError("Transaction", transaction_id)
        self._enforce_owner(user, txn)

        effective_key = idempotency_key or txn.idempotency_key
        if effective_key != txn.idempotency_key:
            raise InvalidStateTransitionError(
                "Provided idempotency_key does not match transaction's idempotency_key"
            )

        # 1. Idempotent replay guard on already-completed transaction
        if txn.transaction_status == TransactionStatus.COMPLETED and txn.external_erp_transaction_id:
            ledger = self._erp.get_retailer(txn.retailer_id)
            replay_result = ERPPostingResult(
                success=True,
                erp_transaction_id=txn.external_erp_transaction_id,
                erp_document_number=txn.external_erp_transaction_id,
                idempotency_key=txn.idempotency_key,
                duplicate_prevented=True,
                status="posted",
                integration_mode=self._erp.integration_mode,
                updated_outstanding_balance=ledger.outstanding_balance,
                message="Transaction already committed; returning persisted ERP reference",
            )
            return txn, replay_result

        if txn.transaction_status in (TransactionStatus.COMMITTING, TransactionStatus.CANCELLED):
            raise InvalidStateTransitionError(
                f"Cannot commit transaction in '{txn.transaction_status.value}' status"
            )

        # 2. Mandatory server-side confirmation check
        self._verify_confirmation_for_commit(txn=txn, user=user, confirmation_id=confirmation_id)

        # 3. Live policy revalidation immediately prior to ERP commit
        ledger = self._erp.get_retailer_ledger(txn.retailer_id)
        active_rules = self._persistence.operational.list_policy_rules(active_only=True)
        policy_result = self._policy_engine.check_policy(
            transaction=txn,
            ledger=ledger,
            actor=user,
            active_rules=active_rules,
        )
        if policy_result.decision == "BLOCKED":
            txn.transaction_status = TransactionStatus.REJECTED
            self._persistence.operational.update_transaction(txn)
            self._emit_audit(
                actor_id=user.id,
                transaction_id=txn.id,
                retailer_id=txn.retailer_id,
                event_type="TRANSACTION_COMMIT_BLOCKED",
                tool_name="commit_txn",
                result_status="BLOCKED",
                response_metadata={"reason": policy_result.explanation},
            )
            raise PolicyViolationError(f"Transaction blocked by policy: {policy_result.explanation}")

        if (
            policy_result.decision == "REQUIRES_APPROVAL"
            and txn.transaction_status != TransactionStatus.APPROVED
        ):
            txn.transaction_status = TransactionStatus.AWAITING_MANAGER_APPROVAL
            self._persistence.operational.update_transaction(txn)
            self._emit_audit(
                actor_id=user.id,
                transaction_id=txn.id,
                retailer_id=txn.retailer_id,
                event_type="TRANSACTION_COMMIT_BLOCKED",
                tool_name="commit_txn",
                result_status="REQUIRES_APPROVAL",
                response_metadata={"reason": policy_result.explanation},
            )
            raise PolicyViolationError(
                f"Manager approval required before committing: {policy_result.explanation}"
            )

        # 4. Execute through live Odoo ERP adapter
        txn.transaction_status = TransactionStatus.COMMITTING
        self._persistence.operational.update_transaction(txn)

        try:
            if txn.transaction_type == TransactionType.SALES_ORDER and txn.order_items:
                erp_res = self._erp.post_sales_order(
                    retailer_identifier=txn.retailer_id,
                    order_items=[item.model_dump(mode="json") for item in txn.order_items],
                    idempotency_key=txn.idempotency_key,
                    currency=txn.currency,
                    notes=txn.notes,
                )
            elif txn.cash_received > Decimal("0") and txn.return_amount > Decimal("0"):
                erp_res = self._erp.post_combined_transaction(
                    retailer_identifier=txn.retailer_id,
                    cash_amount=txn.cash_received,
                    return_amount=txn.return_amount,
                    return_type=txn.return_type,
                    idempotency_key=txn.idempotency_key,
                    currency=txn.currency,
                    notes=txn.notes,
                )
            elif txn.cash_received > Decimal("0"):
                erp_res = self._erp.post_payment(
                    retailer_identifier=txn.retailer_id,
                    amount=txn.cash_received,
                    idempotency_key=txn.idempotency_key,
                    currency=txn.currency,
                    notes=txn.notes,
                )
            else:
                erp_res = self._erp.post_return(
                    retailer_identifier=txn.retailer_id,
                    amount=txn.return_amount,
                    return_type=txn.return_type,
                    idempotency_key=txn.idempotency_key,
                    currency=txn.currency,
                    notes=txn.notes,
                )
        except Exception as exc:
            txn.transaction_status = TransactionStatus.FAILED
            self._persistence.operational.update_transaction(txn)
            self._emit_audit(
                actor_id=user.id,
                transaction_id=txn.id,
                retailer_id=txn.retailer_id,
                event_type="TRANSACTION_COMMIT_FAILED",
                tool_name="commit_txn",
                result_status="FAILED",
                response_metadata={"error": str(exc)},
            )
            self._unit_economics.record_transaction_commit_cost(
                transaction=txn,
                distributor_id=user.assigned_distributor,
                session=session,
                failed=True,
            )
            if isinstance(exc, ERPIntegrationError):
                raise
            raise ERPIntegrationError(f"ERP commit failed: {exc}") from exc

        if not erp_res.success:
            txn.transaction_status = TransactionStatus.FAILED
            self._persistence.operational.update_transaction(txn)
            self._unit_economics.record_transaction_commit_cost(
                transaction=txn,
                distributor_id=user.assigned_distributor,
                session=session,
                failed=True,
            )
            raise ERPIntegrationError(erp_res.message or "ERP rejected transaction commit")

        # 5. Persist COMPLETED only after ERP confirms success
        txn.external_erp_transaction_id = erp_res.erp_transaction_id
        txn.transaction_status = TransactionStatus.COMPLETED
        txn.committed_at = utc_now()
        completed = self._persistence.operational.update_transaction(txn)

        self._emit_audit(
            actor_id=user.id,
            transaction_id=completed.id,
            retailer_id=completed.retailer_id,
            event_type="TRANSACTION_COMMITTED",
            tool_name="commit_txn",
            result_status="SUCCESS",
            request_metadata={
                "confirmation_id": confirmation_id,
                "idempotency_key": completed.idempotency_key,
                "version": completed.transaction_version,
            },
            response_metadata={
                "external_erp_transaction_id": erp_res.erp_transaction_id,
                "erp_document_number": erp_res.erp_document_number,
                "duplicate_prevented": erp_res.duplicate_prevented,
                "updated_outstanding_balance": str(erp_res.updated_outstanding_balance),
            },
        )
        self._unit_economics.record_transaction_commit_cost(
            transaction=completed,
            distributor_id=user.assigned_distributor,
            session=session,
            failed=False,
        )
        return completed, erp_res

    # ------------------------------------------------------------ RBAC Queries
    def list_transactions(
        self,
        *,
        user: User,
        retailer_id: str | None = None,
        status: TransactionStatus | None = None,
        limit: int = 100,
    ) -> list[Transaction]:
        if has_permission(user, Permission.TRANSACTION_READ_DISTRIBUTOR):
            return self._persistence.operational.list_transactions(
                retailer_id=retailer_id,
                status=status,
                limit=limit,
            )
        if has_permission(user, Permission.TRANSACTION_READ_OWN):
            return self._persistence.operational.list_transactions(
                retailer_id=retailer_id,
                representative_id=user.id,
                status=status,
                limit=limit,
            )
        raise AuthorizationError("Not authorized to view transactions")

    def get_transaction_detail(
        self,
        *,
        transaction_id: str,
        user: User,
    ) -> tuple[Transaction, list[TransactionConfirmation]]:
        txn = self._persistence.operational.get_transaction(transaction_id)
        if txn is None:
            raise EntityNotFoundError("Transaction", transaction_id)

        if not has_permission(user, Permission.TRANSACTION_READ_DISTRIBUTOR):
            if not has_permission(user, Permission.TRANSACTION_READ_OWN) or txn.representative_id != user.id:
                raise AuthorizationError("Not authorized to view this transaction")

        confirmations = self._persistence.operational.list_confirmations_for_transaction(txn.id)
        return txn, confirmations

"""Backend-Controlled Governance Agent Gateway (masterPrompt.md Sections D.3–D.7).

Every AI agent tool invocation passes strictly through this gateway:
1. Tool allowlist check (rejects unknown/unregistered tools with 403 + audit)
2. Active, owned, unexpired AgentSession verification
3. Server-side RBAC, retailer-assignment scoping, and transaction ownership enforcement
4. Strict Pydantic v2 parameter validation
5. Timeout protection (`AGENT_TOOL_TIMEOUT_SECONDS`)
6. Stateful 11-state session progression (`READ -> CONFIRM -> ACT`)
7. SHA-256 hash-chained compliance audit emission + session tool history recording
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import time
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from app.agent.session_service import AgentSessionService
from app.agent.tool_schemas import (
    ALLOWED_TOOL_SCHEMAS,
    CheckPolicyArgs,
    CommitTxnArgs,
    DraftOrUpdateTransactionArgs,
    EscalateHITLArgs,
    GetRetailerLedgerArgs,
    ListMyTransactionsArgs,
    RecordConfirmationArgs,
    RequestCommittedAmendmentArgs,
    SearchProductsArgs,
    ToolExecutionResult,
)
from app.core.config import Settings
from app.core.exceptions import (
    AuthorizationError,
    InvalidStateTransitionError,
    KhaataVoiceError,
    ToolNotAllowedError,
    ToolTimeoutError,
)
from app.core.logging import redact_payload
from app.erp.interfaces import ERPIntegrationAdapter
from app.models.entities import AgentSession, User, utc_now
from app.models.enums import ActorType, SessionState, TransactionStatus, UserRole
from app.persistence.interfaces import PersistenceBundle
from app.security.rbac import Permission, has_permission
from app.services.audit_service import AuditService
from app.services.hitl_service import HITLService
from app.services.policy_engine import PolicyEngine
from app.services.transaction_service import TERMINAL_OR_LOCKED_STATUSES, TransactionService

logger = logging.getLogger(__name__)


class GovernanceAgentGateway:
    """Authoritative backend security & orchestration gateway for AI agent tools."""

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
        self._sessions = AgentSessionService(
            persistence=persistence,
            settings=settings,
            audit_service=self._audit,
        )
        self._txns = TransactionService(
            persistence=persistence,
            erp=erp,
            settings=settings,
            policy_engine=self._policy_engine,
            audit_service=self._audit,
        )
        self._hitl = HITLService(
            persistence=persistence,
            erp=erp,
            settings=settings,
            audit_service=self._audit,
            policy_engine=self._policy_engine,
        )

    @property
    def session_service(self) -> AgentSessionService:
        return self._sessions

    def _record_tool_history(
        self,
        *,
        session: AgentSession,
        tool_name: str,
        args: dict[str, Any],
        ok: bool,
        result_status: str,
        duration_ms: float,
        error_code: str | None = None,
    ) -> AgentSession:
        meta = dict(session.context_metadata)
        history = list(meta.get("tool_invocations") or [])
        history.append(
            {
                "tool_name": tool_name,
                "arguments": redact_payload(args),
                "ok": ok,
                "result_status": result_status,
                "error_code": error_code,
                "duration_ms": round(duration_ms, 2),
                "timestamp": utc_now().isoformat(),
            }
        )
        meta["tool_invocations"] = history[-50:]
        meta["last_activity_at"] = utc_now().isoformat()
        session.context_metadata = meta
        return self._persistence.operational.update_session(session)

    # ------------------------------------------------------ Tool Dispatchers
    def _handle_get_retailer_ledger(
        self, session: AgentSession, actor: User, args: GetRetailerLedgerArgs
    ) -> tuple[AgentSession, dict[str, Any]]:
        session = self._sessions.transition_state(
            session=session, new_state=SessionState.RETRIEVING_LEDGER
        )
        ledger = self._erp.get_retailer_ledger(args.retailer_id)

        # Enforce representative retailer assignment scope server-side
        if actor.role in (UserRole.FIELD_REPRESENTATIVE, UserRole.DELIVERY_REPRESENTATIVE):
            assigned = set(actor.assigned_retailer_ids)
            if ledger.retailer.id not in assigned and ledger.retailer.external_erp_id not in assigned:
                raise AuthorizationError(
                    f"Representative is not assigned to retailer '{ledger.retailer.id}'"
                )

        session.retailer_id = ledger.retailer.id
        session = self._sessions.transition_state(
            session=session,
            new_state=SessionState.PROCESSING,
            metadata_updates={
                "retailer_name": ledger.retailer.name,
                "retailer_account_status": ledger.account_status.value,
            },
        )
        return session, ledger.model_dump(mode="json")

    def _handle_search_products(
        self, session: AgentSession, actor: User, args: SearchProductsArgs
    ) -> tuple[AgentSession, dict[str, Any]]:
        products = self._erp.list_products(search=args.query, limit=args.limit)
        session = self._sessions.transition_state(
            session=session,
            new_state=SessionState.PROCESSING,
            metadata_updates={
                "last_product_search": args.query or "",
                "last_product_search_count": len(products),
            },
        )
        return session, {
            "count": len(products),
            "products": [p.model_dump(mode="json") for p in products],
        }

    def _handle_list_my_transactions(
        self, session: AgentSession, actor: User, args: ListMyTransactionsArgs
    ) -> tuple[AgentSession, dict[str, Any]]:
        txns = self._persistence.operational.list_transactions(
            representative_id=actor.id,
            retailer_id=args.retailer_id,
            limit=args.limit,
        )
        if args.pending_only:
            txns = [
                t
                for t in txns
                if t.transaction_status
                not in {
                    TransactionStatus.COMPLETED,
                    TransactionStatus.CANCELLED,
                    TransactionStatus.FAILED,
                    TransactionStatus.REJECTED,
                }
            ]

        resumed_payload: dict[str, Any] | None = None
        resumed_confirmation: dict[str, Any] | None = None
        if args.resume_transaction_id:
            target = self._persistence.operational.get_transaction(args.resume_transaction_id)
            if target is None:
                raise InvalidStateTransitionError(
                    f"Transaction '{args.resume_transaction_id}' was not found"
                )
            if target.representative_id != actor.id:
                raise AuthorizationError(
                    "Cannot resume another representative's transaction"
                )
            session.current_transaction_id = target.id
            session.retailer_id = target.retailer_id
            resumed_payload = target.model_dump(mode="json")
            if target.confirmation_id:
                conf = self._persistence.operational.get_confirmation(target.confirmation_id)
                if conf is not None:
                    resumed_confirmation = conf.model_dump(mode="json")
            next_state = (
                SessionState.AWAITING_CONFIRMATION
                if target.transaction_status == TransactionStatus.AWAITING_CONFIRMATION
                else (
                    SessionState.AWAITING_MANAGER_APPROVAL
                    if target.transaction_status == TransactionStatus.AWAITING_MANAGER_APPROVAL
                    else SessionState.PROCESSING
                )
            )
            session = self._sessions.transition_state(
                session=session,
                new_state=next_state,
                metadata_updates={
                    "resumed_transaction_id": target.id,
                    "transaction_version": target.transaction_version,
                    "confirmation_id": target.confirmation_id,
                },
            )
        else:
            session = self._sessions.transition_state(
                session=session,
                new_state=SessionState.PROCESSING,
            )

        return session, {
            "count": len(txns),
            "transactions": [t.model_dump(mode="json") for t in txns],
            "resumed_transaction": resumed_payload,
            "resumed_confirmation": resumed_confirmation,
        }

    def _handle_draft_or_update_transaction(
        self, session: AgentSession, actor: User, args: DraftOrUpdateTransactionArgs
    ) -> tuple[AgentSession, dict[str, Any]]:
        session = self._sessions.transition_state(session=session, new_state=SessionState.PROCESSING)

        target_txn_id = args.transaction_id or session.current_transaction_id
        existing_txn = (
            self._persistence.operational.get_transaction(target_txn_id)
            if target_txn_id
            else None
        )
        if args.transaction_id and existing_txn is not None and existing_txn.representative_id != actor.id:
            raise AuthorizationError("Cannot modify another representative's transaction")
        # Hard guard: NEVER silently append a second payment when the active transaction is already COMPLETED!
        if (
            existing_txn is not None
            and existing_txn.transaction_status in TERMINAL_OR_LOCKED_STATUSES
            and not args.start_new_transaction
        ):
            raise InvalidStateTransitionError(
                f"Transaction '{existing_txn.id}' (Cash ₹{existing_txn.cash_received}, "
                f"Return ₹{existing_txn.return_amount}, ERP '{existing_txn.external_erp_transaction_id}') "
                f"is ALREADY {existing_txn.transaction_status.value} and cannot be edited directly. "
                "Do NOT create a duplicate transaction. Call request_committed_amendment(...) to submit "
                "a Sales Manager approval request to update the actual record, or pass start_new_transaction=true "
                "ONLY if the representative wants to log a completely separate new collection."
            )

        can_update_existing = (
            existing_txn is not None
            and existing_txn.transaction_status not in TERMINAL_OR_LOCKED_STATUSES
            and not args.start_new_transaction
            and (args.retailer_id is None or args.retailer_id == existing_txn.retailer_id)
        )

        order_items_payload = (
            [item.model_dump(mode="json") for item in args.order_items]
            if args.order_items
            else None
        )

        if can_update_existing and existing_txn is not None:
            txn, invalidated = self._txns.update_draft(
                transaction_id=existing_txn.id,
                user=actor,
                cash_received=args.cash_received,
                return_amount=args.return_amount,
                return_type=args.return_type,
                order_items=order_items_payload,
                notes=args.notes,
            )
            action = "updated"
        else:
            retailer_ident = args.retailer_id or session.retailer_id
            if not retailer_ident:
                session = self._sessions.transition_state(
                    session=session, new_state=SessionState.NEEDS_CLARIFICATION
                )
                raise InvalidStateTransitionError(
                    "Retailer identity is required before creating a transaction draft"
                )
            txn = self._txns.create_draft(
                user=actor,
                retailer_identifier=retailer_ident,
                cash_received=args.cash_received,
                return_amount=args.return_amount,
                return_type=args.return_type,
                order_items=order_items_payload,
                currency=args.currency,
                notes=args.notes,
            )
            invalidated = 0
            action = "created"

        session.retailer_id = txn.retailer_id
        session.current_transaction_id = txn.id
        session = self._sessions.transition_state(
            session=session,
            new_state=SessionState.PROCESSING,
            metadata_updates={
                "extracted_transaction": {
                    "transaction_id": txn.id,
                    "retailer_id": txn.retailer_id,
                    "transaction_type": txn.transaction_type.value,
                    "cash_received": str(txn.cash_received),
                    "return_amount": str(txn.return_amount),
                    "return_type": txn.return_type.value,
                    "order_items": [i.model_dump(mode="json") for i in txn.order_items],
                    "order_total": str(txn.order_total),
                    "total_accounted_value": str(txn.total_accounted_value),
                    "notes": txn.notes,
                    "currency": txn.currency,
                },
                "transaction_version": txn.transaction_version,
                "confirmation_status": "INVALIDATED" if invalidated > 0 else "PENDING",
                "validation_result": None,
            },
        )
        return session, {
            "action": action,
            "invalidated_confirmations": invalidated,
            "transaction": txn.model_dump(mode="json"),
        }

    def _handle_check_policy(
        self, session: AgentSession, actor: User, args: CheckPolicyArgs
    ) -> tuple[AgentSession, dict[str, Any]]:
        txn_id = args.transaction_id or session.current_transaction_id
        if not txn_id:
            session = self._sessions.transition_state(
                session=session, new_state=SessionState.NEEDS_CLARIFICATION
            )
            raise InvalidStateTransitionError("No active transaction to validate")

        session = self._sessions.transition_state(
            session=session, new_state=SessionState.VALIDATING_POLICY
        )
        txn, validation = self._txns.validate_transaction(transaction_id=txn_id, user=actor)

        next_state = (
            SessionState.AWAITING_CONFIRMATION
            if validation.decision == "ALLOWED"
            else (
                SessionState.AWAITING_MANAGER_APPROVAL
                if validation.decision == "REQUIRES_APPROVAL"
                else SessionState.FAILED
            )
        )
        session.current_transaction_id = txn.id
        session.retailer_id = txn.retailer_id
        session = self._sessions.transition_state(
            session=session,
            new_state=next_state,
            metadata_updates={
                "transaction_version": txn.transaction_version,
                "validation_result": validation.model_dump(mode="json"),
            },
        )
        out = validation.model_dump(mode="json")
        out["transaction"] = txn.model_dump(mode="json")
        return session, out

    def _handle_record_confirmation(
        self, session: AgentSession, actor: User, args: RecordConfirmationArgs
    ) -> tuple[AgentSession, dict[str, Any]]:
        txn_id = args.transaction_id or session.current_transaction_id
        if not txn_id:
            raise InvalidStateTransitionError("No active transaction to confirm")

        txn, conf = self._txns.confirm_transaction(
            transaction_id=txn_id,
            user=actor,
            confirmation_text=args.confirmation_text,
            expected_version=args.expected_version,
        )
        session.current_transaction_id = txn.id
        session.retailer_id = txn.retailer_id
        session = self._sessions.transition_state(
            session=session,
            new_state=SessionState.PROCESSING,
            metadata_updates={
                "confirmation_status": conf.confirmation_status.value,
                "confirmation_id": conf.id,
                "transaction_version": txn.transaction_version,
            },
        )
        return session, {
            "confirmation": conf.model_dump(mode="json"),
            "transaction": txn.model_dump(mode="json"),
            "transaction_status": txn.transaction_status.value,
            "transaction_version": txn.transaction_version,
        }

    def _handle_commit_txn(
        self, session: AgentSession, actor: User, args: CommitTxnArgs
    ) -> tuple[AgentSession, dict[str, Any]]:
        txn_id = args.transaction_id or session.current_transaction_id
        if not txn_id:
            raise InvalidStateTransitionError("No active transaction to commit")

        session = self._sessions.transition_state(
            session=session, new_state=SessionState.COMMITTING
        )
        try:
            txn, erp_res = self._txns.commit_transaction(
                transaction_id=txn_id,
                user=actor,
                confirmation_id=args.confirmation_id,
                idempotency_key=args.idempotency_key,
                session=session,
            )
        except Exception:
            self._sessions.transition_state(
                session=session,
                new_state=SessionState.FAILED,
                metadata_updates={"erp_execution_status": "FAILED"},
            )
            raise

        session.current_transaction_id = txn.id
        session.retailer_id = txn.retailer_id
        session = self._sessions.transition_state(
            session=session,
            new_state=SessionState.COMPLETED,
            metadata_updates={
                "erp_execution_status": "COMPLETED",
                "external_erp_transaction_id": erp_res.erp_transaction_id,
                "erp_document_number": erp_res.erp_document_number,
            },
        )
        return session, {
            "transaction": txn.model_dump(mode="json"),
            "erp_result": erp_res.model_dump(mode="json"),
        }

    def _handle_escalate_hitl(
        self, session: AgentSession, actor: User, args: EscalateHITLArgs
    ) -> tuple[AgentSession, dict[str, Any]]:
        txn_id = args.transaction_id or session.current_transaction_id
        if not txn_id:
            raise InvalidStateTransitionError("No active transaction to escalate")

        exc = self._hitl.escalate_hitl(
            transaction_id=txn_id,
            actor=actor,
            policy_violation=args.policy_violation,
            reason=args.reason,
            actor_type=ActorType.AGENT,
        )
        session = self._sessions.transition_state(
            session=session,
            new_state=SessionState.AWAITING_MANAGER_APPROVAL,
            metadata_updates={
                "approval_status": exc.approval_status.value,
                "hitl_exception_id": exc.id,
                "assigned_manager_id": exc.assigned_manager_id,
            },
        )
        return session, exc.model_dump(mode="json")

    def _handle_request_committed_amendment(
        self, session: AgentSession, actor: User, args: RequestCommittedAmendmentArgs
    ) -> tuple[AgentSession, dict[str, Any]]:
        txn_id = args.transaction_id or session.current_transaction_id
        if not txn_id:
            raise InvalidStateTransitionError("No committed transaction found to amend")

        exc = self._hitl.request_committed_amendment(
            transaction_id=txn_id,
            actor=actor,
            proposed_cash_received=args.proposed_cash_received,
            proposed_return_amount=args.proposed_return_amount,
            proposed_return_type=args.proposed_return_type,
            reason=args.reason,
            proposed_notes=args.proposed_notes,
            actor_type=ActorType.AGENT,
        )
        session = self._sessions.transition_state(
            session=session,
            new_state=SessionState.AWAITING_MANAGER_APPROVAL,
            metadata_updates={
                "approval_status": exc.approval_status.value,
                "hitl_exception_id": exc.id,
                "assigned_manager_id": exc.assigned_manager_id,
                "exception_type": exc.exception_type,
            },
        )
        return session, exc.model_dump(mode="json")

    def _dispatch_validated(
        self, session: AgentSession, actor: User, tool_name: str, parsed_args: Any
    ) -> tuple[AgentSession, dict[str, Any]]:
        if tool_name == "get_retailer_ledger":
            return self._handle_get_retailer_ledger(session, actor, parsed_args)
        if tool_name == "search_products":
            return self._handle_search_products(session, actor, parsed_args)
        if tool_name == "list_my_transactions":
            return self._handle_list_my_transactions(session, actor, parsed_args)
        if tool_name == "draft_or_update_transaction":
            return self._handle_draft_or_update_transaction(session, actor, parsed_args)
        if tool_name == "check_policy":
            return self._handle_check_policy(session, actor, parsed_args)
        if tool_name == "record_confirmation":
            return self._handle_record_confirmation(session, actor, parsed_args)
        if tool_name == "commit_txn":
            return self._handle_commit_txn(session, actor, parsed_args)
        if tool_name == "escalate_hitl":
            return self._handle_escalate_hitl(session, actor, parsed_args)
        if tool_name == "request_committed_amendment":
            return self._handle_request_committed_amendment(session, actor, parsed_args)
        raise ToolNotAllowedError(tool_name)

    # ------------------------------------------------- Governed Entry Point
    def execute_tool(
        self,
        *,
        session_id: str,
        actor: User,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        raise_on_error: bool = True,
    ) -> ToolExecutionResult:
        """Execute a governed enterprise tool with allowlist, RBAC, schema, timeout, and audit."""
        raw_args = arguments or {}
        started = time.perf_counter()

        # 1. Verify active owned session & agent permission
        session = self._sessions.require_active_owned_session(session_id=session_id, user=actor)
        if not has_permission(actor, Permission.AGENT_SESSION_USE):
            raise AuthorizationError(
                f"Role '{actor.role.value}' is not authorized to invoke agent tools"
            )

        # 2. Enforce strict tool allowlist
        schema_cls = ALLOWED_TOOL_SCHEMAS.get(tool_name)
        if schema_cls is None:
            self._audit.record(
                actor_type=ActorType.AGENT,
                actor_id=actor.id,
                session_id=session.id,
                transaction_id=session.current_transaction_id,
                retailer_id=session.retailer_id,
                event_type="AGENT_TOOL_BLOCKED",
                tool_name=tool_name,
                request_metadata={"arguments": raw_args},
                response_metadata={"reason": "TOOL_NOT_ALLOWED"},
                result_status="BLOCKED",
            )
            err = ToolNotAllowedError(tool_name)
            if raise_on_error:
                raise err
            return ToolExecutionResult(
                tool_name=tool_name,
                ok=False,
                session_state=session.session_status,
                error_code=err.code,
                error_message=err.message,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )

        # 3. Validate tool parameters strictly against Pydantic schema
        try:
            parsed_args = schema_cls.model_validate(raw_args)
        except ValidationError as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            self._audit.record(
                actor_type=ActorType.AGENT,
                actor_id=actor.id,
                session_id=session.id,
                transaction_id=session.current_transaction_id,
                retailer_id=session.retailer_id,
                event_type="AGENT_TOOL_INVALID_ARGS",
                tool_name=tool_name,
                request_metadata={"arguments": raw_args},
                response_metadata={"error": str(exc)},
                result_status="INVALID_ARGS",
            )
            if raise_on_error:
                raise InvalidStateTransitionError(f"Invalid arguments for '{tool_name}': {exc}") from exc
            return ToolExecutionResult(
                tool_name=tool_name,
                ok=False,
                session_state=session.session_status,
                error_code="INVALID_ARGUMENTS",
                error_message=str(exc),
                duration_ms=duration_ms,
            )

        # 4. Execute with timeout guard
        timeout_sec = self._settings.agent_tool_timeout_seconds
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    self._dispatch_validated, session, actor, tool_name, parsed_args
                )
                try:
                    updated_session, result_data = future.result(timeout=timeout_sec)
                except concurrent.futures.TimeoutError as exc:
                    raise ToolTimeoutError(tool_name, timeout_sec) from exc
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            err_code = exc.code if isinstance(exc, KhaataVoiceError) else "TOOL_EXECUTION_ERROR"
            err_msg = exc.message if isinstance(exc, KhaataVoiceError) else str(exc)

            latest_session = self._persistence.operational.get_session(session.id) or session
            self._record_tool_history(
                session=latest_session,
                tool_name=tool_name,
                args=raw_args,
                ok=False,
                result_status="ERROR",
                duration_ms=duration_ms,
                error_code=err_code,
            )
            self._audit.record(
                actor_type=ActorType.AGENT,
                actor_id=actor.id,
                session_id=session.id,
                transaction_id=latest_session.current_transaction_id,
                retailer_id=latest_session.retailer_id,
                event_type="AGENT_TOOL_CALL",
                tool_name=tool_name,
                request_metadata={"arguments": raw_args},
                response_metadata={"error_code": err_code, "error_message": err_msg},
                result_status="FAILED",
            )
            if raise_on_error:
                raise
            return ToolExecutionResult(
                tool_name=tool_name,
                ok=False,
                session_state=latest_session.session_status,
                error_code=err_code,
                error_message=err_msg,
                duration_ms=duration_ms,
            )

        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        updated_session = self._record_tool_history(
            session=updated_session,
            tool_name=tool_name,
            args=raw_args,
            ok=True,
            result_status="SUCCESS",
            duration_ms=duration_ms,
        )
        self._audit.record(
            actor_type=ActorType.AGENT,
            actor_id=actor.id,
            session_id=updated_session.id,
            transaction_id=updated_session.current_transaction_id,
            retailer_id=updated_session.retailer_id,
            event_type="AGENT_TOOL_CALL",
            tool_name=tool_name,
            request_metadata={"arguments": raw_args},
            response_metadata={"session_state": updated_session.session_status.value},
            result_status="SUCCESS",
        )
        return ToolExecutionResult(
            tool_name=tool_name,
            ok=True,
            session_state=updated_session.session_status,
            data=result_data,
            duration_ms=duration_ms,
        )

    async def execute_tool_async(
        self,
        *,
        session_id: str,
        actor: User,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        raise_on_error: bool = False,
    ) -> ToolExecutionResult:
        """Async wrapper used by F08 Gemini Live WebSocket streaming gateway."""
        return await asyncio.to_thread(
            self.execute_tool,
            session_id=session_id,
            actor=actor,
            tool_name=tool_name,
            arguments=arguments,
            raise_on_error=raise_on_error,
        )

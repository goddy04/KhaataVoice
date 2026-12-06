"""Strict Pydantic v2 tool contracts (Section D.5) and Gemini Live function declarations."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import ReturnType, SessionState


class ToolArgsBase(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class GetRetailerLedgerArgs(ToolArgsBase):
    retailer_id: str = Field(
        ...,
        min_length=1,
        max_length=150,
        description="Retailer code (e.g. KV-RET-001), Odoo partner ID, or retailer name.",
    )


class SearchProductsArgs(ToolArgsBase):
    query: str | None = Field(
        default=None,
        max_length=120,
        description="Optional product name or SKU search term (omit to list top catalog products).",
    )
    limit: int = Field(default=20, ge=1, le=50)


class OrderItemArg(ToolArgsBase):
    product_identifier: str = Field(
        ...,
        min_length=1,
        max_length=150,
        description="Odoo product ID, SKU (e.g. KV-PROD-001), or product name (e.g. Aashirvaad Atta 5kg).",
    )
    quantity: Decimal = Field(..., gt=Decimal("0"))


class ListMyTransactionsArgs(ToolArgsBase):
    retailer_id: str | None = Field(
        default=None,
        max_length=150,
        description="Optional retailer code (e.g. KV-RET-001) to filter transactions.",
    )
    pending_only: bool = Field(
        default=False,
        description="Set true to return only uncommitted/pending drafts, confirmed orders, or HITL items.",
    )
    resume_transaction_id: str | None = Field(
        default=None,
        max_length=120,
        description="Optional transaction ID (e.g. txn_...) to re-attach as the active transaction in this session.",
    )
    limit: int = Field(default=10, ge=1, le=25)


class DraftOrUpdateTransactionArgs(ToolArgsBase):
    transaction_id: str | None = Field(
        default=None,
        max_length=120,
        description="Optional existing uncommitted transaction ID to resume and update instead of creating a new draft.",
    )
    retailer_id: str | None = Field(
        default=None,
        max_length=150,
        description="Retailer code/ID/name (defaults to active session retailer when updating).",
    )
    cash_received: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    return_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    return_type: ReturnType = Field(default=ReturnType.NONE)
    order_items: list[OrderItemArg] = Field(
        default_factory=list,
        description="List of product order items (for SALES_ORDER). Leave empty for cash/return collections.",
    )
    currency: str = Field(default="INR", min_length=3, max_length=3)
    notes: str | None = Field(
        default=None,
        max_length=500,
        description="Optional note/reason explicitly spoken by the representative (persisted in KhaataVoice and Odoo).",
    )
    note_declined: bool = Field(
        default=False,
        description="Set true ONLY after the representative explicitly says they want no note / leave it blank.",
    )
    start_new_transaction: bool = Field(
        default=False,
        description="Set true ONLY when starting a completely separate new transaction after a previous one was committed.",
    )


class CheckPolicyArgs(ToolArgsBase):
    transaction_id: str | None = Field(
        default=None,
        description="Transaction ID to validate (defaults to active session transaction).",
    )


class RecordConfirmationArgs(ToolArgsBase):
    confirmation_text: str = Field(
        ...,
        min_length=3,
        max_length=1000,
        description="Exact spoken read-back summary confirmed by the representative.",
    )
    expected_version: int = Field(
        ...,
        ge=1,
        description="Exact transaction_version confirmed by the representative.",
    )
    transaction_id: str | None = Field(
        default=None,
        description="Transaction ID being confirmed (defaults to active session transaction).",
    )


class CommitTxnArgs(ToolArgsBase):
    transaction_id: str | None = Field(
        default=None,
        description="Transaction ID to commit (defaults to active session transaction).",
    )
    confirmation_id: str = Field(
        ...,
        min_length=1,
        description="Confirmation ID returned by record_confirmation() for the exact current version.",
    )
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class EscalateHITLArgs(ToolArgsBase):
    transaction_id: str | None = Field(
        default=None,
        description="Transaction ID to escalate (defaults to active session transaction).",
    )
    confirmation_id: str | None = Field(
        default=None,
        min_length=1,
        description="Confirmation ID returned by record_confirmation() for the exact current version.",
    )
    policy_violation: str | None = Field(default=None, max_length=150)
    reason: str | None = Field(default=None, max_length=1000)


class RequestCommittedAmendmentArgs(ToolArgsBase):
    transaction_id: str | None = Field(
        default=None,
        description="Committed transaction ID to amend (defaults to active session transaction).",
    )
    proposed_cash_received: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    proposed_return_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    proposed_return_type: ReturnType = Field(default=ReturnType.NONE)
    reason: str = Field(..., min_length=3, max_length=1000)
    proposed_notes: str | None = Field(default=None, max_length=500)


ALLOWED_TOOL_SCHEMAS: dict[str, type[ToolArgsBase]] = {
    "get_retailer_ledger": GetRetailerLedgerArgs,
    "search_products": SearchProductsArgs,
    "list_my_transactions": ListMyTransactionsArgs,
    "draft_or_update_transaction": DraftOrUpdateTransactionArgs,
    "check_policy": CheckPolicyArgs,
    "record_confirmation": RecordConfirmationArgs,
    "commit_txn": CommitTxnArgs,
    "escalate_hitl": EscalateHITLArgs,
    "request_committed_amendment": RequestCommittedAmendmentArgs,
}


class ToolExecutionResult(BaseModel):
    """Structured governed response returned to Gemini and the REST/WS gateway."""

    tool_name: str
    ok: bool
    session_state: SessionState
    data: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    error_message: str | None = None
    duration_ms: float = 0.0
    executed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def get_gemini_tool_declarations() -> list[dict[str, Any]]:
    """Return official google-genai FunctionDeclaration dicts for all governed tools."""
    return [
        {
            "name": "get_retailer_ledger",
            "description": (
                "Retrieve the authoritative live retailer ledger from Odoo ERP including "
                "outstanding balance, credit limit, available credit, account status, and recent transactions."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "retailer_id": {
                        "type": "STRING",
                        "description": "Retailer code (e.g. KV-RET-001), Odoo ID, or retailer name (e.g. Kumar Stores).",
                    }
                },
                "required": ["retailer_id"],
            },
        },
        {
            "name": "search_products",
            "description": (
                "Search the live Odoo product catalog to verify exact SKU codes, unit prices (INR), UoM, "
                "and real-time stock quantities before drafting any Sales Order. NEVER guess product prices or stock."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "query": {
                        "type": "STRING",
                        "description": "Optional product name or SKU search term (e.g. 'Atta', 'Salt', 'KV-PROD-001').",
                    },
                    "limit": {
                        "type": "INTEGER",
                        "description": "Maximum number of products to return (default 20).",
                    },
                },
            },
        },
        {
            "name": "list_my_transactions",
            "description": (
                "List the representative's persisted KhaataVoice transactions and sales orders (including uncommitted "
                "DRAFT / CONFIRMED / AWAITING_CONFIRMATION items from earlier voice sessions as well as recent "
                "COMPLETED orders). Pass `resume_transaction_id` to re-attach an uncommitted order/draft to the "
                "current session so it can be edited, confirmed, or committed without creating a duplicate."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "retailer_id": {
                        "type": "STRING",
                        "description": "Optional retailer code (e.g. KV-RET-001) to filter by.",
                    },
                    "pending_only": {
                        "type": "BOOLEAN",
                        "description": "Set true to list only uncommitted/open drafts and confirmed-but-uncommitted orders.",
                    },
                    "resume_transaction_id": {
                        "type": "STRING",
                        "description": "Optional transaction ID (e.g. txn_...) to re-attach as the active transaction.",
                    },
                    "limit": {
                        "type": "INTEGER",
                        "description": "Maximum number of recent transactions to return (default 10).",
                    },
                },
            },
        },
        {
            "name": "draft_or_update_transaction",
            "description": (
                "Create a new draft transaction or update an active/resumed draft — supports cash/return "
                "collections OR product Sales Orders (`order_items`). Updating automatically increments "
                "transaction_version and invalidates any prior confirmation."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "transaction_id": {
                        "type": "STRING",
                        "description": "Optional existing uncommitted transaction ID to update in-place instead of creating a duplicate.",
                    },
                    "retailer_id": {
                        "type": "STRING",
                        "description": "Retailer code (e.g. KV-RET-001) or retailer name. Always include this.",
                    },
                    "cash_received": {
                        "type": "NUMBER",
                        "description": "Cash collected from retailer in INR (0 for return-only or sales-order transactions).",
                    },
                    "return_amount": {
                        "type": "NUMBER",
                        "description": "Value of returned or damaged goods in INR (0 for cash-only or sales-order transactions).",
                    },
                    "return_type": {
                        "type": "STRING",
                        "enum": ["none", "product_return", "damaged_goods"],
                        "description": "Category of return; required if return_amount > 0.",
                    },
                    "order_items": {
                        "type": "ARRAY",
                        "description": "Product items for a Sales Order (leave empty for cash/return collections). Unit prices are computed authoritatively from Odoo.",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "product_identifier": {
                                    "type": "STRING",
                                    "description": "Odoo product ID, SKU (e.g. KV-PROD-001), or product name.",
                                },
                                "quantity": {
                                    "type": "NUMBER",
                                    "description": "Ordered quantity (must be > 0).",
                                },
                            },
                            "required": ["product_identifier", "quantity"],
                        },
                    },
                    "notes": {
                        "type": "STRING",
                        "description": "Optional note or reason EXPLICITLY spoken by the representative (synced to KhaataVoice and Odoo Memo/Order/Delivery Note). NEVER invent a note yourself — omit if the rep has not spoken one.",
                    },
                    "note_declined": {
                        "type": "BOOLEAN",
                        "description": "Set true ONLY AFTER asking the representative and hearing them say 'no note', 'none', 'skip', or 'leave it blank'.",
                    },
                    "start_new_transaction": {
                        "type": "BOOLEAN",
                        "description": "Set true ONLY when logging a completely separate new collection after an earlier one was already committed. NEVER set true to correct a committed transaction — use request_committed_amendment instead.",
                    },
                },
                "required": ["retailer_id", "cash_received", "return_amount", "return_type"],
            },
        },
        {
            "name": "check_policy",
            "description": (
                "Validate the active transaction against live Odoo credit limits and distributor policy rules. "
                "Returns ALLOWED, REQUIRES_APPROVAL, or BLOCKED with exact explanation."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "transaction_id": {
                        "type": "STRING",
                        "description": "Optional transaction ID (defaults to active session transaction).",
                    }
                },
            },
        },
        {
            "name": "record_confirmation",
            "description": (
                "Record explicit confirmation ONLY AFTER reading back the exact retailer name, amounts, "
                "and return details to the representative and receiving their clear spoken agreement."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "confirmation_text": {
                        "type": "STRING",
                        "description": "Exact read-back summary confirmed by the representative.",
                    },
                    "expected_version": {
                        "type": "INTEGER",
                        "description": "Exact transaction_version being confirmed.",
                    },
                    "transaction_id": {
                        "type": "STRING",
                        "description": "Optional transaction ID (defaults to active session transaction).",
                    },
                },
                "required": ["confirmation_text", "expected_version"],
            },
        },
        {
            "name": "commit_txn",
            "description": (
                "Commit a policy-validated, explicitly confirmed transaction to the live Odoo ERP. "
                "Never call before record_confirmation() succeeds."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "transaction_id": {
                        "type": "STRING",
                        "description": "Optional transaction ID (defaults to active session transaction).",
                    },
                    "confirmation_id": {
                        "type": "STRING",
                        "description": "Confirmation ID returned by record_confirmation().",
                    },
                    "idempotency_key": {
                        "type": "STRING",
                        "description": "Optional idempotency key matching the transaction.",
                    },
                },
                "required": ["confirmation_id"],
            },
        },
        {
            "name": "escalate_hitl",
            "description": (
                "Escalate a transaction that received REQUIRES_APPROVAL from check_policy() to an "
                "authorized Sales Manager for Human-in-the-Loop approval. MUST ONLY be called AFTER "
                "receiving explicit spoken confirmation from the representative and calling record_confirmation()."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "transaction_id": {
                        "type": "STRING",
                        "description": "Optional transaction ID (defaults to active session transaction).",
                    },
                    "confirmation_id": {
                        "type": "STRING",
                        "description": "Confirmation ID returned by record_confirmation() for the current version.",
                    },
                    "policy_violation": {
                        "type": "STRING",
                        "description": "Violated policy ID from check_policy().",
                    },
                    "reason": {
                        "type": "STRING",
                        "description": "Clear summary of why manager approval is needed.",
                    },
                },
            },
        },
        {
            "name": "request_committed_amendment",
            "description": (
                "Raise a Sales Manager HITL approval request to correct an ALREADY COMMITTED Odoo transaction "
                "(e.g., rep committed ₹20,000 by mistake instead of ₹2,000). Never modifies Odoo directly; "
                "once the Sales Manager approves, the backend updates the exact Odoo and Firestore record in-place."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "transaction_id": {
                        "type": "STRING",
                        "description": "Optional committed transaction ID (defaults to active session transaction).",
                    },
                    "proposed_cash_received": {
                        "type": "NUMBER",
                        "description": "Corrected cash received amount in INR (>= 0).",
                    },
                    "proposed_return_amount": {
                        "type": "NUMBER",
                        "description": "Corrected return amount in INR (>= 0).",
                    },
                    "proposed_return_type": {
                        "type": "STRING",
                        "enum": ["none", "product_return", "damaged_goods"],
                        "description": "Corrected return category.",
                    },
                    "reason": {
                        "type": "STRING",
                        "description": "Clear reason why the already-committed transaction needs correction.",
                    },
                    "proposed_notes": {
                        "type": "STRING",
                        "description": "Optional updated notes.",
                    },
                },
                "required": ["proposed_cash_received", "proposed_return_amount", "proposed_return_type", "reason"],
            },
        },
    ]

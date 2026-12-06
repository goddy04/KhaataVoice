"""Typed Pydantic v2 schemas for ERP retailer lookup, live ledgers, and postings."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import AccountStatus


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ERPSeedPolicy(BaseModel):
    """Seed credit policy fields retrieved live from Odoo ERP."""

    use_partner_credit_limit: bool
    credit_limit: Decimal = Field(ge=Decimal("0"))
    trust_level: str = "normal"
    source: str = "ODOO_LIVE"


class ERPRetailerSummary(BaseModel):
    """Retailer summary sourced directly from the authoritative ERP."""

    id: str  # KhaataVoice code (e.g. KV-RET-001) or odoo_<partner_id>
    external_erp_id: str  # Numeric Odoo res.partner ID as string
    odoo_partner_id: int
    name: str
    email: str | None = None
    phone: str | None = None
    outstanding_balance: Decimal = Field(ge=Decimal("0"))
    advance_credit: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    uninvoiced_orders_total: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    credit_limit: Decimal = Field(ge=Decimal("0"))
    available_credit: Decimal = Field(ge=Decimal("0"))
    credit_overage: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    account_status: AccountStatus
    currency: str = "INR"
    integration_mode: str = "LIVE_ODOO_ERP"


class ERPProduct(BaseModel):
    """Sellable SKU retrieved live from Odoo `product.product`."""

    id: int
    sku: str | None = None
    name: str
    unit_price: Decimal = Field(ge=Decimal("0"))
    uom: str = "Units"
    qty_available: Decimal = Field(default=Decimal("0.00"))
    currency: str = "INR"


class ERPTransactionRecord(BaseModel):
    """Posted invoice, payment, return credit note, or sales order retrieved from Odoo ERP."""

    erp_transaction_id: str
    erp_document_number: str
    record_type: Literal["INVOICE", "PAYMENT", "CREDIT_NOTE", "SALES_ORDER"]
    amount: Decimal
    residual_amount: Decimal | None = None
    currency: str = "INR"
    state: str
    date: str | None = None
    reference: str | None = None
    partner_id: str


class ERPLedgerSnapshot(BaseModel):
    """Authoritative live retailer ledger returned by `get_retailer_ledger()`."""

    retailer: ERPRetailerSummary
    outstanding_balance: Decimal
    advance_credit: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    uninvoiced_orders_total: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    credit_limit: Decimal
    available_credit: Decimal
    credit_overage: Decimal
    credit_utilization_pct: float
    account_status: AccountStatus
    currency: str = "INR"
    seed_policy: ERPSeedPolicy
    recent_invoices: list[ERPTransactionRecord] = Field(default_factory=list)
    recent_payments: list[ERPTransactionRecord] = Field(default_factory=list)
    recent_returns: list[ERPTransactionRecord] = Field(default_factory=list)
    recent_transactions: list[ERPTransactionRecord] = Field(default_factory=list)
    integration_mode: str = "LIVE_ODOO_ERP"
    retrieved_at: datetime = Field(default_factory=_utc_now)


class ERPPostingResult(BaseModel):
    """Structured result returned after posting a payment/return/combined transaction to ERP."""

    success: bool
    erp_transaction_id: str
    erp_document_number: str
    payment_erp_id: str | None = None
    payment_document_number: str | None = None
    return_erp_id: str | None = None
    return_document_number: str | None = None
    invoice_erp_id: str | None = None
    invoice_document_number: str | None = None
    delivery_state: str | None = None
    idempotency_key: str
    duplicate_prevented: bool = False
    status: str
    integration_mode: str = "LIVE_ODOO_ERP"
    updated_outstanding_balance: Decimal | None = None
    posted_at: datetime = Field(default_factory=_utc_now)
    message: str = ""


class ERPTransactionStatus(BaseModel):
    """Live execution status of a posted ERP transaction."""

    erp_transaction_id: str
    erp_document_number: str
    record_type: Literal["PAYMENT", "CREDIT_NOTE", "INVOICE", "COMBINED", "SALES_ORDER"]
    state: str
    amount: Decimal
    currency: str = "INR"
    reference: str | None = None
    integration_mode: str = "LIVE_ODOO_ERP"

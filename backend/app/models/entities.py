"""Strict Pydantic v2 domain schemas for all 9 entities in masterPrompt.md Section F.

Operational entities (1-7) are stored in Cloud Firestore (or SQLite in offline unit tests).
Compliance & analytics entities (8-9) are stored in BigQuery `khaatavoice_audit`
(or SQLite in offline unit tests).
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import (
    AccountStatus,
    ActorType,
    ApprovalRequirement,
    ApprovalStatus,
    ConfirmationStatus,
    MeasurementType,
    PolicyType,
    ReturnType,
    SessionState,
    TransactionStatus,
    TransactionType,
    UserRole,
    UserStatus,
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:16]}"


class KhaataBaseModel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        str_strip_whitespace=True,
        validate_assignment=True,
    )


# ---------------------------------------------------------------------------
# 1. Users (Section F.1)
# ---------------------------------------------------------------------------
class User(KhaataBaseModel):
    id: str = Field(default_factory=lambda: new_id("usr"))
    name: str = Field(..., min_length=1, max_length=150)
    email: str = Field(..., min_length=3, max_length=254)
    auth_identifier: str = Field(..., min_length=1, max_length=255)
    password_hash: str | None = Field(default=None, repr=False)
    role: UserRole
    status: UserStatus = UserStatus.ACTIVE
    assigned_distributor: str = Field(..., min_length=1, max_length=100)
    assigned_retailer_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        if "@" not in value:
            raise ValueError("email must contain '@'")
        return value.lower()


# ---------------------------------------------------------------------------
# 2. Retailers (Section F.2 — Reference metadata; live financial ledger is in Odoo)
# ---------------------------------------------------------------------------
class Retailer(KhaataBaseModel):
    id: str = Field(default_factory=lambda: new_id("ret"))
    external_erp_id: str = Field(..., min_length=1, max_length=128)
    name: str = Field(..., min_length=1, max_length=200)
    contact_details: dict[str, Any] = Field(default_factory=dict)
    distributor_id: str = Field(..., min_length=1, max_length=100)
    # Cached reference synced from Odoo — never an independently editable ledger
    credit_limit: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    account_status: AccountStatus = AccountStatus.ACTIVE
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


# ---------------------------------------------------------------------------
# 3. Transactions (Section F.3 — Collections, Returns & Product Sales Orders)
# ---------------------------------------------------------------------------
class SalesOrderItem(KhaataBaseModel):
    product_id: int = Field(..., ge=1)
    sku: str | None = None
    product_name: str = Field(..., min_length=1, max_length=250)
    quantity: Decimal = Field(..., gt=Decimal("0"))
    uom: str = Field(default="Units", min_length=1, max_length=64)
    unit_price: Decimal = Field(..., ge=Decimal("0"))
    subtotal: Decimal = Field(..., ge=Decimal("0"))
    available_qty: Decimal | None = None


class Transaction(KhaataBaseModel):
    id: str = Field(default_factory=lambda: new_id("txn"))
    external_erp_transaction_id: str | None = None
    retailer_id: str = Field(..., min_length=1)
    representative_id: str = Field(..., min_length=1)
    transaction_type: TransactionType
    cash_received: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    return_amount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    return_type: ReturnType = ReturnType.NONE
    order_items: list[SalesOrderItem] = Field(default_factory=list)
    order_total: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    currency: str = Field(default="INR", min_length=3, max_length=3)
    transaction_status: TransactionStatus = TransactionStatus.DRAFT
    transaction_version: int = Field(default=1, ge=1)
    confirmation_id: str | None = None
    policy_validation_id: str | None = None
    idempotency_key: str = Field(default_factory=lambda: f"idem_{uuid4().hex}")
    notes: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    committed_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.upper()

    @model_validator(mode="after")
    def validate_amounts_and_return_type(self) -> "Transaction":
        if self.order_items:
            computed = sum((item.subtotal for item in self.order_items), Decimal("0.00")).quantize(
                Decimal("0.01")
            )
            if self.order_total == Decimal("0"):
                self.order_total = computed
        if self.transaction_type == TransactionType.SALES_ORDER and not self.order_items:
            raise ValueError("SALES_ORDER transactions require at least one order item")
        if (
            self.cash_received == Decimal("0")
            and self.return_amount == Decimal("0")
            and self.order_total == Decimal("0")
        ):
            raise ValueError("At least one of cash_received, return_amount, or order_total must be greater than 0")
        if self.return_amount > Decimal("0") and self.return_type == ReturnType.NONE:
            raise ValueError("return_type must be specified when return_amount > 0")
        return self

    @property
    def total_accounted_value(self) -> Decimal:
        return self.cash_received + self.return_amount + self.order_total


# ---------------------------------------------------------------------------
# 4. Agent Sessions (Section F.4 — No raw audio persisted indefinitely)
# ---------------------------------------------------------------------------
class AgentSession(KhaataBaseModel):
    id: str = Field(default_factory=lambda: new_id("ses"))
    user_id: str = Field(..., min_length=1)
    session_status: SessionState = SessionState.IDLE
    retailer_id: str | None = None
    current_transaction_id: str | None = None
    started_at: datetime = Field(default_factory=utc_now)
    ended_at: datetime | None = None
    context_metadata: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# 5. Transaction Confirmations (Section F.5 — Version-bound mandatory read-back)
# ---------------------------------------------------------------------------
class TransactionConfirmation(KhaataBaseModel):
    id: str = Field(default_factory=lambda: new_id("cnf"))
    transaction_id: str = Field(..., min_length=1)
    transaction_version: int = Field(..., ge=1)
    confirmation_text: str = Field(..., min_length=1)
    confirmation_status: ConfirmationStatus = ConfirmationStatus.PENDING
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None
    invalidated_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)


# ---------------------------------------------------------------------------
# 6. Policy Rules (Section F.6 — Composes with Odoo seed policies)
# ---------------------------------------------------------------------------
class PolicyRule(KhaataBaseModel):
    id: str = Field(default_factory=lambda: new_id("pol"))
    policy_name: str = Field(..., min_length=1, max_length=150)
    policy_type: PolicyType
    applicable_role: UserRole | None = None
    retailer_scope: str = Field(default="ALL", min_length=1, max_length=128)
    configured_limit: Decimal = Field(..., ge=Decimal("0"))
    approval_requirement: ApprovalRequirement = ApprovalRequirement.MANAGER_APPROVAL
    source: str = Field(default="ODOO_SYNC", min_length=1, max_length=64)
    active_status: bool = True
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


# ---------------------------------------------------------------------------
# 7. HITL Exceptions (Section F.7)
# ---------------------------------------------------------------------------
class HITLException(KhaataBaseModel):
    id: str = Field(default_factory=lambda: new_id("exc"))
    transaction_id: str = Field(..., min_length=1)
    policy_id: str = Field(..., min_length=1)
    retailer_id: str = Field(..., min_length=1)
    representative_id: str = Field(..., min_length=1)
    assigned_manager_id: str = Field(..., min_length=1)
    exception_type: str = Field(default="POLICY_VIOLATION", min_length=1, max_length=64)
    proposed_amendment: dict[str, Any] | None = None
    exception_reason: str = Field(..., min_length=1)
    approval_status: ApprovalStatus = ApprovalStatus.PENDING
    manager_comment: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    approved_at: datetime | None = None
    rejected_at: datetime | None = None


# ---------------------------------------------------------------------------
# 8. Audit Events (Section F.8 — BigQuery `khaatavoice_audit.audit_events`)
# ---------------------------------------------------------------------------
class AuditEvent(KhaataBaseModel):
    id: str = Field(default_factory=lambda: new_id("aud"))
    actor_type: ActorType
    actor_id: str = Field(..., min_length=1)
    session_id: str | None = None
    transaction_id: str | None = None
    retailer_id: str | None = None
    event_type: str = Field(..., min_length=1, max_length=120)
    tool_name: str | None = None
    request_metadata: dict[str, Any] = Field(default_factory=dict)
    response_metadata: dict[str, Any] = Field(default_factory=dict)
    result_status: str = Field(..., min_length=1, max_length=64)
    previous_hash: str | None = None
    event_hash: str | None = None
    timestamp: datetime = Field(default_factory=utc_now)


# ---------------------------------------------------------------------------
# 9. Transaction Usage & Cost Records (Section F.9 — BigQuery `transaction_usage_costs`)
# ---------------------------------------------------------------------------
class TransactionUsageCost(KhaataBaseModel):
    id: str = Field(default_factory=lambda: new_id("cst"))
    transaction_id: str = Field(..., min_length=1)
    session_id: str | None = None
    ai_model_identifier: str = Field(..., min_length=1, max_length=128)
    audio_input_seconds: float = Field(default=0.0, ge=0.0)
    audio_output_seconds: float = Field(default=0.0, ge=0.0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    retry_count: int = Field(default=0, ge=0)
    measured_ai_cost_usd: Decimal = Field(default=Decimal("0.000000"), ge=Decimal("0"))
    estimated_ai_cost_usd: Decimal = Field(default=Decimal("0.000000"), ge=Decimal("0"))
    infrastructure_cost_usd: Decimal = Field(default=Decimal("0.000000"), ge=Decimal("0"))
    human_handling_cost_usd: Decimal = Field(default=Decimal("0.000000"), ge=Decimal("0"))
    total_estimated_cost_usd: Decimal = Field(default=Decimal("0.000000"), ge=Decimal("0"))
    currency: str = Field(default="USD", min_length=3, max_length=3)
    pricing_source: str = Field(..., min_length=1, max_length=255)
    measurement_type: MeasurementType = MeasurementType.MIXED
    created_at: datetime = Field(default_factory=utc_now)


# ---------------------------------------------------------------------------
# 10. In-App Notifications (HITL Escalation & Approval Outcomes — F06)
# ---------------------------------------------------------------------------
class Notification(KhaataBaseModel):
    id: str = Field(default_factory=lambda: new_id("ntf"))
    user_id: str = Field(..., min_length=1)
    notification_type: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=200)
    message: str = Field(..., min_length=1, max_length=1000)
    transaction_id: str | None = None
    exception_id: str | None = None
    read: bool = False
    created_at: datetime = Field(default_factory=utc_now)


# ---------------------------------------------------------------------------
# 11. Unit Economics Cost Assumptions (Admin-Configurable per Distributor — F10)
# ---------------------------------------------------------------------------
class CostAssumptions(KhaataBaseModel):
    """Transparent, admin-configurable pricing & operational baseline assumptions.

    AI usage (tokens & audio seconds) is MEASURED directly from Vertex AI Gemini Live;
    infrastructure, HITL review, and manual baseline figures are transparently ESTIMATED
    and editable by a Distributor Administrator.
    """

    distributor_id: str = Field(default="dist_01", min_length=1, max_length=128)
    ai_pricing_source: str = Field(
        default="Vertex AI Gemini 2.5 Flash Live published list pricing (configurable)",
        min_length=1,
        max_length=255,
    )
    # Vertex AI Gemini 2.5 Flash Native Audio published rates (USD per 1M tokens)
    ai_text_input_rate_per_1m_usd: Decimal = Field(default=Decimal("0.50"), ge=Decimal("0"))
    ai_audio_input_rate_per_1m_usd: Decimal = Field(default=Decimal("3.00"), ge=Decimal("0"))
    ai_text_output_rate_per_1m_usd: Decimal = Field(default=Decimal("2.00"), ge=Decimal("0"))
    ai_audio_output_rate_per_1m_usd: Decimal = Field(default=Decimal("12.00"), ge=Decimal("0"))
    ai_audio_tokens_per_second: int = Field(default=25, ge=1, le=200)

    # Estimated per-transaction cloud & ERP infrastructure costs (USD)
    cloud_run_cost_per_txn_usd: Decimal = Field(default=Decimal("0.000400"), ge=Decimal("0"))
    firestore_ops_cost_per_txn_usd: Decimal = Field(default=Decimal("0.000150"), ge=Decimal("0"))
    bigquery_ops_cost_per_txn_usd: Decimal = Field(default=Decimal("0.000050"), ge=Decimal("0"))
    erp_api_overhead_per_txn_usd: Decimal = Field(default=Decimal("0.000100"), ge=Decimal("0"))
    retry_infra_overhead_multiplier: Decimal = Field(default=Decimal("0.15"), ge=Decimal("0"))

    # Estimated human HITL exception handling & failure recovery (USD / minutes)
    manager_hourly_wage_usd: Decimal = Field(default=Decimal("6.00"), ge=Decimal("0"))
    hitl_review_minutes_per_exception: Decimal = Field(default=Decimal("2.00"), ge=Decimal("0"))
    failed_recovery_minutes: Decimal = Field(default=Decimal("3.00"), ge=Decimal("0"))

    # Estimated manual baseline comparison (paper khaata + evening reconciliation)
    manual_processing_minutes_per_txn: Decimal = Field(default=Decimal("4.50"), gt=Decimal("0"))
    automated_processing_minutes_per_txn: Decimal = Field(default=Decimal("0.45"), gt=Decimal("0"))
    manual_staff_hourly_wage_usd: Decimal = Field(default=Decimal("3.00"), ge=Decimal("0"))

    # Monthly fixed platform overhead & INR display conversion
    monthly_fixed_operating_cost_usd: Decimal = Field(default=Decimal("45.00"), ge=Decimal("0"))
    working_days_per_month: int = Field(default=26, ge=1, le=31)
    usd_to_inr_rate: Decimal = Field(default=Decimal("84.00"), gt=Decimal("0"))
    updated_by: str | None = None
    updated_at: datetime = Field(default_factory=utc_now)

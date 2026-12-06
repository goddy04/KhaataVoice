"""Abstract ERPIntegrationAdapter contract isolating financial operations from agent & routes."""

from __future__ import annotations

from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Any

from app.erp.schemas import (
    ERPLedgerSnapshot,
    ERPPostingResult,
    ERPRetailerSummary,
    ERPTransactionRecord,
    ERPTransactionStatus,
)
from app.models.enums import ReturnType


class ERPIntegrationAdapter(ABC):
    """Authoritative ERP/ledger adapter contract required by masterPrompt.md Section C Priority 1."""

    @property
    @abstractmethod
    def integration_mode(self) -> str:
        """Explicit integration mode label (e.g., 'LIVE_ODOO_ERP')."""

    @abstractmethod
    def health_check(self) -> dict[str, Any]:
        """Verify live ERP connectivity without leaking secrets."""

    @abstractmethod
    def list_retailers(
        self,
        *,
        search: str | None = None,
        limit: int = 100,
    ) -> list[ERPRetailerSummary]:
        """Retrieve retailer list from the authoritative ERP."""

    @abstractmethod
    def get_retailer(self, retailer_identifier: str) -> ERPRetailerSummary:
        """Resolve a single retailer by KhaataVoice code (KV-RET-xxx), Odoo ID, or name."""

    @abstractmethod
    def get_retailer_ledger(
        self,
        retailer_identifier: str,
        *,
        history_limit: int = 10,
    ) -> ERPLedgerSnapshot:
        """Retrieve live outstanding balance, credit limit, seed policy, and recent history."""

    @abstractmethod
    def get_retailer_transactions(
        self,
        retailer_identifier: str,
        *,
        limit: int = 25,
    ) -> list[ERPTransactionRecord]:
        """Retrieve combined posted invoices, payments, and returns for a retailer."""

    @abstractmethod
    def post_payment(
        self,
        *,
        retailer_identifier: str,
        amount: Decimal,
        idempotency_key: str,
        currency: str = "INR",
        notes: str | None = None,
    ) -> ERPPostingResult:
        """Idempotently post an inbound retailer cash/payment entry in the ERP."""

    @abstractmethod
    def post_return(
        self,
        *,
        retailer_identifier: str,
        amount: Decimal,
        return_type: ReturnType,
        idempotency_key: str,
        currency: str = "INR",
        notes: str | None = None,
    ) -> ERPPostingResult:
        """Idempotently post a product or damaged-goods return credit note in the ERP."""

    @abstractmethod
    def post_combined_transaction(
        self,
        *,
        retailer_identifier: str,
        cash_amount: Decimal,
        return_amount: Decimal,
        return_type: ReturnType,
        idempotency_key: str,
        currency: str = "INR",
        notes: str | None = None,
    ) -> ERPPostingResult:
        """Idempotently post a combined payment + return transaction in the ERP."""

    @abstractmethod
    def get_transaction_status(self, erp_transaction_id: str) -> ERPTransactionStatus:
        """Retrieve live status of a previously posted ERP transaction."""

    @abstractmethod
    def amend_committed_transaction(
        self,
        *,
        retailer_identifier: str,
        existing_erp_transaction_id: str,
        new_cash_amount: Decimal,
        new_return_amount: Decimal,
        new_return_type: ReturnType,
        idempotency_key: str,
        currency: str = "INR",
        notes: str | None = None,
    ) -> ERPPostingResult:
        """Manager-approved in-place amendment of a committed ERP payment/credit note."""

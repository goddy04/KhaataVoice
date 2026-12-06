"""Production Odoo 19.0 XML-RPC ERPIntegrationAdapter.

Connects to the live deployed Odoo ERP server (`ODOO_URL`, `ODOO_DB`, `ODOO_USERNAME`,
`ODOO_PASSWORD` from environment / Secret Manager — zero hardcoded credentials).

Verified Odoo 19.0 schema conventions:
- Retailers: `res.partner` with `customer_rank > 0` or `ref` like `KV-RET-%`
- Live ledger: `credit` (receivable), `credit_limit`, `use_partner_credit_limit`, `trust`, `active`
- Payments: `account.payment` (`payment_type='inbound'`, `partner_type='customer'`, `memo=<idem_tag>`)
- Returns: `account.move` (`move_type='out_refund'`, `ref=<idem_tag>`, `Sales` journal, income account)
"""

from __future__ import annotations

import http.client
import logging
import threading
import xmlrpc.client
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.core.exceptions import EntityNotFoundError, ERPIntegrationError
from app.erp.interfaces import ERPIntegrationAdapter
from app.erp.schemas import (
    ERPLedgerSnapshot,
    ERPPostingResult,
    ERPProduct,
    ERPRetailerSummary,
    ERPSeedPolicy,
    ERPTransactionRecord,
    ERPTransactionStatus,
)
from app.models.enums import AccountStatus, ReturnType

logger = logging.getLogger(__name__)


def _to_decimal(value: Any) -> Decimal:
    if value is None or value is False:
        return Decimal("0.00")
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _clean_opt_str(value: Any) -> str | None:
    if value is None or value is False:
        return None
    text = str(value).strip()
    return text or None


class _TimeoutTransport(xmlrpc.client.Transport):
    """XML-RPC HTTP transport with explicit socket timeout."""

    def __init__(self, timeout: int = 15) -> None:
        super().__init__()
        self._timeout = timeout

    def make_connection(self, host):
        return http.client.HTTPConnection(host, timeout=self._timeout)


class _TimeoutSafeTransport(xmlrpc.client.SafeTransport):
    """XML-RPC HTTPS transport with explicit socket timeout."""

    def __init__(self, timeout: int = 15) -> None:
        super().__init__()
        self._timeout = timeout

    def make_connection(self, host):
        return http.client.HTTPSConnection(host, timeout=self._timeout)


class OdooERPAdapter(ERPIntegrationAdapter):
    """Live Odoo 19.0 ERP integration adapter over XML-RPC."""

    PARTNER_FIELDS = [
        "id",
        "name",
        "ref",
        "email",
        "phone",
        "credit",
        "debit",
        "credit_limit",
        "use_partner_credit_limit",
        "active",
        "customer_rank",
        "trust",
        "currency_id",
    ]

    def __init__(
        self,
        *,
        url: str,
        db: str,
        username: str,
        password: str,
        timeout_seconds: int = 15,
        common_proxy: Any | None = None,
        object_proxy: Any | None = None,
    ) -> None:
        self._url = url.rstrip("/")
        self._db = db
        self._username = username
        self._password = password
        self._timeout = timeout_seconds
        self._lock = threading.RLock()
        self._uid: int | None = None

        transport = (
            _TimeoutSafeTransport(timeout_seconds)
            if self._url.startswith("https://")
            else _TimeoutTransport(timeout_seconds)
        )
        self._common = common_proxy or xmlrpc.client.ServerProxy(
            f"{self._url}/xmlrpc/2/common",
            transport=transport,
            allow_none=True,
        )
        self._models = object_proxy or xmlrpc.client.ServerProxy(
            f"{self._url}/xmlrpc/2/object",
            transport=transport,
            allow_none=True,
        )

    @property
    def integration_mode(self) -> str:
        return "LIVE_ODOO_ERP"

    def _authenticate(self) -> int:
        with self._lock:
            if self._uid is not None:
                return self._uid
            try:
                uid = self._common.authenticate(self._db, self._username, self._password, {})
            except Exception as exc:
                logger.error("Odoo XML-RPC authentication error: %s", exc)
                raise ERPIntegrationError(f"Odoo authentication failed: {exc}") from exc
            if not uid:
                raise ERPIntegrationError("Odoo authentication rejected configured credentials")
            self._uid = int(uid)
            return self._uid

    # Odoo 19.0 XML-RPC uses OdooMarshaller(allow_none=False); void model actions commit
    # cleanly on the server and return Python None, triggering a marshaling Fault.
    _VOID_XMLRPC_METHODS = frozenset(
        {
            "action_draft",
            "action_cancel",
            "action_post",
            "action_confirm",
            "button_draft",
            "button_cancel",
            "button_validate",
            "create_invoices",
        }
    )

    def _execute(
        self,
        model: str,
        method: str,
        args: list[Any],
        kwargs: dict[str, Any] | None = None,
    ) -> Any:
        uid = self._authenticate()
        try:
            return self._models.execute_kw(
                self._db,
                uid,
                self._password,
                model,
                method,
                args,
                kwargs or {},
            )
        except xmlrpc.client.Fault as exc:
            if method in self._VOID_XMLRPC_METHODS and "cannot marshal None" in str(exc):
                logger.info(
                    "Odoo XML-RPC void action returned None (operation executed on server)",
                    extra={"context": {"model": model, "method": method}},
                )
                return None
            logger.error(
                "Odoo execute_kw failed",
                extra={"context": {"model": model, "method": method, "error": str(exc)}},
            )
            raise ERPIntegrationError(f"Odoo operation {model}.{method} failed: {exc}") from exc
        except Exception as exc:
            logger.error(
                "Odoo execute_kw failed",
                extra={"context": {"model": model, "method": method, "error": str(exc)}},
            )
            raise ERPIntegrationError(f"Odoo operation {model}.{method} failed: {exc}") from exc

    @staticmethod
    def _derive_account_status(
        partner: dict[str, Any],
        *,
        uninvoiced_total: Decimal = Decimal("0.00"),
    ) -> AccountStatus:
        if not partner.get("active", True):
            return AccountStatus.INACTIVE
        trust = str(partner.get("trust") or "normal").lower()
        if trust == "bad":
            return AccountStatus.RESTRICTED
        raw_credit = _to_decimal(partner.get("credit"))
        effective_exposure = max(Decimal("0.00"), raw_credit + uninvoiced_total)
        limit = _to_decimal(partner.get("credit_limit"))
        use_limit = bool(partner.get("use_partner_credit_limit", False))
        if use_limit and limit > Decimal("0") and effective_exposure > limit:
            return AccountStatus.CREDIT_HOLD
        return AccountStatus.ACTIVE

    @classmethod
    def _parse_currency(cls, raw_currency: Any) -> str:
        if isinstance(raw_currency, (list, tuple)) and len(raw_currency) >= 2:
            return str(raw_currency[1]).upper()
        return "INR"

    def _partner_to_summary(
        self,
        partner: dict[str, Any],
        *,
        uninvoiced_total: Decimal = Decimal("0.00"),
    ) -> ERPRetailerSummary:
        partner_id = int(partner["id"])
        code = _clean_opt_str(partner.get("ref")) or f"odoo_{partner_id}"
        raw_credit = _to_decimal(partner.get("credit"))
        outstanding = max(Decimal("0.00"), raw_credit)
        advance_credit = max(Decimal("0.00"), -raw_credit)
        effective_exposure = max(Decimal("0.00"), raw_credit + uninvoiced_total)
        credit_limit = max(Decimal("0.00"), _to_decimal(partner.get("credit_limit")))
        available = max(Decimal("0.00"), credit_limit - effective_exposure) if credit_limit > Decimal("0") else Decimal("0.00")
        overage = max(Decimal("0.00"), effective_exposure - credit_limit) if credit_limit > Decimal("0") else Decimal("0.00")

        return ERPRetailerSummary(
            id=code,
            external_erp_id=str(partner_id),
            odoo_partner_id=partner_id,
            name=str(partner["name"]),
            email=_clean_opt_str(partner.get("email")),
            phone=_clean_opt_str(partner.get("phone")),
            outstanding_balance=outstanding,
            advance_credit=advance_credit,
            uninvoiced_orders_total=uninvoiced_total,
            credit_limit=credit_limit,
            available_credit=available,
            credit_overage=overage,
            account_status=self._derive_account_status(partner, uninvoiced_total=uninvoiced_total),
            currency=self._parse_currency(partner.get("currency_id")),
            integration_mode=self.integration_mode,
        )

    def _resolve_partner_raw(self, retailer_identifier: str) -> dict[str, Any]:
        ident = retailer_identifier.strip()
        if not ident:
            raise EntityNotFoundError("Retailer", retailer_identifier)

        # 1. Exact ref code (e.g., KV-RET-001)
        rows = self._execute(
            "res.partner",
            "search_read",
            [[["ref", "=", ident]]],
            {"fields": self.PARTNER_FIELDS, "limit": 1},
        )
        if rows:
            return rows[0]

        # 2. Numeric Odoo partner ID (or 'odoo_<id>')
        numeric_str = ident[5:] if ident.startswith("odoo_") else ident
        if numeric_str.isdigit():
            rows = self._execute(
                "res.partner",
                "search_read",
                [[["id", "=", int(numeric_str)]]],
                {"fields": self.PARTNER_FIELDS, "limit": 1},
            )
            if rows:
                return rows[0]

        # 3. Case-insensitive name match among customers
        rows = self._execute(
            "res.partner",
            "search_read",
            [[["name", "ilike", ident], ["customer_rank", ">", 0]]],
            {"fields": self.PARTNER_FIELDS, "limit": 1},
        )
        if rows:
            return rows[0]

        raise EntityNotFoundError("Retailer", retailer_identifier)

    # ------------------------------------------------------------- Health Check
    def health_check(self) -> dict[str, Any]:
        try:
            ver = self._common.version()
            uid = self._authenticate()
            return {
                "status": "healthy",
                "provider": "ODOO",
                "integration_mode": self.integration_mode,
                "server_version": ver.get("server_version") if isinstance(ver, dict) else str(ver),
                "database": self._db,
                "authenticated_uid": uid,
            }
        except Exception as exc:
            logger.warning("Odoo ERP health check failed: %s", exc)
            return {
                "status": "degraded",
                "provider": "ODOO",
                "integration_mode": self.integration_mode,
                "database": self._db,
                "error": str(exc),
            }

    # --------------------------------------------------------- Retailer Lookup
    def _fetch_uninvoiced_sales_totals_by_partner(self, partner_ids: list[int]) -> dict[int, Decimal]:
        """Batch-sum uninvoiced confirmed sales orders per Odoo partner so list & detail views match."""
        if not partner_ids:
            return {}
        totals: dict[int, Decimal] = {}
        try:
            rows = self._execute(
                "sale.order",
                "search_read",
                [
                    [
                        ["partner_id", "in", partner_ids],
                        ["state", "=", "sale"],
                        ["invoice_status", "=", "to invoice"],
                    ]
                ],
                {"fields": ["partner_id", "amount_total"], "limit": 500},
            )
            for r in rows:
                p_raw = r.get("partner_id")
                pid = int(p_raw[0]) if isinstance(p_raw, (list, tuple)) and p_raw else int(p_raw or 0)
                if pid:
                    totals[pid] = (totals.get(pid, Decimal("0.00")) + _to_decimal(r.get("amount_total"))).quantize(
                        Decimal("0.01")
                    )
        except Exception as exc:
            logger.debug("Non-fatal batch uninvoiced sale.order fetch skipped: %s", exc)
        return totals

    def list_retailers(
        self,
        *,
        search: str | None = None,
        limit: int = 100,
    ) -> list[ERPRetailerSummary]:
        domain: list[Any] = ["|", ["customer_rank", ">", 0], ["ref", "=like", "KV-RET-%"]]
        if search and search.strip():
            term = search.strip()
            domain = ["&", "|", ["customer_rank", ">", 0], ["ref", "=like", "KV-RET-%"], "|", ["name", "ilike", term], ["ref", "ilike", term]]

        rows = self._execute(
            "res.partner",
            "search_read",
            [domain],
            {"fields": self.PARTNER_FIELDS, "limit": limit, "order": "ref asc, name asc"},
        )
        uninvoiced_map = self._fetch_uninvoiced_sales_totals_by_partner([int(r["id"]) for r in rows])
        return [
            self._partner_to_summary(row, uninvoiced_total=uninvoiced_map.get(int(row["id"]), Decimal("0.00")))
            for row in rows
        ]

    def get_retailer(self, retailer_identifier: str) -> ERPRetailerSummary:
        raw = self._resolve_partner_raw(retailer_identifier)
        uninvoiced_total = self._fetch_partner_uninvoiced_sales_total(int(raw["id"]))
        return self._partner_to_summary(raw, uninvoiced_total=uninvoiced_total)

    # --------------------------------------------------------- Ledger & History
    def _fetch_partner_moves(
        self,
        odoo_partner_id: int,
        retailer_code: str,
        *,
        limit: int = 25,
    ) -> list[ERPTransactionRecord]:
        moves = self._execute(
            "account.move",
            "search_read",
            [
                [
                    ["partner_id", "=", odoo_partner_id],
                    ["move_type", "in", ["out_invoice", "out_refund"]],
                    ["state", "=", "posted"],
                ]
            ],
            {
                "fields": [
                    "id",
                    "name",
                    "move_type",
                    "amount_total",
                    "amount_residual",
                    "currency_id",
                    "state",
                    "invoice_date",
                    "date",
                    "ref",
                ],
                "limit": limit,
                "order": "date desc, id desc",
            },
        )
        records: list[ERPTransactionRecord] = []
        for mv in moves:
            record_type = "CREDIT_NOTE" if mv.get("move_type") == "out_refund" else "INVOICE"
            prefix = "RET" if record_type == "CREDIT_NOTE" else "INV"
            records.append(
                ERPTransactionRecord(
                    erp_transaction_id=f"{prefix}:{mv['id']}",
                    erp_document_number=str(mv.get("name") or mv["id"]),
                    record_type=record_type,
                    amount=_to_decimal(mv.get("amount_total")),
                    residual_amount=_to_decimal(mv.get("amount_residual")),
                    currency=self._parse_currency(mv.get("currency_id")),
                    state=str(mv.get("state") or "posted"),
                    date=_clean_opt_str(mv.get("invoice_date")) or _clean_opt_str(mv.get("date")),
                    reference=_clean_opt_str(mv.get("ref")),
                    partner_id=retailer_code,
                )
            )
        return records

    def _fetch_partner_payments(
        self,
        odoo_partner_id: int,
        retailer_code: str,
        *,
        limit: int = 25,
    ) -> list[ERPTransactionRecord]:
        payments = self._execute(
            "account.payment",
            "search_read",
            [
                [
                    ["partner_id", "=", odoo_partner_id],
                    ["payment_type", "=", "inbound"],
                    ["state", "not in", ["draft", "canceled", "cancel"]],
                ]
            ],
            {
                "fields": [
                    "id",
                    "name",
                    "amount",
                    "currency_id",
                    "state",
                    "date",
                    "memo",
                ],
                "limit": limit,
                "order": "date desc, id desc",
            },
        )
        return [
            ERPTransactionRecord(
                erp_transaction_id=f"PAY:{pay['id']}",
                erp_document_number=str(pay.get("name") or pay["id"]),
                record_type="PAYMENT",
                amount=_to_decimal(pay.get("amount")),
                residual_amount=Decimal("0.00"),
                currency=self._parse_currency(pay.get("currency_id")),
                state=str(pay.get("state") or "posted"),
                date=_clean_opt_str(pay.get("date")),
                reference=_clean_opt_str(pay.get("memo")),
                partner_id=retailer_code,
            )
            for pay in payments
        ]

    def _fetch_partner_sales_orders(
        self,
        odoo_partner_id: int,
        retailer_code: str,
        *,
        limit: int = 25,
    ) -> list[ERPTransactionRecord]:
        try:
            orders = self._execute(
                "sale.order",
                "search_read",
                [
                    [
                        ["partner_id", "=", odoo_partner_id],
                        ["state", "not in", ["cancel"]],
                    ]
                ],
                {
                    "fields": [
                        "id",
                        "name",
                        "amount_total",
                        "currency_id",
                        "state",
                        "date_order",
                        "client_order_ref",
                    ],
                    "limit": limit,
                    "order": "date_order desc, id desc",
                },
            )
        except Exception as exc:
            logger.debug("Non-fatal sale.order fetch skipped for partner %s: %s", odoo_partner_id, exc)
            return []
        return [
            ERPTransactionRecord(
                erp_transaction_id=f"SO:{ord_row['id']}",
                erp_document_number=str(ord_row.get("name") or ord_row["id"]),
                record_type="SALES_ORDER",
                amount=_to_decimal(ord_row.get("amount_total")),
                residual_amount=None,
                currency=self._parse_currency(ord_row.get("currency_id")),
                state=str(ord_row.get("state") or "sale"),
                date=_clean_opt_str(ord_row.get("date_order")),
                reference=_clean_opt_str(ord_row.get("client_order_ref")),
                partner_id=retailer_code,
            )
            for ord_row in orders
        ]

    def get_retailer_transactions(
        self,
        retailer_identifier: str,
        *,
        limit: int = 25,
    ) -> list[ERPTransactionRecord]:
        raw = self._resolve_partner_raw(retailer_identifier)
        summary = self._partner_to_summary(raw)
        moves = self._fetch_partner_moves(summary.odoo_partner_id, summary.id, limit=limit)
        payments = self._fetch_partner_payments(summary.odoo_partner_id, summary.id, limit=limit)
        orders = self._fetch_partner_sales_orders(summary.odoo_partner_id, summary.id, limit=limit)
        combined = moves + payments + orders
        combined.sort(key=lambda r: (r.date or "", r.erp_transaction_id), reverse=True)
        return combined[:limit]

    def _fetch_partner_uninvoiced_sales_total(self, odoo_partner_id: int) -> Decimal:
        """Sum confirmed Odoo sales orders still awaiting invoicing so credit exposure is never understated."""
        try:
            rows = self._execute(
                "sale.order",
                "search_read",
                [
                    [
                        ["partner_id", "=", odoo_partner_id],
                        ["state", "=", "sale"],
                        ["invoice_status", "=", "to invoice"],
                    ]
                ],
                {"fields": ["amount_total"], "limit": 100},
            )
            return sum((_to_decimal(r.get("amount_total")) for r in rows), Decimal("0.00")).quantize(
                Decimal("0.01")
            )
        except Exception as exc:
            logger.debug("Non-fatal uninvoiced sale.order sum skipped for partner %s: %s", odoo_partner_id, exc)
            return Decimal("0.00")

    def get_retailer_ledger(
        self,
        retailer_identifier: str,
        *,
        history_limit: int = 10,
    ) -> ERPLedgerSnapshot:
        raw = self._resolve_partner_raw(retailer_identifier)
        uninvoiced_total = self._fetch_partner_uninvoiced_sales_total(int(raw["id"]))
        summary = self._partner_to_summary(raw, uninvoiced_total=uninvoiced_total)
        moves = self._fetch_partner_moves(summary.odoo_partner_id, summary.id, limit=history_limit)
        payments = self._fetch_partner_payments(summary.odoo_partner_id, summary.id, limit=history_limit)
        orders = self._fetch_partner_sales_orders(summary.odoo_partner_id, summary.id, limit=history_limit)

        invoices = [m for m in moves if m.record_type == "INVOICE"]
        returns = [m for m in moves if m.record_type == "CREDIT_NOTE"]
        combined = sorted(
            moves + payments + orders,
            key=lambda r: (r.date or "", r.erp_transaction_id),
            reverse=True,
        )[:history_limit]

        effective_exposure = max(Decimal("0.00"), _to_decimal(raw.get("credit")) + uninvoiced_total)
        utilization = (
            round(float((effective_exposure / summary.credit_limit) * Decimal("100")), 2)
            if summary.credit_limit > Decimal("0")
            else 0.0
        )

        seed_policy = ERPSeedPolicy(
            use_partner_credit_limit=bool(raw.get("use_partner_credit_limit", False)),
            credit_limit=summary.credit_limit,
            trust_level=str(raw.get("trust") or "normal"),
            source="ODOO_LIVE",
        )

        return ERPLedgerSnapshot(
            retailer=summary,
            outstanding_balance=summary.outstanding_balance,
            advance_credit=summary.advance_credit,
            uninvoiced_orders_total=uninvoiced_total,
            credit_limit=summary.credit_limit,
            available_credit=summary.available_credit,
            credit_overage=summary.credit_overage,
            credit_utilization_pct=utilization,
            account_status=summary.account_status,
            currency=summary.currency,
            seed_policy=seed_policy,
            recent_invoices=invoices,
            recent_payments=payments,
            recent_returns=returns,
            recent_transactions=combined,
            integration_mode=self.integration_mode,
        )

    # ----------------------------------------------------- Journal Resolution
    def _resolve_payment_journal_and_method(self) -> tuple[int, int | None]:
        """Prefer a `cash` journal if available, falling back to `bank` journal."""
        journals = self._execute(
            "account.journal",
            "search_read",
            [[["type", "in", ["cash", "bank"]]]],
            {"fields": ["id", "name", "type"], "limit": 10},
        )
        if not journals:
            raise ERPIntegrationError("No cash or bank journal configured in Odoo")
        journals.sort(key=lambda j: 0 if j.get("type") == "cash" else 1)
        journal_id = int(journals[0]["id"])

        methods = self._execute(
            "account.payment.method.line",
            "search_read",
            [[["journal_id", "=", journal_id], ["payment_type", "=", "inbound"]]],
            {"fields": ["id", "name"], "limit": 1},
        )
        method_line_id = int(methods[0]["id"]) if methods else None
        return journal_id, method_line_id

    def _resolve_sale_journal_and_income_account(self) -> tuple[int, int]:
        journals = self._execute(
            "account.journal",
            "search_read",
            [[["type", "=", "sale"]]],
            {"fields": ["id", "name"], "limit": 1},
        )
        if not journals:
            raise ERPIntegrationError("No sales journal configured in Odoo")
        journal_id = int(journals[0]["id"])

        accounts = self._execute(
            "account.account",
            "search_read",
            [[["account_type", "=", "income"]]],
            {"fields": ["id", "code", "name"], "limit": 1, "order": "code asc"},
        )
        if not accounts:
            raise ERPIntegrationError("No income account configured in Odoo for credit notes")
        return journal_id, int(accounts[0]["id"])

    @staticmethod
    def _build_odoo_memo(idempotency_key: str, notes: str | None = None) -> str:
        """Build an Odoo Memo / Ref with the human-readable reason first, followed by the KV idempotency tag."""
        tag = f"KV:{idempotency_key}"
        clean = " ".join((notes or "").split()).strip()
        if not clean:
            return tag
        return f"{clean[:180]} | {tag}"

    def _post_chatter_note(self, model: str, record_id: int, body: str | None) -> None:
        """Best-effort chatter log on an Odoo record (never fails the core ERP transaction)."""
        if not body:
            return
        try:
            self._execute(
                model,
                "message_post",
                [[record_id]],
                {"body": body, "message_type": "comment", "subtype_xmlid": "mail.mt_note"},
            )
        except Exception as exc:
            logger.debug("Non-fatal Odoo chatter log skipped for %s:%s: %s", model, record_id, exc)

    # ------------------------------------------------- Idempotent Posting APIs
    def post_payment(
        self,
        *,
        retailer_identifier: str,
        amount: Decimal,
        idempotency_key: str,
        currency: str = "INR",
        notes: str | None = None,
    ) -> ERPPostingResult:
        if amount <= Decimal("0"):
            raise ERPIntegrationError("Payment amount must be greater than zero")

        raw_partner = self._resolve_partner_raw(retailer_identifier)
        partner_id = int(raw_partner["id"])
        idem_tag = f"KV:{idempotency_key}"
        memo_text = self._build_odoo_memo(idempotency_key, notes)

        # Idempotency check in Odoo before creating a new payment (matches KV:<key> anywhere in memo)
        existing = self._execute(
            "account.payment",
            "search_read",
            [[["memo", "=like", f"%{idem_tag}%"], ["state", "not in", ["canceled", "cancel"]]]],
            {"fields": ["id", "name", "state", "amount"], "limit": 1},
        )
        if existing:
            rec = existing[0]
            updated = self.get_retailer(str(partner_id))
            return ERPPostingResult(
                success=True,
                erp_transaction_id=f"PAY:{rec['id']}",
                erp_document_number=str(rec.get("name") or rec["id"]),
                payment_erp_id=f"PAY:{rec['id']}",
                payment_document_number=str(rec.get("name") or rec["id"]),
                idempotency_key=idempotency_key,
                duplicate_prevented=True,
                status=str(rec.get("state") or "posted"),
                integration_mode=self.integration_mode,
                updated_outstanding_balance=updated.outstanding_balance,
                message="Existing Odoo payment returned via idempotency guard",
            )

        journal_id, method_line_id = self._resolve_payment_journal_and_method()
        vals: dict[str, Any] = {
            "partner_id": partner_id,
            "partner_type": "customer",
            "payment_type": "inbound",
            "amount": float(amount),
            "journal_id": journal_id,
            "memo": memo_text,
        }
        if method_line_id is not None:
            vals["payment_method_line_id"] = method_line_id

        payment_id = int(self._execute("account.payment", "create", [vals]))
        self._execute("account.payment", "action_post", [[payment_id]])

        posted = self._execute(
            "account.payment",
            "read",
            [[payment_id]],
            {"fields": ["id", "name", "state", "amount"]},
        )[0]
        updated = self.get_retailer(str(partner_id))

        return ERPPostingResult(
            success=True,
            erp_transaction_id=f"PAY:{payment_id}",
            erp_document_number=str(posted.get("name") or payment_id),
            payment_erp_id=f"PAY:{payment_id}",
            payment_document_number=str(posted.get("name") or payment_id),
            idempotency_key=idempotency_key,
            duplicate_prevented=False,
            status=str(posted.get("state") or "posted"),
            integration_mode=self.integration_mode,
            updated_outstanding_balance=updated.outstanding_balance,
            message=notes or "Cash payment posted to live Odoo ERP",
        )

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
        if amount <= Decimal("0"):
            raise ERPIntegrationError("Return amount must be greater than zero")

        raw_partner = self._resolve_partner_raw(retailer_identifier)
        partner_id = int(raw_partner["id"])
        idem_tag = f"KV:{idempotency_key}"
        ref_text = self._build_odoo_memo(idempotency_key, notes)

        # Idempotency check in Odoo before creating a new credit note (matches KV:<key> anywhere in ref)
        existing = self._execute(
            "account.move",
            "search_read",
            [
                [
                    ["ref", "=like", f"%{idem_tag}%"],
                    ["move_type", "=", "out_refund"],
                    ["state", "not in", ["cancel"]],
                ]
            ],
            {"fields": ["id", "name", "state", "amount_total"], "limit": 1},
        )
        if existing:
            rec = existing[0]
            updated = self.get_retailer(str(partner_id))
            return ERPPostingResult(
                success=True,
                erp_transaction_id=f"RET:{rec['id']}",
                erp_document_number=str(rec.get("name") or rec["id"]),
                return_erp_id=f"RET:{rec['id']}",
                return_document_number=str(rec.get("name") or rec["id"]),
                idempotency_key=idempotency_key,
                duplicate_prevented=True,
                status=str(rec.get("state") or "posted"),
                integration_mode=self.integration_mode,
                updated_outstanding_balance=updated.outstanding_balance,
                message="Existing Odoo credit note returned via idempotency guard",
            )

        journal_id, income_account_id = self._resolve_sale_journal_and_income_account()
        label = (
            "Damaged Goods Return"
            if return_type == ReturnType.DAMAGED_GOODS
            else "Product Return"
        )
        line_name = f"KhaataVoice {label}" + (f" — {notes}" if notes else "")
        move_vals: dict[str, Any] = {
            "move_type": "out_refund",
            "partner_id": partner_id,
            "journal_id": journal_id,
            "ref": ref_text,
            "invoice_line_ids": [
                (
                    0,
                    0,
                    {
                        "name": line_name,
                        "account_id": income_account_id,
                        "quantity": 1.0,
                        "price_unit": float(amount),
                        "tax_ids": [(6, 0, [])],
                    },
                )
            ],
        }
        move_id = int(self._execute("account.move", "create", [move_vals]))
        self._execute("account.move", "action_post", [[move_id]])

        posted = self._execute(
            "account.move",
            "read",
            [[move_id]],
            {"fields": ["id", "name", "state", "amount_total"]},
        )[0]
        updated = self.get_retailer(str(partner_id))

        return ERPPostingResult(
            success=True,
            erp_transaction_id=f"RET:{move_id}",
            erp_document_number=str(posted.get("name") or move_id),
            return_erp_id=f"RET:{move_id}",
            return_document_number=str(posted.get("name") or move_id),
            idempotency_key=idempotency_key,
            duplicate_prevented=False,
            status=str(posted.get("state") or "posted"),
            integration_mode=self.integration_mode,
            updated_outstanding_balance=updated.outstanding_balance,
            message=f"{label} credit note posted to live Odoo ERP",
        )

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
        pay_res: ERPPostingResult | None = None
        ret_res: ERPPostingResult | None = None

        if cash_amount > Decimal("0"):
            pay_res = self.post_payment(
                retailer_identifier=retailer_identifier,
                amount=cash_amount,
                idempotency_key=f"{idempotency_key}:PAY",
                currency=currency,
                notes=notes,
            )

        if return_amount > Decimal("0"):
            ret_res = self.post_return(
                retailer_identifier=retailer_identifier,
                amount=return_amount,
                return_type=return_type,
                idempotency_key=f"{idempotency_key}:RET",
                currency=currency,
                notes=notes,
            )

        if pay_res and ret_res:
            return ERPPostingResult(
                success=True,
                erp_transaction_id=f"COMB:{pay_res.erp_transaction_id}+{ret_res.erp_transaction_id}",
                erp_document_number=f"{pay_res.erp_document_number} + {ret_res.erp_document_number}",
                payment_erp_id=pay_res.erp_transaction_id,
                payment_document_number=pay_res.erp_document_number,
                return_erp_id=ret_res.erp_transaction_id,
                return_document_number=ret_res.erp_document_number,
                idempotency_key=idempotency_key,
                duplicate_prevented=pay_res.duplicate_prevented and ret_res.duplicate_prevented,
                status="posted",
                integration_mode=self.integration_mode,
                updated_outstanding_balance=ret_res.updated_outstanding_balance,
                message="Combined cash payment and return credit note posted to live Odoo ERP",
            )
        if pay_res:
            return pay_res
        if ret_res:
            return ret_res
        raise ERPIntegrationError("Combined transaction requires cash_amount > 0 or return_amount > 0")

    def get_transaction_status(self, erp_transaction_id: str) -> ERPTransactionStatus:
        ref = erp_transaction_id.strip()
        if ref.startswith("COMB:"):
            parts = ref[5:].split("+")
            statuses = [self.get_transaction_status(p) for p in parts if p]
            total = sum((s.amount for s in statuses), Decimal("0.00"))
            docs = " + ".join(s.erp_document_number for s in statuses)
            state = "posted" if all(s.state in ("posted", "in_process", "paid") for s in statuses) else statuses[0].state
            return ERPTransactionStatus(
                erp_transaction_id=ref,
                erp_document_number=docs,
                record_type="COMBINED",
                state=state,
                amount=total,
                currency=statuses[0].currency if statuses else "INR",
                reference=None,
                integration_mode=self.integration_mode,
            )

        if ref.startswith("PAY:"):
            pay_id = int(ref.split(":", 1)[1])
            rows = self._execute(
                "account.payment",
                "read",
                [[pay_id]],
                {"fields": ["id", "name", "state", "amount", "currency_id", "memo"]},
            )
            if not rows:
                raise EntityNotFoundError("ERPPayment", ref)
            r = rows[0]
            return ERPTransactionStatus(
                erp_transaction_id=ref,
                erp_document_number=str(r.get("name") or pay_id),
                record_type="PAYMENT",
                state=str(r.get("state") or "unknown"),
                amount=_to_decimal(r.get("amount")),
                currency=self._parse_currency(r.get("currency_id")),
                reference=_clean_opt_str(r.get("memo")),
                integration_mode=self.integration_mode,
            )

        if ref.startswith(("RET:", "INV:")):
            prefix, raw_id = ref.split(":", 1)
            move_id = int(raw_id)
            rows = self._execute(
                "account.move",
                "read",
                [[move_id]],
                {"fields": ["id", "name", "state", "amount_total", "currency_id", "ref"]},
            )
            if not rows:
                raise EntityNotFoundError("ERPMove", ref)
            r = rows[0]
            return ERPTransactionStatus(
                erp_transaction_id=ref,
                erp_document_number=str(r.get("name") or move_id),
                record_type="CREDIT_NOTE" if prefix == "RET" else "INVOICE",
                state=str(r.get("state") or "unknown"),
                amount=_to_decimal(r.get("amount_total")),
                currency=self._parse_currency(r.get("currency_id")),
                reference=_clean_opt_str(r.get("ref")),
                integration_mode=self.integration_mode,
            )

        if ref.startswith("SO:"):
            so_id = int(ref.split(":", 1)[1])
            rows = self._execute(
                "sale.order",
                "read",
                [[so_id]],
                {"fields": ["id", "name", "state", "amount_total", "currency_id", "client_order_ref"]},
            )
            if not rows:
                raise EntityNotFoundError("ERPSalesOrder", ref)
            r = rows[0]
            return ERPTransactionStatus(
                erp_transaction_id=ref,
                erp_document_number=str(r.get("name") or so_id),
                record_type="SALES_ORDER",
                state=str(r.get("state") or "sale"),
                amount=_to_decimal(r.get("amount_total")),
                currency=self._parse_currency(r.get("currency_id")),
                reference=_clean_opt_str(r.get("client_order_ref")),
                integration_mode=self.integration_mode,
            )

        raise EntityNotFoundError("ERPTransaction", erp_transaction_id)

    # ---------------------------------------------- Product Catalog & Sales Orders
    @staticmethod
    def _product_to_schema(raw: dict[str, Any]) -> ERPProduct:
        uom_raw = raw.get("uom_id")
        uom = str(uom_raw[1]) if isinstance(uom_raw, (list, tuple)) and len(uom_raw) >= 2 else "Units"
        return ERPProduct(
            id=int(raw["id"]),
            sku=_clean_opt_str(raw.get("default_code")),
            name=str(raw.get("name") or f"Product #{raw['id']}"),
            unit_price=_to_decimal(raw.get("list_price")),
            uom=uom,
            qty_available=_to_decimal(raw.get("qty_available")),
            currency="INR",
        )

    def list_products(
        self,
        *,
        search: str | None = None,
        limit: int = 50,
    ) -> list[ERPProduct]:
        domain: list[Any] = [["sale_ok", "=", True], ["active", "=", True]]
        if search and search.strip():
            term = search.strip()
            domain.extend(["|", ["name", "ilike", term], ["default_code", "ilike", term]])
        rows = self._execute(
            "product.product",
            "search_read",
            [domain],
            {
                "fields": ["id", "name", "default_code", "list_price", "uom_id", "qty_available"],
                "limit": limit,
                "order": "default_code asc, name asc",
            },
        )
        return [self._product_to_schema(r) for r in rows]

    def resolve_product(self, product_identifier: str | int) -> ERPProduct:
        fields = ["id", "name", "default_code", "list_price", "uom_id", "qty_available"]
        if isinstance(product_identifier, int) or (
            isinstance(product_identifier, str) and product_identifier.strip().isdigit()
        ):
            pid = int(product_identifier)
            rows = self._execute(
                "product.product",
                "search_read",
                [[["id", "=", pid], ["active", "=", True]]],
                {"fields": fields, "limit": 1},
            )
            if rows:
                return self._product_to_schema(rows[0])

        term = str(product_identifier).strip()
        if not term:
            raise EntityNotFoundError("Product", str(product_identifier))

        # 1. Exact SKU (default_code)
        rows = self._execute(
            "product.product",
            "search_read",
            [[["default_code", "=ilike", term], ["active", "=", True]]],
            {"fields": fields, "limit": 1},
        )
        if rows:
            return self._product_to_schema(rows[0])

        # 2. Substring name match
        rows = self._execute(
            "product.product",
            "search_read",
            [[["name", "ilike", term], ["sale_ok", "=", True], ["active", "=", True]]],
            {"fields": fields, "limit": 5},
        )
        if rows:
            # Prefer exact case-insensitive name match if present
            exact = [r for r in rows if str(r.get("name") or "").strip().lower() == term.lower()]
            return self._product_to_schema(exact[0] if exact else rows[0])

        raise EntityNotFoundError("Product", term)

    def post_sales_order(
        self,
        *,
        retailer_identifier: str,
        order_items: list[dict[str, Any]],
        idempotency_key: str,
        currency: str = "INR",
        notes: str | None = None,
    ) -> ERPPostingResult:
        if not order_items:
            raise ERPIntegrationError("Sales order requires at least one product line item")

        raw_partner = self._resolve_partner_raw(retailer_identifier)
        partner_id = int(raw_partner["id"])
        idem_tag = f"KV:{idempotency_key}"
        client_ref = self._build_odoo_memo(idempotency_key, notes)

        # Idempotency guard in Odoo sale.order
        existing = self._execute(
            "sale.order",
            "search_read",
            [[["client_order_ref", "=like", f"%{idem_tag}%"], ["state", "not in", ["cancel"]]]],
            {"fields": ["id", "name", "state", "amount_total"], "limit": 1},
        )
        if existing:
            rec = existing[0]
            updated = self.get_retailer(str(partner_id))
            return ERPPostingResult(
                success=True,
                erp_transaction_id=f"SO:{rec['id']}",
                erp_document_number=str(rec.get("name") or rec["id"]),
                idempotency_key=idempotency_key,
                duplicate_prevented=True,
                status=str(rec.get("state") or "sale"),
                integration_mode=self.integration_mode,
                updated_outstanding_balance=updated.outstanding_balance,
                message="Existing Odoo sales order returned via idempotency guard",
            )

        line_cmds = [
            (
                0,
                0,
                {
                    "product_id": int(item["product_id"]),
                    "name": str(item.get("product_name") or f"Product #{item['product_id']}"),
                    "product_uom_qty": float(item["quantity"]),
                    "price_unit": float(item["unit_price"]),
                    "tax_ids": [(6, 0, [])],
                },
            )
            for item in order_items
        ]
        order_vals: dict[str, Any] = {
            "partner_id": partner_id,
            "client_order_ref": client_ref,
            "order_line": line_cmds,
        }
        if notes:
            order_vals["note"] = notes

        order_id = int(self._execute("sale.order", "create", [order_vals]))
        self._execute("sale.order", "action_confirm", [[order_id]])
        confirmed = self._execute(
            "sale.order",
            "read",
            [[order_id]],
            {"fields": ["id", "name", "state", "amount_total", "picking_ids"]},
        )[0]
        if str(confirmed.get("state") or "") not in {"sale", "done"}:
            raise ERPIntegrationError(
                f"Odoo sales order SO:{order_id} did not confirm (state={confirmed.get('state')})"
            )
        order_doc = str(confirmed.get("name") or order_id)
        picking_ids = list(confirmed.get("picking_ids") or [])
        if notes:
            self._sync_sales_order_notes(
                order_id=order_id,
                order_doc=order_doc,
                picking_ids=picking_ids,
                notes=notes,
                prefix="KhaataVoice Order Note",
            )

        # 1. Validate generated Delivery Transfer(s) so Odoo moves Ready -> Done and deducts physical stock
        delivery_state = self._validate_sales_order_deliveries(picking_ids)

        # 2. Generate & post Customer Invoice from the delivered Sales Order so Odoo updates res.partner.credit!
        inv_id, inv_doc = self._invoice_sales_order(order_id, ref=client_ref)

        updated = self.get_retailer(str(partner_id))
        return ERPPostingResult(
            success=True,
            erp_transaction_id=f"SO:{order_id}",
            erp_document_number=order_doc,
            invoice_erp_id=f"INV:{inv_id}" if inv_id else None,
            invoice_document_number=inv_doc,
            delivery_state=delivery_state,
            idempotency_key=idempotency_key,
            duplicate_prevented=False,
            status="done" if delivery_state == "done" else str(confirmed.get("state") or "sale"),
            integration_mode=self.integration_mode,
            updated_outstanding_balance=updated.outstanding_balance,
            message=notes or "Sales order confirmed, delivered (Done), and invoiced in live Odoo ERP",
        )

    def _validate_sales_order_deliveries(self, picking_ids: list[Any]) -> str | None:
        """Validate Odoo stock.picking transfers so delivery moves from Ready ('assigned') to 'done'."""
        int_pickings = [int(pid) for pid in picking_ids if isinstance(pid, int) or str(pid).isdigit()]
        if not int_pickings:
            return None
        final_state: str | None = None
        for pid in int_pickings:
            rows = self._execute("stock.picking", "read", [[pid]], {"fields": ["id", "state", "move_ids"]})
            if not rows:
                continue
            row = rows[0]
            state = str(row.get("state") or "")
            if state in {"done", "cancel"}:
                final_state = state
                continue
            move_ids = [int(m) for m in (row.get("move_ids") or [])]
            if move_ids:
                moves = self._execute(
                    "stock.move", "read", [move_ids], {"fields": ["id", "product_uom_qty", "quantity"]}
                )
                for mv in moves:
                    demand = float(mv.get("product_uom_qty") or 0.0)
                    done_qty = float(mv.get("quantity") or 0.0)
                    if demand > 0 and done_qty < demand:
                        self._execute("stock.move", "write", [[int(mv["id"])], {"quantity": demand}])
            self._execute(
                "stock.picking",
                "button_validate",
                [[pid]],
                {"context": {"skip_backorder": True}},
            )
            check = self._execute("stock.picking", "read", [[pid]], {"fields": ["state"]})
            final_state = str(check[0].get("state") or state) if check else state
        return final_state

    def _invoice_sales_order(self, order_id: int, *, ref: str | None = None) -> tuple[int | None, str | None]:
        """Create and post the Customer Invoice (`out_invoice`) for a delivered Sales Order."""
        ctx = {"active_ids": [order_id], "active_model": "sale.order"}
        wiz_id = self._execute(
            "sale.advance.payment.inv",
            "create",
            [
                {
                    "advance_payment_method": "delivered",
                    "sale_order_ids": [(6, 0, [order_id])],
                }
            ],
            {"context": ctx},
        )
        if not wiz_id:
            return None, None
        self._execute("sale.advance.payment.inv", "create_invoices", [[int(wiz_id)]], {"context": ctx})
        so_rows = self._execute("sale.order", "read", [[order_id]], {"fields": ["invoice_ids"]})
        inv_ids = [int(i) for i in (so_rows[0].get("invoice_ids") or [])] if so_rows else []
        if not inv_ids:
            return None, None
        inv_id = inv_ids[-1]
        inv_rows = self._execute("account.move", "read", [[inv_id]], {"fields": ["id", "name", "state", "ref"]})
        if not inv_rows:
            return inv_id, f"INV:{inv_id}"
        inv = inv_rows[0]
        if str(inv.get("state") or "") == "draft":
            if ref and not inv.get("ref"):
                self._execute("account.move", "write", [[inv_id], {"ref": ref}])
            self._execute("account.move", "action_post", [[inv_id]])
            inv = self._execute("account.move", "read", [[inv_id]], {"fields": ["id", "name", "state"]})[0]
        return inv_id, str(inv.get("name") or f"INV:{inv_id}")

    def _sync_sales_order_notes(
        self,
        *,
        order_id: int,
        order_doc: str,
        picking_ids: list[Any],
        notes: str,
        prefix: str = "KhaataVoice Order Note",
    ) -> None:
        """Best-effort sync of optional order notes to Sales Order chatter and linked Delivery Transfers."""
        clean = " ".join(notes.split()).strip()
        if not clean:
            return
        self._post_chatter_note("sale.order", order_id, f"{prefix}: {clean}")
        int_pickings = [int(pid) for pid in picking_ids if isinstance(pid, int) or str(pid).isdigit()]
        if int_pickings:
            try:
                self._execute("stock.picking", "write", [int_pickings, {"note": clean}])
            except Exception as exc:
                logger.debug("Non-fatal stock.picking note write skipped for %s: %s", int_pickings, exc)
            for pid in int_pickings:
                self._post_chatter_note("stock.picking", pid, f"{prefix} ({order_doc}): {clean}")

    def _amend_sales_order_in_place(
        self,
        order_id: int,
        new_order_items: list[dict[str, Any]],
        *,
        client_ref: str | None = None,
        notes: str | None = None,
        audit_note: str | None = None,
    ) -> str:
        """Reset confirmed Odoo `sale.order` to draft, replace lines & re-confirm in-place."""
        rows = self._execute("sale.order", "read", [[order_id]], {"fields": ["id", "name", "state"]})
        if not rows:
            raise ERPIntegrationError(f"Odoo sales order SO:{order_id} not found for amendment")
        state = str(rows[0].get("state") or "")
        if state == "sale":
            self._execute("sale.order", "action_cancel", [[order_id]])
        if state != "draft":
            self._execute("sale.order", "action_draft", [[order_id]])
            check = self._execute("sale.order", "read", [[order_id]], {"fields": ["state"]})
            if not check or str(check[0].get("state") or "") != "draft":
                raise ERPIntegrationError(f"Odoo sales order SO:{order_id} did not transition to draft")

        line_cmds: list[Any] = [(5, 0, 0)]
        for item in new_order_items:
            line_cmds.append(
                (
                    0,
                    0,
                    {
                        "product_id": int(item["product_id"]),
                        "name": str(item.get("product_name") or f"Product #{item['product_id']}"),
                        "product_uom_qty": float(item["quantity"]),
                        "price_unit": float(item["unit_price"]),
                        "tax_ids": [(6, 0, [])],
                    },
                )
            )
        write_vals: dict[str, Any] = {"order_line": line_cmds}
        if client_ref:
            write_vals["client_order_ref"] = client_ref
        if notes:
            write_vals["note"] = notes
        self._execute("sale.order", "write", [[order_id], write_vals])
        self._execute("sale.order", "action_confirm", [[order_id]])
        updated = self._execute(
            "sale.order", "read", [[order_id]], {"fields": ["id", "name", "state", "picking_ids"]}
        )[0]
        if str(updated.get("state") or "") not in {"sale", "done"}:
            raise ERPIntegrationError(
                f"Odoo sales order SO:{order_id} did not re-confirm (state={updated.get('state')})"
            )
        order_doc = str(updated.get("name") or f"SO:{order_id}")
        if notes:
            self._sync_sales_order_notes(
                order_id=order_id,
                order_doc=order_doc,
                picking_ids=list(updated.get("picking_ids") or []),
                notes=notes,
                prefix="KhaataVoice Manager-Amended Order Note",
            )
        elif audit_note:
            self._post_chatter_note("sale.order", order_id, audit_note)
        return order_doc

    # ------------------------------------ Manager-Approved Committed Amendment
    @staticmethod
    def _parse_erp_ids(erp_transaction_id: str) -> tuple[int | None, int | None]:
        """Extract `(payment_id, return_move_id)` from `PAY:x`, `RET:y`, or `COMB:PAY:x+RET:y`."""
        pay_id: int | None = None
        ret_id: int | None = None
        parts = erp_transaction_id[5:].split("+") if erp_transaction_id.startswith("COMB:") else [erp_transaction_id]
        for part in parts:
            if part.startswith("PAY:") and part[4:].isdigit():
                pay_id = int(part[4:])
            elif part.startswith("RET:") and part[4:].isdigit():
                ret_id = int(part[4:])
        return pay_id, ret_id

    def _amend_payment_in_place(
        self,
        payment_id: int,
        new_amount: Decimal,
        *,
        memo: str | None = None,
        audit_note: str | None = None,
    ) -> str | None:
        """Reset Odoo `account.payment` to draft, update amount & memo, and repost (or cancel if 0)."""
        rows = self._execute("account.payment", "read", [[payment_id]], {"fields": ["id", "name", "state"]})
        if not rows:
            raise ERPIntegrationError(f"Odoo payment PAY:{payment_id} not found for amendment")
        state = str(rows[0].get("state") or "")
        if state != "draft":
            self._execute("account.payment", "action_draft", [[payment_id]])
            check = self._execute("account.payment", "read", [[payment_id]], {"fields": ["state"]})
            if not check or str(check[0].get("state") or "") != "draft":
                raise ERPIntegrationError(f"Odoo payment PAY:{payment_id} did not transition to draft")
        if new_amount <= Decimal("0"):
            if memo:
                self._execute("account.payment", "write", [[payment_id], {"memo": memo}])
            self._execute("account.payment", "action_cancel", [[payment_id]])
            check = self._execute("account.payment", "read", [[payment_id]], {"fields": ["state"]})
            if not check or str(check[0].get("state") or "") not in {"cancel", "canceled"}:
                raise ERPIntegrationError(f"Odoo payment PAY:{payment_id} did not transition to canceled")
            self._post_chatter_note("account.payment", payment_id, audit_note)
            return None
        write_vals: dict[str, Any] = {"amount": float(new_amount)}
        if memo:
            write_vals["memo"] = memo
        self._execute("account.payment", "write", [[payment_id], write_vals])
        self._execute("account.payment", "action_post", [[payment_id]])
        updated = self._execute("account.payment", "read", [[payment_id]], {"fields": ["id", "name", "state"]})[0]
        if str(updated.get("state") or "") not in {"posted", "in_process", "paid"}:
            raise ERPIntegrationError(
                f"Odoo payment PAY:{payment_id} did not repost (state={updated.get('state')})"
            )
        self._post_chatter_note("account.payment", payment_id, audit_note)
        return str(updated.get("name") or f"PAY:{payment_id}")

    def _amend_return_in_place(
        self,
        move_id: int,
        new_amount: Decimal,
        return_type: ReturnType,
        notes: str | None = None,
        *,
        ref: str | None = None,
        audit_note: str | None = None,
    ) -> str | None:
        """Reset Odoo `account.move` credit note to draft, update line & ref, and repost (or cancel if 0)."""
        rows = self._execute(
            "account.move", "read", [[move_id]], {"fields": ["id", "name", "state", "invoice_line_ids"]}
        )
        if not rows:
            raise ERPIntegrationError(f"Odoo credit note RET:{move_id} not found for amendment")
        state = str(rows[0].get("state") or "")
        if state != "draft":
            self._execute("account.move", "button_draft", [[move_id]])
            check = self._execute("account.move", "read", [[move_id]], {"fields": ["state"]})
            if not check or str(check[0].get("state") or "") != "draft":
                raise ERPIntegrationError(f"Odoo credit note RET:{move_id} did not transition to draft")
        if new_amount <= Decimal("0"):
            if ref:
                self._execute("account.move", "write", [[move_id], {"ref": ref}])
            self._execute("account.move", "button_cancel", [[move_id]])
            check = self._execute("account.move", "read", [[move_id]], {"fields": ["state"]})
            if not check or str(check[0].get("state") or "") not in {"cancel", "canceled"}:
                raise ERPIntegrationError(f"Odoo credit note RET:{move_id} did not transition to cancel")
            self._post_chatter_note("account.move", move_id, audit_note)
            return None

        line_ids = list(rows[0].get("invoice_line_ids") or [])
        label = "Damaged Goods Return" if return_type == ReturnType.DAMAGED_GOODS else "Product Return"
        line_name = f"KhaataVoice {label} (Manager Amended)" + (f" — {notes}" if notes else "")
        move_write: dict[str, Any] = {}
        if ref:
            move_write["ref"] = ref
        if line_ids:
            move_write["invoice_line_ids"] = [
                (1, int(line_ids[0]), {"name": line_name, "price_unit": float(new_amount), "quantity": 1.0})
            ]
        else:
            _, income_account_id = self._resolve_sale_journal_and_income_account()
            move_write["invoice_line_ids"] = [
                (
                    0,
                    0,
                    {
                        "name": line_name,
                        "account_id": income_account_id,
                        "quantity": 1.0,
                        "price_unit": float(new_amount),
                        "tax_ids": [(6, 0, [])],
                    },
                )
            ]
        self._execute("account.move", "write", [[move_id], move_write])
        self._execute("account.move", "action_post", [[move_id]])
        updated = self._execute("account.move", "read", [[move_id]], {"fields": ["id", "name", "state"]})[0]
        if str(updated.get("state") or "") != "posted":
            raise ERPIntegrationError(
                f"Odoo credit note RET:{move_id} did not repost (state={updated.get('state')})"
            )
        self._post_chatter_note("account.move", move_id, audit_note)
        return str(updated.get("name") or f"RET:{move_id}")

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
        new_order_items: list[dict[str, Any]] | None = None,
    ) -> ERPPostingResult:
        """Amend a committed Odoo payment, credit note, or sales order in-place upon Sales Manager approval."""
        raw_partner = self._resolve_partner_raw(retailer_identifier)
        partner_id = int(raw_partner["id"])
        updated_memo = self._build_odoo_memo(idempotency_key, notes)
        audit_note = (
            f"KhaataVoice Manager-Approved Amendment: {notes}"
            if notes
            else "KhaataVoice Manager-Approved Amendment applied in-place"
        )

        # Sales Order in-place amendment branch
        if existing_erp_transaction_id.startswith("SO:") and existing_erp_transaction_id[3:].isdigit():
            if not new_order_items:
                raise ERPIntegrationError("Amended sales order must include at least one line item")
            so_id = int(existing_erp_transaction_id[3:])
            so_doc = self._amend_sales_order_in_place(
                so_id,
                new_order_items,
                client_ref=updated_memo,
                notes=notes,
                audit_note=audit_note,
            )
            updated_retailer = self.get_retailer(str(partner_id))
            return ERPPostingResult(
                success=True,
                erp_transaction_id=f"SO:{so_id}",
                erp_document_number=so_doc,
                idempotency_key=idempotency_key,
                duplicate_prevented=False,
                status="amended",
                integration_mode=self.integration_mode,
                updated_outstanding_balance=updated_retailer.outstanding_balance,
                message="Manager-approved sales order amendment applied in live Odoo ERP",
            )

        if new_cash_amount <= Decimal("0") and new_return_amount <= Decimal("0"):
            raise ERPIntegrationError("Amended transaction must have a positive cash or return amount")

        existing_pay_id, existing_ret_id = self._parse_erp_ids(existing_erp_transaction_id)

        final_pay_id: str | None = None
        final_pay_doc: str | None = None
        final_ret_id: str | None = None
        final_ret_doc: str | None = None

        if existing_pay_id is not None:
            doc = self._amend_payment_in_place(
                existing_pay_id, new_cash_amount, memo=updated_memo, audit_note=audit_note
            )
            if doc is not None:
                final_pay_id = f"PAY:{existing_pay_id}"
                final_pay_doc = doc
        elif new_cash_amount > Decimal("0"):
            p_res = self.post_payment(
                retailer_identifier=str(partner_id),
                amount=new_cash_amount,
                idempotency_key=f"{idempotency_key}:amend_pay",
                currency=currency,
                notes=notes,
            )
            final_pay_id = p_res.payment_erp_id or p_res.erp_transaction_id
            final_pay_doc = p_res.payment_document_number or p_res.erp_document_number

        if existing_ret_id is not None:
            doc = self._amend_return_in_place(
                existing_ret_id,
                new_return_amount,
                new_return_type,
                notes=notes,
                ref=updated_memo,
                audit_note=audit_note,
            )
            if doc is not None:
                final_ret_id = f"RET:{existing_ret_id}"
                final_ret_doc = doc
        elif new_return_amount > Decimal("0"):
            r_res = self.post_return(
                retailer_identifier=str(partner_id),
                amount=new_return_amount,
                return_type=new_return_type,
                idempotency_key=f"{idempotency_key}:amend_ret",
                currency=currency,
                notes=notes,
            )
            final_ret_id = r_res.return_erp_id or r_res.erp_transaction_id
            final_ret_doc = r_res.return_document_number or r_res.erp_document_number

        if final_pay_id and final_ret_id:
            combined_id = f"COMB:{final_pay_id}+{final_ret_id}"
            combined_doc = f"{final_pay_doc} + {final_ret_doc}"
        elif final_pay_id:
            combined_id = final_pay_id
            combined_doc = final_pay_doc or final_pay_id
        elif final_ret_id:
            combined_id = final_ret_id
            combined_doc = final_ret_doc or final_ret_id
        else:
            raise ERPIntegrationError("Amendment resulted in no active ERP documents")

        updated_retailer = self.get_retailer(str(partner_id))
        return ERPPostingResult(
            success=True,
            erp_transaction_id=combined_id,
            erp_document_number=combined_doc,
            payment_erp_id=final_pay_id,
            payment_document_number=final_pay_doc,
            return_erp_id=final_ret_id,
            return_document_number=final_ret_doc,
            idempotency_key=idempotency_key,
            duplicate_prevented=False,
            status="amended",
            integration_mode=self.integration_mode,
            updated_outstanding_balance=updated_retailer.outstanding_balance,
            message="Manager-approved post-commit amendment applied in live Odoo ERP",
        )

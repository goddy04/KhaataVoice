"""Automated unit and API tests for F03: Live Odoo ERP Integration Adapter & Retailer APIs."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
import xmlrpc.client

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import EntityNotFoundError, ERPIntegrationError
from app.erp.odoo_adapter import OdooERPAdapter
from app.erp.schemas import (
    ERPLedgerSnapshot,
    ERPPostingResult,
    ERPRetailerSummary,
    ERPSeedPolicy,
    ERPTransactionRecord,
)
from app.main import create_app
from app.models.entities import User
from app.models.enums import AccountStatus, ReturnType, UserRole
from app.persistence.factory import create_persistence_bundle
from app.security.passwords import hash_password


class _FakeOdooCommon:
    def version(self) -> dict[str, Any]:
        return {"server_version": "19.0-20261203"}

    def authenticate(self, db: str, username: str, password: str, env: dict) -> int:
        return 2 if password == "valid-pwd" else 0


class _FakeOdooObject:
    """In-memory Odoo 19.0 XML-RPC simulator for isolated unit testing."""

    def __init__(self) -> None:
        self.partners: list[dict[str, Any]] = [
            {
                "id": 6,
                "name": "Kumar Stores",
                "ref": "KV-RET-001",
                "email": False,
                "phone": False,
                "credit": 18500.0,
                "debit": 0.0,
                "credit_limit": 50000.0,
                "use_partner_credit_limit": True,
                "active": True,
                "customer_rank": 3,
                "trust": "normal",
                "currency_id": [20, "INR"],
            },
            {
                "id": 8,
                "name": "Lakshmi Traders",
                "ref": "KV-RET-003",
                "email": False,
                "phone": False,
                "credit": 26900.0,
                "debit": 0.0,
                "credit_limit": 25000.0,
                "use_partner_credit_limit": True,
                "active": True,
                "customer_rank": 3,
                "trust": "normal",
                "currency_id": [20, "INR"],
            },
            {
                "id": 11,
                "name": "Blocked Traders",
                "ref": "KV-RET-099",
                "email": False,
                "phone": False,
                "credit": 1000.0,
                "debit": 0.0,
                "credit_limit": 10000.0,
                "use_partner_credit_limit": True,
                "active": True,
                "customer_rank": 1,
                "trust": "bad",
                "currency_id": [20, "INR"],
            },
        ]
        self.moves: list[dict[str, Any]] = [
            {
                "id": 1,
                "name": "INV/26-27/0001",
                "move_type": "out_invoice",
                "partner_id": [6, "Kumar Stores"],
                "amount_total": 18500.0,
                "amount_residual": 18500.0,
                "currency_id": [20, "INR"],
                "state": "posted",
                "invoice_date": "2026-11-21",
                "date": "2026-11-21",
                "ref": "SEED-KV-RET-001-1",
            }
        ]
        self.payments: list[dict[str, Any]] = []
        self.products: list[dict[str, Any]] = [
            {
                "id": 1,
                "name": "Aashirvaad Atta 5kg",
                "default_code": "KV-PROD-001",
                "list_price": 280.0,
                "uom_id": [1, "Units"],
                "qty_available": 100.0,
                "sale_ok": True,
                "active": True,
            },
            {
                "id": 2,
                "name": "Tata Salt 1kg",
                "default_code": "KV-PROD-002",
                "list_price": 28.0,
                "uom_id": [1, "Units"],
                "qty_available": 100.0,
                "sale_ok": True,
                "active": True,
            },
        ]
        self.sale_orders: list[dict[str, Any]] = []
        self.pickings: list[dict[str, Any]] = []
        self.chatter_notes: list[tuple[str, int, str]] = []
        self.create_calls: list[tuple[str, dict[str, Any]]] = []
        self.next_pay_id = 100
        self.next_move_id = 200
        self.next_so_id = 300
        self.next_pick_id = 400

    def execute_kw(
        self,
        db: str,
        uid: int,
        password: str,
        model: str,
        method: str,
        args: list[Any],
        kwargs: dict[str, Any],
    ) -> Any:
        if model == "res.partner" and method == "search_read":
            domain = args[0]
            if not domain:
                return list(self.partners)
            # Handle simple domain clauses used by OdooERPAdapter
            for clause in domain:
                if isinstance(clause, list) and len(clause) == 3:
                    field, op, val = clause
                    if field == "ref" and op == "=":
                        return [p for p in self.partners if p["ref"] == val]
                    if field == "id" and op == "=":
                        return [p for p in self.partners if p["id"] == val]
                    if field == "name" and op == "ilike":
                        return [p for p in self.partners if str(val).lower() in p["name"].lower()]
            return list(self.partners)

        if model == "account.journal" and method == "search_read":
            domain = args[0]
            types = domain[0][2] if isinstance(domain[0][2], list) else [domain[0][2]]
            journals = [
                {"id": 1, "name": "Sales", "type": "sale"},
                {"id": 6, "name": "Bank", "type": "bank"},
                {"id": 8, "name": "Cash", "type": "cash"},
            ]
            return [j for j in journals if j["type"] in types]

        if model == "account.payment.method.line" and method == "search_read":
            return [{"id": 1, "name": "Manual Payment"}]

        if model == "account.account" and method == "search_read":
            return [{"id": 39, "code": "200110", "name": "Local Sales"}]

        if model == "account.payment":
            if method == "search_read":
                domain = args[0]
                for clause in domain:
                    if isinstance(clause, list) and clause[0] == "memo":
                        if clause[1] == "=":
                            return [p for p in self.payments if p.get("memo") == clause[2]]
                        if clause[1] == "=like":
                            needle = str(clause[2]).strip("%")
                            return [p for p in self.payments if needle in str(p.get("memo") or "")]
                    if isinstance(clause, list) and clause[0] == "partner_id":
                        return [p for p in self.payments if p["partner_id"] == clause[2]]
                return list(self.payments)
            if method == "create":
                vals = args[0]
                self.create_calls.append(("account.payment", vals))
                pid = self.next_pay_id
                self.next_pay_id += 1
                self.payments.append(
                    {
                        "id": pid,
                        "name": f"PCSH1/2026/{pid:05d}" if vals.get("journal_id") == 8 else f"PBNK1/2026/{pid:05d}",
                        "journal_id": vals.get("journal_id", 6),
                        "partner_id": vals["partner_id"],
                        "amount": vals["amount"],
                        "currency_id": [20, "INR"],
                        "state": "draft",
                        "date": "2026-12-05",
                        "memo": vals["memo"],
                        "_applied_credit_delta": 0.0,
                    }
                )
                return pid
            if method == "action_post":
                pay_id = args[0][0]
                for p in self.payments:
                    if p["id"] == pay_id and p["state"] == "draft":
                        p["state"] = "paid" if p.get("journal_id") == 8 else "in_process"
                        for partner in self.partners:
                            if partner["id"] == p["partner_id"]:
                                before = partner["credit"]
                                partner["credit"] = max(0.0, before - p["amount"])
                                p["_applied_credit_delta"] = before - partner["credit"]
                return True
            if method == "action_draft":
                pay_id = args[0][0]
                for p in self.payments:
                    if p["id"] == pay_id and p["state"] != "draft":
                        delta = float(p.get("_applied_credit_delta") or 0.0)
                        if delta > 0:
                            for partner in self.partners:
                                if partner["id"] == p["partner_id"]:
                                    partner["credit"] += delta
                        p["_applied_credit_delta"] = 0.0
                        p["state"] = "draft"
                # Simulate Odoo 19.0 XML-RPC marshaling Fault when void action returns None
                raise xmlrpc.client.Fault(1, "TypeError: cannot marshal None unless allow_none is enabled")
            if method == "action_cancel":
                pay_id = args[0][0]
                for p in self.payments:
                    if p["id"] == pay_id:
                        p["state"] = "canceled"
                return True
            if method == "write":
                ids, vals = args[0], args[1]
                for p in self.payments:
                    if p["id"] in ids:
                        p.update(vals)
                return True
            if method == "read":
                ids = args[0]
                return [p for p in self.payments if p["id"] in ids]

        if model == "account.move":
            if method == "search_read":
                domain = args[0]
                for clause in domain:
                    if isinstance(clause, list) and clause[0] == "ref":
                        if clause[1] == "=":
                            return [
                                m
                                for m in self.moves
                                if m.get("ref") == clause[2] and m.get("move_type") == "out_refund"
                            ]
                        if clause[1] == "=like":
                            needle = str(clause[2]).strip("%")
                            return [
                                m
                                for m in self.moves
                                if needle in str(m.get("ref") or "") and m.get("move_type") == "out_refund"
                            ]
                partner_filter = next(
                    (c[2] for c in domain if isinstance(c, list) and c[0] == "partner_id"), None
                )
                if partner_filter is not None:
                    return [m for m in self.moves if m["partner_id"][0] == partner_filter]
                return list(self.moves)
            if method == "create":
                vals = args[0]
                self.create_calls.append(("account.move", vals))
                mid = self.next_move_id
                self.next_move_id += 1
                amount = vals["invoice_line_ids"][0][2]["price_unit"]
                self.moves.append(
                    {
                        "id": mid,
                        "name": f"RINV/26-27/{mid:04d}",
                        "move_type": vals["move_type"],
                        "partner_id": [vals["partner_id"], "Partner"],
                        "amount_total": amount,
                        "amount_residual": 0.0,
                        "currency_id": [20, "INR"],
                        "state": "draft",
                        "invoice_date": "2026-12-05",
                        "date": "2026-12-05",
                        "ref": vals["ref"],
                        "invoice_line_ids": [mid * 10 + 1],
                        "_applied_credit_delta": 0.0,
                    }
                )
                return mid
            if method == "action_post":
                move_id = args[0][0]
                for m in self.moves:
                    if m["id"] == move_id and m["state"] == "draft":
                        m["state"] = "posted"
                        for partner in self.partners:
                            if partner["id"] == m["partner_id"][0]:
                                before = partner["credit"]
                                if m.get("move_type") == "out_invoice":
                                    partner["credit"] = before + m["amount_total"]
                                    m["_applied_credit_delta"] = -m["amount_total"]
                                else:
                                    partner["credit"] = max(0.0, before - m["amount_total"])
                                    m["_applied_credit_delta"] = before - partner["credit"]
                return True
            if method == "button_draft":
                move_id = args[0][0]
                for m in self.moves:
                    if m["id"] == move_id and m["state"] != "draft":
                        delta = float(m.get("_applied_credit_delta") or 0.0)
                        if delta > 0:
                            for partner in self.partners:
                                if partner["id"] == m["partner_id"][0]:
                                    partner["credit"] += delta
                        m["_applied_credit_delta"] = 0.0
                        m["state"] = "draft"
                raise xmlrpc.client.Fault(1, "TypeError: cannot marshal None unless allow_none is enabled")
            if method == "button_cancel":
                move_id = args[0][0]
                for m in self.moves:
                    if m["id"] == move_id:
                        m["state"] = "cancel"
                return True
            if method == "write":
                ids, vals = args[0], args[1]
                for m in self.moves:
                    if m["id"] in ids:
                        if "ref" in vals:
                            m["ref"] = vals["ref"]
                        for cmd in vals.get("invoice_line_ids") or []:
                            if len(cmd) == 3 and isinstance(cmd[2], dict) and "price_unit" in cmd[2]:
                                m["amount_total"] = float(cmd[2]["price_unit"])
                return True
            if method == "read":
                ids = args[0]
                return [m for m in self.moves if m["id"] in ids]

        if model == "product.product" and method == "search_read":
            domain = args[0]
            results = list(self.products)
            for clause in domain:
                if isinstance(clause, list) and len(clause) == 3:
                    field, op, val = clause
                    if field == "id" and op == "=":
                        results = [p for p in results if p["id"] == val]
                    elif field == "default_code" and op == "=ilike":
                        results = [p for p in results if str(p.get("default_code") or "").lower() == str(val).lower()]
                    elif field == "name" and op == "ilike":
                        # Support OR clause ['|', ['name','ilike',x], ['default_code','ilike',x]]
                        term = str(val).lower()
                        results = [
                            p
                            for p in results
                            if term in p["name"].lower() or term in str(p.get("default_code") or "").lower()
                        ]
            return results

        if model == "sale.order":
            if method == "search_read":
                domain = args[0]
                rows = list(self.sale_orders)
                for clause in domain:
                    if isinstance(clause, list) and len(clause) == 3:
                        field, op, val = clause
                        if field == "client_order_ref" and op == "=like":
                            needle = str(val).strip("%")
                            rows = [o for o in rows if needle in str(o.get("client_order_ref") or "")]
                        elif field == "partner_id" and op == "=":
                            rows = [o for o in rows if o["partner_id"][0] == val]
                        elif field == "state" and op == "=":
                            rows = [o for o in rows if o.get("state") == val]
                        elif field == "invoice_status" and op == "=":
                            rows = [o for o in rows if o.get("invoice_status") == val]
                return rows
            if method == "create":
                vals = args[0]
                self.create_calls.append(("sale.order", vals))
                so_id = self.next_so_id
                self.next_so_id += 1
                total = sum(
                    float(cmd[2]["product_uom_qty"]) * float(cmd[2]["price_unit"])
                    for cmd in vals.get("order_line") or []
                    if len(cmd) == 3 and isinstance(cmd[2], dict)
                )
                self.sale_orders.append(
                    {
                        "id": so_id,
                        "name": f"S{so_id:05d}",
                        "partner_id": [vals["partner_id"], "Partner"],
                        "amount_total": total,
                        "currency_id": [20, "INR"],
                        "state": "draft",
                        "invoice_status": "no",
                        "invoice_ids": [],
                        "date_order": "2026-12-06 10:00:00",
                        "client_order_ref": vals.get("client_order_ref"),
                        "order_line": vals.get("order_line") or [],
                    }
                )
                return so_id
            if method == "action_confirm":
                so_id = args[0][0]
                for o in self.sale_orders:
                    if o["id"] == so_id:
                        o["state"] = "sale"
                        o["invoice_status"] = "to invoice"
                        if not o.get("picking_ids"):
                            pid = self.next_pick_id
                            self.next_pick_id += 1
                            self.pickings.append(
                                {
                                    "id": pid,
                                    "name": f"WH/OUT/{pid:05d}",
                                    "origin": o["name"],
                                    "note": False,
                                    "state": "assigned",
                                    "move_ids": [],
                                }
                            )
                            o["picking_ids"] = [pid]
                raise xmlrpc.client.Fault(1, "TypeError: cannot marshal None unless allow_none is enabled")
            if method == "action_cancel":
                so_id = args[0][0]
                for o in self.sale_orders:
                    if o["id"] == so_id:
                        o["state"] = "cancel"
                return True
            if method == "action_draft":
                so_id = args[0][0]
                for o in self.sale_orders:
                    if o["id"] == so_id:
                        o["state"] = "draft"
                return True
            if method == "write":
                ids, vals = args[0], args[1]
                for o in self.sale_orders:
                    if o["id"] in ids:
                        if "client_order_ref" in vals:
                            o["client_order_ref"] = vals["client_order_ref"]
                        if "order_line" in vals:
                            new_lines = [cmd for cmd in vals["order_line"] if cmd[0] == 0]
                            o["order_line"] = new_lines
                            o["amount_total"] = sum(
                                float(cmd[2]["product_uom_qty"]) * float(cmd[2]["price_unit"])
                                for cmd in new_lines
                            )
                return True
            if method == "read":
                ids = args[0]
                return [o for o in self.sale_orders if o["id"] in ids]
            if method == "message_post":
                self.chatter_notes.append((model, args[0][0], str(kwargs.get("body") or "")))
                return 1

        if model == "stock.picking":
            if method == "read":
                ids = args[0]
                return [pk for pk in self.pickings if pk["id"] in ids]
            if method == "write":
                ids, vals = args[0], args[1]
                for pk in self.pickings:
                    if pk["id"] in ids:
                        pk.update(vals)
                return True
            if method == "button_validate":
                pid = args[0][0]
                for pk in self.pickings:
                    if pk["id"] == pid:
                        pk["state"] = "done"
                raise xmlrpc.client.Fault(1, "TypeError: cannot marshal None unless allow_none is enabled")
            if method == "message_post":
                self.chatter_notes.append((model, args[0][0], str(kwargs.get("body") or "")))
                return 1

        if model == "sale.advance.payment.inv":
            if method == "create":
                vals = args[0]
                so_ids = vals.get("sale_order_ids", [[6, 0, []]])[0][2]
                self._last_inv_wiz_so_ids = so_ids
                return 900
            if method == "create_invoices":
                for so_id in getattr(self, "_last_inv_wiz_so_ids", []):
                    for o in self.sale_orders:
                        if o["id"] == so_id:
                            mid = self.next_move_id
                            self.next_move_id += 1
                            self.moves.append(
                                {
                                    "id": mid,
                                    "name": f"INV/26-27/{mid:04d}",
                                    "move_type": "out_invoice",
                                    "partner_id": o["partner_id"],
                                    "amount_total": o["amount_total"],
                                    "amount_residual": o["amount_total"],
                                    "currency_id": [20, "INR"],
                                    "state": "draft",
                                    "invoice_date": "2026-12-06",
                                    "date": "2026-12-06",
                                    "ref": o.get("client_order_ref"),
                                    "_applied_credit_delta": 0.0,
                                }
                            )
                            o["invoice_ids"] = list(o.get("invoice_ids") or []) + [mid]
                            o["invoice_status"] = "invoiced"
                raise xmlrpc.client.Fault(1, "TypeError: cannot marshal None unless allow_none is enabled")

        return []


def _make_adapter() -> tuple[OdooERPAdapter, _FakeOdooObject]:
    fake_obj = _FakeOdooObject()
    adapter = OdooERPAdapter(
        url="http://odoo.local",
        db="ERP",
        username="admin@test.in",
        password="valid-pwd",
        common_proxy=_FakeOdooCommon(),
        object_proxy=fake_obj,
    )
    return adapter, fake_obj


# ---------------------------------------------------------------------------
# 1. OdooERPAdapter Unit Tests: Lookup, Ledger & Credit Hold Detection
# ---------------------------------------------------------------------------
def test_odoo_adapter_retailer_lookup_and_ledger_status() -> None:
    adapter, _ = _make_adapter()
    health = adapter.health_check()
    assert health["status"] == "healthy"
    assert health["integration_mode"] == "LIVE_ODOO_ERP"
    assert health["server_version"] == "19.0-20261203"

    # Active retailer (Kumar Stores)
    ledger = adapter.get_retailer_ledger("KV-RET-001")
    assert ledger.retailer.name == "Kumar Stores"
    assert ledger.outstanding_balance == Decimal("18500.00")
    assert ledger.credit_limit == Decimal("50000.00")
    assert ledger.available_credit == Decimal("31500.00")
    assert ledger.credit_overage == Decimal("0.00")
    assert ledger.account_status == AccountStatus.ACTIVE
    assert ledger.seed_policy.use_partner_credit_limit is True
    assert ledger.seed_policy.source == "ODOO_LIVE"
    assert len(ledger.recent_invoices) == 1

    # Over-limit retailer (Lakshmi Traders -> CREDIT_HOLD)
    lakshmi = adapter.get_retailer_ledger("Lakshmi")
    assert lakshmi.retailer.id == "KV-RET-003"
    assert lakshmi.account_status == AccountStatus.CREDIT_HOLD
    assert lakshmi.available_credit == Decimal("0.00")
    assert lakshmi.credit_overage == Decimal("1900.00")

    # Restricted retailer (trust == 'bad')
    blocked = adapter.get_retailer("KV-RET-099")
    assert blocked.account_status == AccountStatus.RESTRICTED

    # Nonexistent retailer raises EntityNotFoundError
    with pytest.raises(EntityNotFoundError):
        adapter.get_retailer("KV-RET-DOES-NOT-EXIST")


# ---------------------------------------------------------------------------
# 2. Idempotent Payment, Return & Combined Posting
# ---------------------------------------------------------------------------
def test_odoo_adapter_idempotent_payment_and_return_posting() -> None:
    adapter, fake_obj = _make_adapter()

    # Post payment -> balance drops from 18,500 to 8,500, Cash journal marks Paid & stores reason in Memo
    res1 = adapter.post_payment(
        retailer_identifier="KV-RET-001",
        amount=Decimal("10000.00"),
        idempotency_key="idem_pay_001",
        notes="Partial cash collection against overdue invoice",
    )
    assert res1.success is True
    assert res1.duplicate_prevented is False
    assert res1.erp_transaction_id.startswith("PAY:")
    assert res1.status == "paid"
    assert res1.updated_outstanding_balance == Decimal("8500.00")
    assert fake_obj.create_calls[0][1]["memo"] == "Partial cash collection against overdue invoice | KV:idem_pay_001"

    # Replay same idempotency_key -> duplicate prevented, NO second create() call, balance unchanged
    res1_dup = adapter.post_payment(
        retailer_identifier="KV-RET-001",
        amount=Decimal("10000.00"),
        idempotency_key="idem_pay_001",
    )
    assert res1_dup.duplicate_prevented is True
    assert res1_dup.erp_transaction_id == res1.erp_transaction_id
    assert res1_dup.updated_outstanding_balance == Decimal("8500.00")
    assert len([c for c in fake_obj.create_calls if c[0] == "account.payment"]) == 1

    # Post damaged-goods return -> balance drops from 8,500 to 6,500
    ret1 = adapter.post_return(
        retailer_identifier="KV-RET-001",
        amount=Decimal("2000.00"),
        return_type=ReturnType.DAMAGED_GOODS,
        idempotency_key="idem_ret_001",
        notes="Damaged biscuit carton",
    )
    assert ret1.success is True
    assert ret1.duplicate_prevented is False
    assert ret1.erp_transaction_id.startswith("RET:")
    assert ret1.updated_outstanding_balance == Decimal("6500.00")

    # Replay return -> duplicate prevented
    ret1_dup = adapter.post_return(
        retailer_identifier="KV-RET-001",
        amount=Decimal("2000.00"),
        return_type=ReturnType.DAMAGED_GOODS,
        idempotency_key="idem_ret_001",
    )
    assert ret1_dup.duplicate_prevented is True
    assert ret1_dup.erp_transaction_id == ret1.erp_transaction_id
    assert len([c for c in fake_obj.create_calls if c[0] == "account.move"]) == 1

    # Combined transaction posting + status lookup
    comb = adapter.post_combined_transaction(
        retailer_identifier="KV-RET-001",
        cash_amount=Decimal("3000.00"),
        return_amount=Decimal("500.00"),
        return_type=ReturnType.PRODUCT_RETURN,
        idempotency_key="idem_comb_001",
    )
    assert comb.success is True
    assert comb.erp_transaction_id.startswith("COMB:PAY:")
    assert comb.updated_outstanding_balance == Decimal("3000.00")

    status = adapter.get_transaction_status(comb.erp_transaction_id)
    assert status.record_type == "COMBINED"
    assert status.amount == Decimal("3500.00")
    assert status.state == "posted"


def test_odoo_adapter_in_place_amendment_updates_existing_row_without_duplicate() -> None:
    adapter, fake_obj = _make_adapter()

    # Initial combined posting: ₹10,000 cash + ₹2,000 return (balance 18,500 -> 6,500)
    comb = adapter.post_combined_transaction(
        retailer_identifier="KV-RET-001",
        cash_amount=Decimal("10000.00"),
        return_amount=Decimal("2000.00"),
        return_type=ReturnType.DAMAGED_GOODS,
        idempotency_key="idem_amend_orig",
    )
    assert comb.updated_outstanding_balance == Decimal("6500.00")
    assert len(fake_obj.payments) == 1
    assert len([m for m in fake_obj.moves if m["move_type"] == "out_refund"]) == 1

    # Manager-approved amendment in-place: ₹2,000 cash + ₹500 return (balance 18,500 - 2,500 = 16,000)
    amended = adapter.amend_committed_transaction(
        retailer_identifier="KV-RET-001",
        existing_erp_transaction_id=comb.erp_transaction_id,
        new_cash_amount=Decimal("2000.00"),
        new_return_amount=Decimal("500.00"),
        new_return_type=ReturnType.DAMAGED_GOODS,
        idempotency_key="idem_amend_orig",
        notes="Rep entered extra zero",
    )
    assert amended.success is True
    assert amended.status == "amended"
    assert amended.erp_transaction_id == comb.erp_transaction_id
    assert amended.updated_outstanding_balance == Decimal("16000.00")
    # Exact same rows modified in-place; ZERO duplicate payments or credit notes created
    assert len(fake_obj.payments) == 1
    assert fake_obj.payments[0]["amount"] == 2000.0
    assert fake_obj.payments[0]["state"] == "paid"
    assert "Rep entered extra zero" in fake_obj.payments[0]["memo"]
    refunds = [m for m in fake_obj.moves if m["move_type"] == "out_refund"]
    assert len(refunds) == 1
    assert refunds[0]["amount_total"] == 500.0
    assert refunds[0]["state"] == "posted"
    assert "Rep entered extra zero" in refunds[0]["ref"]


def test_odoo_adapter_product_catalog_and_idempotent_sales_order() -> None:
    adapter, fake_obj = _make_adapter()

    prods = adapter.list_products(search="Atta")
    assert len(prods) == 1
    assert prods[0].sku == "KV-PROD-001"
    assert prods[0].unit_price == Decimal("280.00")
    assert prods[0].qty_available == Decimal("100.00")

    so = adapter.post_sales_order(
        retailer_identifier="KV-RET-001",
        order_items=[
            {"product_id": 1, "product_name": "Aashirvaad Atta 5kg", "quantity": 5, "unit_price": 280.0},
            {"product_id": 2, "product_name": "Tata Salt 1kg", "quantity": 10, "unit_price": 28.0},
        ],
        idempotency_key="idem_so_001",
        notes="Weekly stock replenishment",
    )
    assert so.success is True
    assert so.duplicate_prevented is False
    assert so.erp_transaction_id.startswith("SO:")
    assert so.status == "done"
    assert so.delivery_state == "done"
    assert so.invoice_erp_id is not None and so.invoice_erp_id.startswith("INV:")
    # Verify customer balance updated immediately from 18,500 -> 20,180 (+1,680)!
    assert so.updated_outstanding_balance == Decimal("20180.00")
    assert fake_obj.sale_orders[0]["amount_total"] == 1680.0
    assert fake_obj.sale_orders[0]["invoice_status"] == "invoiced"
    assert fake_obj.sale_orders[0]["client_order_ref"] == "Weekly stock replenishment | KV:idem_so_001"
    # Verify Delivery Transfer transitioned Ready -> Done and synced optional note & chatter
    assert len(fake_obj.pickings) == 1
    assert fake_obj.pickings[0]["state"] == "done"
    assert fake_obj.pickings[0]["note"] == "Weekly stock replenishment"
    assert any(m == "sale.order" and "Weekly stock replenishment" in body for m, _, body in fake_obj.chatter_notes)
    assert any(m == "stock.picking" and "Weekly stock replenishment" in body for m, _, body in fake_obj.chatter_notes)

    # Replay same idempotency_key -> duplicate prevented
    so_dup = adapter.post_sales_order(
        retailer_identifier="KV-RET-001",
        order_items=[
            {"product_id": 1, "product_name": "Aashirvaad Atta 5kg", "quantity": 5, "unit_price": 280.0},
        ],
        idempotency_key="idem_so_001",
    )
    assert so_dup.duplicate_prevented is True
    assert so_dup.erp_transaction_id == so.erp_transaction_id
    assert len(fake_obj.sale_orders) == 1


def test_odoo_adapter_reports_failures_as_erp_integration_error() -> None:
    bad_common = _FakeOdooCommon()
    adapter = OdooERPAdapter(
        url="http://odoo.local",
        db="ERP",
        username="admin@test.in",
        password="wrong-password",
        common_proxy=bad_common,
        object_proxy=MagicMock(),
    )
    with pytest.raises(ERPIntegrationError):
        adapter.list_retailers()


# ---------------------------------------------------------------------------
# 3. RBAC-Protected Retailer REST API Integration Tests
# ---------------------------------------------------------------------------
def _seed_user(db_path: Path, *, email: str, role: UserRole, retailers: list[str]) -> User:
    cfg = Settings(_env_file=None, data_backend="sqlite", sqlite_db_path=str(db_path))
    bundle = create_persistence_bundle(cfg)
    bundle.initialize()
    try:
        return bundle.operational.create_user(
            User(
                name=f"User {role.value}",
                email=email,
                auth_identifier=f"local:{email}",
                password_hash=hash_password("TestPass#2026"),
                role=role,
                assigned_distributor="dist_01",
                assigned_retailer_ids=retailers,
            )
        )
    finally:
        bundle.close()


@pytest.mark.asyncio
async def test_retailer_apis_enforce_rbac_and_emit_ledger_audit(tmp_path: Path) -> None:
    db_file = tmp_path / "f03_api.db"
    _seed_user(db_file, email="rep@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    _seed_user(db_file, email="mgr@dist.in", role=UserRole.SALES_MANAGER, retailers=[])

    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f03-test-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Unauthenticated rejected -> 401
            assert (await client.get("/api/v1/retailers")).status_code == 401

            rep_tok = (
                await client.post("/api/v1/auth/login", json={"email": "rep@dist.in", "password": "TestPass#2026"})
            ).json()["access_token"]
            mgr_tok = (
                await client.post("/api/v1/auth/login", json={"email": "mgr@dist.in", "password": "TestPass#2026"})
            ).json()["access_token"]

            # Rep only sees assigned retailer KV-RET-001
            r_list = await client.get("/api/v1/retailers", headers={"Authorization": f"Bearer {rep_tok}"})
            assert r_list.status_code == 200
            assert r_list.json()["integration_mode"] == "LIVE_ODOO_ERP"
            assert [r["id"] for r in r_list.json()["retailers"]] == ["KV-RET-001"]

            # Rep can read assigned ledger -> 200 + LEDGER_READ audit persisted
            r_ledger = await client.get(
                "/api/v1/retailers/KV-RET-001/ledger",
                headers={"Authorization": f"Bearer {rep_tok}"},
            )
            assert r_ledger.status_code == 200
            assert Decimal(r_ledger.json()["outstanding_balance"]) == Decimal("18500.00")
            audits = app.state.persistence.analytics.query_audit_events(event_type="LEDGER_READ")
            assert len(audits) == 1
            assert audits[0].retailer_id == "KV-RET-001"

            # Rep CANNOT read unassigned retailer KV-RET-003 -> 403
            r_forbidden = await client.get(
                "/api/v1/retailers/KV-RET-003/ledger",
                headers={"Authorization": f"Bearer {rep_tok}"},
            )
            assert r_forbidden.status_code == 403

            # Manager sees all retailers and can inspect Lakshmi Traders' CREDIT_HOLD ledger
            m_list = await client.get("/api/v1/retailers", headers={"Authorization": f"Bearer {mgr_tok}"})
            assert m_list.status_code == 200
            assert m_list.json()["count"] == 3

            m_ledger = await client.get(
                "/api/v1/retailers/KV-RET-003/ledger",
                headers={"Authorization": f"Bearer {mgr_tok}"},
            )
            assert m_ledger.status_code == 200
            assert m_ledger.json()["account_status"] == "CREDIT_HOLD"

            # Transaction history endpoint returns posted invoices
            m_txns = await client.get(
                "/api/v1/retailers/KV-RET-001/transactions",
                headers={"Authorization": f"Bearer {mgr_tok}"},
            )
            assert m_txns.status_code == 200
            assert m_txns.json()["count"] == 1
            assert m_txns.json()["transactions"][0]["erp_document_number"] == "INV/26-27/0001"

            # System status exposes healthy LIVE_ODOO_ERP
            status = await client.get("/api/v1/system/status")
            assert status.status_code == 200
            assert status.json()["erp"]["status"] == "healthy"
            assert status.json()["erp"]["integration_mode"] == "LIVE_ODOO_ERP"
            assert "valid-pwd" not in status.text

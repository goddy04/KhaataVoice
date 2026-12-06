"""Automated unit, workflow, and security tests for F07: Governance Agent Gateway & Session Loop."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.agent.tool_schemas import get_gemini_tool_declarations
from app.core.config import Settings
from app.main import create_app
from app.models.entities import User
from app.models.enums import UserRole
from app.persistence.factory import create_persistence_bundle
from app.security.passwords import hash_password
from tests.test_f03_odoo_erp import _make_adapter


def _seed_user(
    db_path: Path,
    *,
    email: str,
    role: UserRole,
    retailers: list[str] | None = None,
) -> User:
    cfg = Settings(_env_file=None, data_backend="sqlite", sqlite_db_path=str(db_path))
    bundle = create_persistence_bundle(cfg)
    bundle.initialize()
    try:
        return bundle.operational.create_user(
            User(
                name=f"User {email}",
                email=email,
                auth_identifier=f"local:{email}",
                password_hash=hash_password("AgentPass#2026"),
                role=role,
                assigned_distributor="dist_01",
                assigned_retailer_ids=retailers or [],
            )
        )
    finally:
        bundle.close()


async def _login(client: httpx.AsyncClient, email: str) -> dict[str, str]:
    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": "AgentPass#2026"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


# ---------------------------------------------------------------------------
# 1. Full Governed READ -> CONFIRM -> ACT Loop Through Agent Session API
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_governed_agent_loop_read_confirm_act_and_close(tmp_path: Path) -> None:
    db_file = tmp_path / "f07_loop.db"
    _seed_user(db_file, email="rep@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    _seed_user(db_file, email="aud@dist.in", role=UserRole.AUDITOR)

    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f07-loop-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            rep_h = await _login(client, "rep@dist.in")
            aud_h = await _login(client, "aud@dist.in")

            # Verify Gemini tool declarations endpoint
            r_tools = await client.get("/api/v1/agent/tools", headers=rep_h)
            assert r_tools.status_code == 200
            assert r_tools.json()["count"] == 9
            assert len(get_gemini_tool_declarations()) == 9

            # 1. Start session -> IDLE
            r_ses = await client.post("/api/v1/agent/sessions", headers=rep_h, json={"channel": "web_audio_pwa"})
            assert r_ses.status_code == 201
            ses_id = r_ses.json()["id"]
            assert r_ses.json()["session_status"] == "IDLE"

            # 2. Append Hinglish transcript
            r_tr = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TRANSCRIPT_APPEND",
                    "speaker": "representative",
                    "text": "Kumar Stores se 10,000 cash mila aur 2,000 ka damaged carton return hai.",
                    "language_hint": "hinglish",
                },
            )
            assert r_tr.status_code == 200

            # 3. READ: get_retailer_ledger
            r_led = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "get_retailer_ledger",
                    "arguments": {"retailer_id": "KV-RET-001"},
                },
            )
            assert r_led.status_code == 200
            assert r_led.json()["tool_result"]["ok"] is True
            assert Decimal(r_led.json()["tool_result"]["data"]["outstanding_balance"]) == Decimal("18500.00")

            # 4. READ: draft_or_update_transaction
            r_dr = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "draft_or_update_transaction",
                    "arguments": {
                        "cash_received": 10000,
                        "return_amount": 2000,
                        "return_type": "damaged_goods",
                        "notes": "Damaged carton return",
                    },
                },
            )
            assert r_dr.status_code == 200
            txn_id = r_dr.json()["tool_result"]["data"]["transaction"]["id"]

            # 5. READ: check_policy -> ALLOWED, session AWAITING_CONFIRMATION
            r_pol = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={"event_type": "TOOL_CALL", "tool_name": "check_policy", "arguments": {}},
            )
            assert r_pol.status_code == 200
            assert r_pol.json()["tool_result"]["data"]["decision"] == "ALLOWED"
            assert r_pol.json()["session"]["session_status"] == "AWAITING_CONFIRMATION"

            # 6. CONFIRM: record_confirmation for v1
            r_cnf = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "record_confirmation",
                    "arguments": {
                        "confirmation_text": "₹10,000 cash and ₹2,000 damaged return for Kumar Stores",
                        "expected_version": 1,
                    },
                },
            )
            assert r_cnf.status_code == 200
            conf_id = r_cnf.json()["tool_result"]["data"]["confirmation"]["id"]

            # 7. ACT: commit_txn -> COMPLETED + updated ERP balance 6,500
            r_cmt = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "commit_txn",
                    "arguments": {"transaction_id": txn_id, "confirmation_id": conf_id},
                },
            )
            assert r_cmt.status_code == 200
            assert r_cmt.json()["session"]["session_status"] == "COMPLETED"
            assert Decimal(r_cmt.json()["tool_result"]["data"]["erp_result"]["updated_outstanding_balance"]) == Decimal("6500.00")

            # 8. Inspect persisted session detail
            r_det = await client.get(f"/api/v1/agent/sessions/{ses_id}", headers=rep_h)
            assert r_det.status_code == 200
            assert len(r_det.json()["session"]["context_metadata"]["tool_invocations"]) == 5
            assert r_det.json()["active_transaction"]["transaction_status"] == "COMPLETED"

            # 9. Close session -> subsequent events rejected 409
            r_cls = await client.post(f"/api/v1/agent/sessions/{ses_id}/close", headers=rep_h)
            assert r_cls.status_code == 200
            assert r_cls.json()["ended_at"] is not None

            r_after = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={"event_type": "STATE_TRANSITION", "target_state": "LISTENING"},
            )
            assert r_after.status_code == 409

            # 10. Audit hash chain intact across all agent tool invocations
            assert (await client.get("/api/v1/audit/verify", headers=aud_h)).json()["intact"] is True


# ---------------------------------------------------------------------------
# 2. Barge-In Correction Invalidation & HITL Escalation Through Gateway
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_gateway_barge_in_correction_and_hitl_escalation(tmp_path: Path) -> None:
    db_file = tmp_path / "f07_bargein_hitl.db"
    _seed_user(
        db_file,
        email="rep@dist.in",
        role=UserRole.FIELD_REPRESENTATIVE,
        retailers=["KV-RET-001", "KV-RET-003"],
    )
    mgr = _seed_user(db_file, email="mgr@dist.in", role=UserRole.SALES_MANAGER)

    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f07-barge-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            rep_h = await _login(client, "rep@dist.in")

            # --- Part A: Barge-In Correction invalidates v1 confirmation ---
            ses1 = (await client.post("/api/v1/agent/sessions", headers=rep_h, json={})).json()["id"]
            await client.post(
                f"/api/v1/agent/sessions/{ses1}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "draft_or_update_transaction",
                    "arguments": {"retailer_id": "KV-RET-001", "cash_received": 10000, "return_amount": 0, "return_type": "none"},
                },
            )
            await client.post(
                f"/api/v1/agent/sessions/{ses1}/events",
                headers=rep_h,
                json={"event_type": "TOOL_CALL", "tool_name": "check_policy", "arguments": {}},
            )
            conf_v1 = (
                await client.post(
                    f"/api/v1/agent/sessions/{ses1}/events",
                    headers=rep_h,
                    json={
                        "event_type": "TOOL_CALL",
                        "tool_name": "record_confirmation",
                        "arguments": {"confirmation_text": "₹10,000 cash", "expected_version": 1},
                    },
                )
            ).json()["tool_result"]["data"]["confirmation"]["id"]

            # Barge-in interruption: "Wait! 12,000, not 10,000!"
            await client.post(
                f"/api/v1/agent/sessions/{ses1}/events",
                headers=rep_h,
                json={
                    "event_type": "BARGE_IN_CORRECTION",
                    "speaker": "representative",
                    "text": "Wait! 12,000, not 10,000!",
                },
            )
            r_upd = await client.post(
                f"/api/v1/agent/sessions/{ses1}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "draft_or_update_transaction",
                    "arguments": {"cash_received": 12000, "return_amount": 0, "return_type": "none"},
                },
            )
            assert r_upd.json()["tool_result"]["data"]["action"] == "updated"
            assert r_upd.json()["tool_result"]["data"]["invalidated_confirmations"] == 1
            assert r_upd.json()["tool_result"]["data"]["transaction"]["transaction_version"] == 2

            # Stale v1 confirmation MUST be blocked on commit_txn -> 409
            r_stale = await client.post(
                f"/api/v1/agent/sessions/{ses1}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "commit_txn",
                    "arguments": {"confirmation_id": conf_v1},
                },
            )
            assert r_stale.status_code == 409

            # --- Part B: Policy Violation -> Speaker Confirms -> escalate_hitl ---
            ses2 = (await client.post("/api/v1/agent/sessions", headers=rep_h, json={})).json()["id"]
            await client.post(
                f"/api/v1/agent/sessions/{ses2}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "draft_or_update_transaction",
                    "arguments": {"retailer_id": "KV-RET-003", "cash_received": 500, "return_amount": 0, "return_type": "none"},
                },
            )
            r_pol = await client.post(
                f"/api/v1/agent/sessions/{ses2}/events",
                headers=rep_h,
                json={"event_type": "TOOL_CALL", "tool_name": "check_policy", "arguments": {}},
            )
            assert r_pol.json()["tool_result"]["data"]["decision"] == "REQUIRES_APPROVAL"
            assert r_pol.json()["session"]["session_status"] == "AWAITING_CONFIRMATION"

            # Escalating BEFORE explicit confirmation must fail -> 409 CONFIRMATION_REQUIRED
            r_unconf = await client.post(
                f"/api/v1/agent/sessions/{ses2}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "escalate_hitl",
                    "arguments": {"reason": "Lakshmi Traders over Odoo credit limit"},
                },
            )
            assert r_unconf.status_code == 409
            assert r_unconf.json()["error"]["code"] == "CONFIRMATION_REQUIRED"

            # Speaker explicitly confirms while agent asks -> record_confirmation -> escalate_hitl succeeds
            r_conf_esc = await client.post(
                f"/api/v1/agent/sessions/{ses2}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "record_confirmation",
                    "arguments": {
                        "confirmation_text": "₹500 cash for Lakshmi Traders (escalate for manager approval)",
                        "expected_version": 1,
                    },
                },
            )
            assert r_conf_esc.status_code == 200
            esc_conf_id = r_conf_esc.json()["tool_result"]["data"]["confirmation"]["id"]

            r_esc = await client.post(
                f"/api/v1/agent/sessions/{ses2}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "escalate_hitl",
                    "arguments": {
                        "confirmation_id": esc_conf_id,
                        "reason": "Lakshmi Traders over Odoo credit limit",
                    },
                },
            )
            assert r_esc.status_code == 200
            assert r_esc.json()["session"]["session_status"] == "AWAITING_MANAGER_APPROVAL"
            assert r_esc.json()["tool_result"]["data"]["assigned_manager_id"] == mgr.id


# ---------------------------------------------------------------------------
# 3. Governance Security: Allowlist, RBAC, Session Hijack, Expiration & Timeout
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_gateway_security_blocks_unauthorized_tools_hijack_expiry_and_timeout(tmp_path: Path) -> None:
    db_file = tmp_path / "f07_sec.db"
    _seed_user(db_file, email="rep1@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    _seed_user(db_file, email="rep2@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    _seed_user(db_file, email="mgr@dist.in", role=UserRole.SALES_MANAGER)
    _seed_user(db_file, email="aud@dist.in", role=UserRole.AUDITOR)

    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f07-sec-secret-key-at-least-32-bytes-long",
        agent_session_ttl_minutes=60,
        agent_tool_timeout_seconds=1,
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            rep1_h = await _login(client, "rep1@dist.in")
            rep2_h = await _login(client, "rep2@dist.in")
            mgr_h = await _login(client, "mgr@dist.in")
            aud_h = await _login(client, "aud@dist.in")

            # Manager & Auditor CANNOT start rep voice sessions -> 403
            assert (await client.post("/api/v1/agent/sessions", headers=mgr_h, json={})).status_code == 403
            assert (await client.post("/api/v1/agent/sessions", headers=aud_h, json={})).status_code == 403

            ses_id = (await client.post("/api/v1/agent/sessions", headers=rep1_h, json={})).json()["id"]

            # 1. Unregistered tool name blocked -> 403 TOOL_NOT_ALLOWED + audit event
            r_bad_tool = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep1_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "override_credit_limit",
                    "arguments": {"retailer_id": "KV-RET-003", "credit_limit": 999999},
                },
            )
            assert r_bad_tool.status_code == 403
            assert r_bad_tool.json()["error"]["code"] == "TOOL_NOT_ALLOWED"
            blocked_audits = await client.get("/api/v1/audit/events?event_type=AGENT_TOOL_BLOCKED", headers=aud_h)
            assert blocked_audits.json()["count"] == 1

            # 2. Unassigned retailer blocked -> 403
            r_unassigned = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep1_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "get_retailer_ledger",
                    "arguments": {"retailer_id": "KV-RET-003"},
                },
            )
            assert r_unassigned.status_code == 403

            # 3. Cross-user session hijack blocked -> 403
            assert (
                await client.post(
                    f"/api/v1/agent/sessions/{ses_id}/events",
                    headers=rep2_h,
                    json={"event_type": "STATE_TRANSITION", "target_state": "LISTENING"},
                )
            ).status_code == 403
            assert (await client.post(f"/api/v1/agent/sessions/{ses_id}/close", headers=rep2_h)).status_code == 403

            # 4. Manager CAN list distributor sessions
            assert (await client.get("/api/v1/agent/sessions", headers=mgr_h)).json()["count"] == 1

            # 5. Tool timeout -> 504 TOOL_TIMEOUT
            orig_ledger = adapter.get_retailer_ledger

            def _slow_ledger(rid: str, **kw):
                time.sleep(1.6)
                return orig_ledger(rid, **kw)

            adapter.get_retailer_ledger = _slow_ledger
            r_timeout = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep1_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "get_retailer_ledger",
                    "arguments": {"retailer_id": "KV-RET-001"},
                },
            )
            assert r_timeout.status_code == 504
            assert r_timeout.json()["error"]["code"] == "TOOL_TIMEOUT"
            adapter.get_retailer_ledger = orig_ledger

            # 6. Expired session -> 409
            stored = app.state.persistence.operational.get_session(ses_id)
            stored.context_metadata["last_activity_at"] = (
                datetime.now(timezone.utc) - timedelta(minutes=90)
            ).isoformat()
            app.state.persistence.operational.update_session(stored)

            r_exp = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep1_h,
                json={"event_type": "STATE_TRANSITION", "target_state": "LISTENING"},
            )
            assert r_exp.status_code == 409


# ---------------------------------------------------------------------------
# 4. Post-Commit Immutability & Manager-Approved In-Place Amendment (₹20K -> ₹2K)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_post_commit_immutability_and_manager_approved_in_place_amendment(tmp_path: Path) -> None:
    db_file = tmp_path / "f07_amendment.db"
    _seed_user(db_file, email="rep@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    mgr = _seed_user(db_file, email="mgr@dist.in", role=UserRole.SALES_MANAGER)
    _seed_user(db_file, email="aud@dist.in", role=UserRole.AUDITOR)

    adapter, fake_obj = _make_adapter()
    # Give Kumar Stores ₹30,000 initial balance so ₹20,000 -> ₹2,000 balance math is exact
    fake_obj.partners[0]["credit"] = 30000.0

    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f07-amend-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            rep_h = await _login(client, "rep@dist.in")
            mgr_h = await _login(client, "mgr@dist.in")
            aud_h = await _login(client, "aud@dist.in")

            # 1. Rep commits ₹20,000 cash via Voice Gateway -> COMPLETED (PAY:100, balance 30,000 -> 10,000)
            ses_id = (await client.post("/api/v1/agent/sessions", headers=rep_h, json={})).json()["id"]
            r_dr = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "draft_or_update_transaction",
                    "arguments": {
                        "retailer_id": "KV-RET-001",
                        "cash_received": 20000,
                        "return_amount": 0,
                        "return_type": "none",
                    },
                },
            )
            txn_id = r_dr.json()["tool_result"]["data"]["transaction"]["id"]
            await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={"event_type": "TOOL_CALL", "tool_name": "check_policy", "arguments": {}},
            )
            conf_id = (
                await client.post(
                    f"/api/v1/agent/sessions/{ses_id}/events",
                    headers=rep_h,
                    json={
                        "event_type": "TOOL_CALL",
                        "tool_name": "record_confirmation",
                        "arguments": {"confirmation_text": "₹20,000 cash from Kumar Stores", "expected_version": 1},
                    },
                )
            ).json()["tool_result"]["data"]["confirmation"]["id"]
            r_cmt = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "commit_txn",
                    "arguments": {"transaction_id": txn_id, "confirmation_id": conf_id},
                },
            )
            assert r_cmt.status_code == 200
            orig_erp_id = r_cmt.json()["tool_result"]["data"]["erp_result"]["erp_transaction_id"]
            assert len(fake_obj.payments) == 1
            assert fake_obj.payments[0]["amount"] == 20000.0
            assert fake_obj.partners[0]["credit"] == 10000.0

            # 2. Rep says "Wait, it wasn't 20K, it was 2K!"
            # Calling draft_or_update_transaction WITHOUT start_new_transaction=True MUST BE BLOCKED (409)
            # and MUST NOT silently append a second payment!
            r_blocked = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "draft_or_update_transaction",
                    "arguments": {
                        "retailer_id": "KV-RET-001",
                        "cash_received": 2000,
                        "return_amount": 0,
                        "return_type": "none",
                    },
                },
            )
            assert r_blocked.status_code == 409
            assert "request_committed_amendment" in r_blocked.json()["error"]["message"]
            assert len(fake_obj.payments) == 1  # Zero duplicate Odoo payments!

            # 3. Rep raises Manager-Approved Post-Commit Amendment via Voice Tool
            r_req = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "request_committed_amendment",
                    "arguments": {
                        "proposed_cash_received": 2000,
                        "proposed_return_amount": 0,
                        "proposed_return_type": "none",
                        "reason": "Entered 20,000 by mistake; actual cash collected was 2,000",
                    },
                },
            )
            assert r_req.status_code == 200
            assert r_req.json()["session"]["session_status"] == "AWAITING_MANAGER_APPROVAL"
            exc_data = r_req.json()["tool_result"]["data"]
            assert exc_data["exception_type"] == "POST_COMMIT_AMENDMENT"
            assert exc_data["assigned_manager_id"] == mgr.id
            assert exc_data["proposed_amendment"]["proposed_cash_received"] == "2000.00"
            exc1_id = exc_data["id"]

            # Committed transaction is STILL untouched at ₹20,000 until manager acts
            assert fake_obj.payments[0]["amount"] == 20000.0

            # 4. Manager REJECTS first request -> original ₹20,000 record MUST stay COMPLETED & untouched!
            r_rej = await client.post(
                f"/api/v1/approvals/{exc1_id}/reject",
                headers=mgr_h,
                json={"comment": "Need confirmation photo of receipt first"},
            )
            assert r_rej.status_code == 200
            assert r_rej.json()["exception"]["approval_status"] == "REJECTED"
            assert r_rej.json()["transaction"]["transaction_status"] == "COMPLETED"
            assert Decimal(r_rej.json()["transaction"]["cash_received"]) == Decimal("20000.00")
            assert fake_obj.payments[0]["amount"] == 20000.0

            # 5. Rep resubmits amendment via UI REST endpoint -> Manager APPROVES!
            r_ui_req = await client.post(
                "/api/v1/approvals/amendment-request",
                headers=rep_h,
                json={
                    "transaction_id": txn_id,
                    "proposed_cash_received": "2000.00",
                    "proposed_return_amount": "0.00",
                    "proposed_return_type": "none",
                    "reason": "Receipt verified; actual cash was ₹2,000",
                },
            )
            assert r_ui_req.status_code == 201
            exc2_id = r_ui_req.json()["id"]

            r_app = await client.post(
                f"/api/v1/approvals/{exc2_id}/approve",
                headers=mgr_h,
                json={"comment": "Verified receipt, amending actual ERP row to ₹2,000"},
            )
            assert r_app.status_code == 200
            app_body = r_app.json()
            assert app_body["exception"]["approval_status"] == "APPROVED"
            assert app_body["transaction"]["id"] == txn_id
            assert app_body["transaction"]["transaction_status"] == "COMPLETED"
            assert Decimal(app_body["transaction"]["cash_received"]) == Decimal("2000.00")
            assert app_body["transaction"]["transaction_version"] == 2
            assert app_body["transaction"]["external_erp_transaction_id"] == orig_erp_id

            # Verify exact same Odoo payment row updated in-place as Paid, notes synced to Odoo Memo, & balance 10,000 -> 28,000!
            assert len(fake_obj.payments) == 1
            assert fake_obj.payments[0]["amount"] == 2000.0
            assert fake_obj.payments[0]["state"] == "paid"
            assert "Verified receipt" in (app_body["transaction"]["notes"] or "")
            assert "Verified receipt" in fake_obj.payments[0]["memo"]
            assert fake_obj.partners[0]["credit"] == 28000.0

            # Verify audit trail recorded COMMITTED_TRANSACTION_AMENDED + hash chain intact!
            aud_amend = await client.get(
                "/api/v1/audit/events?event_type=COMMITTED_TRANSACTION_AMENDED", headers=aud_h
            )
            assert aud_amend.json()["count"] == 1
            assert (await client.get("/api/v1/audit/verify", headers=aud_h)).json()["intact"] is True

            # 6. Explicitly starting a brand-new collection with start_new_transaction=True DOES work!
            r_new = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "draft_or_update_transaction",
                    "arguments": {
                        "retailer_id": "KV-RET-001",
                        "cash_received": 1500,
                        "return_amount": 0,
                        "return_type": "none",
                        "start_new_transaction": True,
                    },
                },
            )
            assert r_new.status_code == 200
            assert r_new.json()["tool_result"]["data"]["action"] == "created"
            assert r_new.json()["tool_result"]["data"]["transaction"]["id"] != txn_id


# ---------------------------------------------------------------------------
# 5. Live Product Catalog & Governed Sales Order Workflow (Stock + Credit Limit)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sales_order_voice_gateway_stock_credit_policy_and_odoo_commit(tmp_path: Path) -> None:
    db_file = tmp_path / "f07_sales_order.db"
    _seed_user(db_file, email="rep@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    _seed_user(db_file, email="mgr@dist.in", role=UserRole.SALES_MANAGER)

    adapter, fake_obj = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f07-sales-order-secret-key-at-least-32-bytes",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            rep_h = await _login(client, "rep@dist.in")

            # 1. REST product catalog endpoint returns live Odoo SKUs & stock
            r_prods = await client.get("/api/v1/products?search=Atta", headers=rep_h)
            assert r_prods.status_code == 200
            assert r_prods.json()["count"] == 1
            assert r_prods.json()["products"][0]["sku"] == "KV-PROD-001"

            # 2. Voice session: search_products -> draft SALES_ORDER -> check_policy -> confirm -> commit
            ses_id = (await client.post("/api/v1/agent/sessions", headers=rep_h, json={})).json()["id"]
            r_sp = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={"event_type": "TOOL_CALL", "tool_name": "search_products", "arguments": {"query": "Atta"}},
            )
            assert r_sp.status_code == 200
            assert r_sp.json()["tool_result"]["data"]["count"] == 1

            r_dr = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "draft_or_update_transaction",
                    "arguments": {
                        "retailer_id": "KV-RET-001",
                        "cash_received": 0,
                        "return_amount": 0,
                        "return_type": "none",
                        "order_items": [
                            {"product_identifier": "KV-PROD-001", "quantity": 5},
                            {"product_identifier": "Tata Salt", "quantity": 10},
                        ],
                        "notes": "Weekly restock order",
                    },
                },
            )
            assert r_dr.status_code == 200
            txn_data = r_dr.json()["tool_result"]["data"]["transaction"]
            assert txn_data["transaction_type"] == "SALES_ORDER"
            assert Decimal(txn_data["order_total"]) == Decimal("1680.00")
            assert len(txn_data["order_items"]) == 2
            txn_id = txn_data["id"]

            r_pol = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={"event_type": "TOOL_CALL", "tool_name": "check_policy", "arguments": {}},
            )
            assert r_pol.status_code == 200
            assert r_pol.json()["tool_result"]["data"]["decision"] == "ALLOWED"
            assert Decimal(r_pol.json()["tool_result"]["data"]["projected_outstanding_balance"]) == Decimal("20180.00")

            conf_id = (
                await client.post(
                    f"/api/v1/agent/sessions/{ses_id}/events",
                    headers=rep_h,
                    json={
                        "event_type": "TOOL_CALL",
                        "tool_name": "record_confirmation",
                        "arguments": {
                            "confirmation_text": "Kumar Stores Sales Order: 5 Aashirvaad Atta + 10 Tata Salt = ₹1,680",
                            "expected_version": 1,
                        },
                    },
                )
            ).json()["tool_result"]["data"]["confirmation"]["id"]

            r_cmt = await client.post(
                f"/api/v1/agent/sessions/{ses_id}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "commit_txn",
                    "arguments": {"transaction_id": txn_id, "confirmation_id": conf_id},
                },
            )
            assert r_cmt.status_code == 200
            erp_res = r_cmt.json()["tool_result"]["data"]["erp_result"]
            assert erp_res["erp_transaction_id"].startswith("SO:")
            assert erp_res["delivery_state"] == "done"
            assert erp_res["invoice_erp_id"].startswith("INV:")
            assert Decimal(erp_res["updated_outstanding_balance"]) == Decimal("20180.00")
            assert len(fake_obj.sale_orders) == 1
            assert fake_obj.sale_orders[0]["state"] == "sale"
            assert fake_obj.sale_orders[0]["invoice_status"] == "invoiced"
            assert fake_obj.pickings[0]["state"] == "done"
            assert fake_obj.sale_orders[0]["client_order_ref"].startswith("Weekly restock order | KV:")

            # 3. Stock shortage + credit limit overage trigger REQUIRES_APPROVAL (HITL)!
            r_big = await client.post(
                "/api/v1/transactions/draft",
                headers=rep_h,
                json={
                    "retailer_id": "KV-RET-001",
                    "order_items": [{"product": "KV-PROD-001", "quantity": 150}],
                    "notes": "Bulk festival order",
                },
            )
            assert r_big.status_code == 201
            big_id = r_big.json()["id"]
            r_big_val = await client.post(f"/api/v1/transactions/{big_id}/validate", headers=rep_h)
            assert r_big_val.status_code == 200
            val_body = r_big_val.json()["validation"]
            assert val_body["decision"] == "REQUIRES_APPROVAL"
            policy_ids = {v["policy_id"] for v in val_body["violated_policies"]}
            assert "ODOO_CREDIT_LIMIT" in policy_ids
            assert "ODOO_STOCK_SHORTAGE" in policy_ids

            # 4. Cross-session resume of a CONFIRMED-but-uncommitted Sales Order (leaving /voice tab and returning)
            ses_a = (await client.post("/api/v1/agent/sessions", headers=rep_h, json={})).json()["id"]
            r_uncomm = await client.post(
                f"/api/v1/agent/sessions/{ses_a}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "draft_or_update_transaction",
                    "arguments": {
                        "retailer_id": "KV-RET-001",
                        "cash_received": 0,
                        "return_amount": 0,
                        "return_type": "none",
                        "order_items": [{"product_identifier": "KV-PROD-002", "quantity": 5}],
                        "notes": "Morning delivery",
                    },
                },
            )
            uncomm_id = r_uncomm.json()["tool_result"]["data"]["transaction"]["id"]
            await client.post(
                f"/api/v1/agent/sessions/{ses_a}/events",
                headers=rep_h,
                json={"event_type": "TOOL_CALL", "tool_name": "check_policy", "arguments": {}},
            )
            uncomm_conf_id = (
                await client.post(
                    f"/api/v1/agent/sessions/{ses_a}/events",
                    headers=rep_h,
                    json={
                        "event_type": "TOOL_CALL",
                        "tool_name": "record_confirmation",
                        "arguments": {"confirmation_text": "5 Tata Salt = ₹140", "expected_version": 1},
                    },
                )
            ).json()["tool_result"]["data"]["confirmation"]["id"]
            # Rep accidentally leaves /voice tab -> session closes before commit
            await client.post(f"/api/v1/agent/sessions/{ses_a}/close", headers=rep_h)

            # Rep opens a brand-new voice session -> recalls & resumes the CONFIRMED order and commits it!
            ses_b = (await client.post("/api/v1/agent/sessions", headers=rep_h, json={})).json()["id"]
            r_list = await client.post(
                f"/api/v1/agent/sessions/{ses_b}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "list_my_transactions",
                    "arguments": {"pending_only": True, "resume_transaction_id": uncomm_id},
                },
            )
            assert r_list.status_code == 200
            list_data = r_list.json()["tool_result"]["data"]
            assert list_data["resumed_transaction"]["id"] == uncomm_id
            assert list_data["resumed_transaction"]["transaction_status"] == "CONFIRMED"
            assert list_data["resumed_confirmation"]["id"] == uncomm_conf_id

            # Now commit directly in Session B without recreating a duplicate order!
            r_resume_cmt = await client.post(
                f"/api/v1/agent/sessions/{ses_b}/events",
                headers=rep_h,
                json={
                    "event_type": "TOOL_CALL",
                    "tool_name": "commit_txn",
                    "arguments": {"confirmation_id": uncomm_conf_id},
                },
            )
            assert r_resume_cmt.status_code == 200
            assert r_resume_cmt.json()["tool_result"]["data"]["transaction"]["id"] == uncomm_id
            assert len(fake_obj.sale_orders) == 2  # Original SO + this resumed SO, zero duplicate!

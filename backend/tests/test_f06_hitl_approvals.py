"""Automated unit and API tests for F06: HITL Exception Routing & Manager Approval Workflow."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.core.config import Settings
from app.main import create_app
from app.models.entities import PolicyRule, User
from app.models.enums import ApprovalRequirement, PolicyType, UserRole
from app.persistence.factory import create_persistence_bundle
from app.security.passwords import hash_password
from tests.test_f03_odoo_erp import _make_adapter


def _seed_user(
    db_path: Path,
    *,
    email: str,
    role: UserRole,
    distributor: str = "dist_01",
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
                password_hash=hash_password("HitlPass#2026"),
                role=role,
                assigned_distributor=distributor,
                assigned_retailer_ids=retailers or [],
            )
        )
    finally:
        bundle.close()


def _seed_policy(
    db_path: Path,
    *,
    name: str,
    policy_type: PolicyType,
    limit: Decimal,
    requirement: ApprovalRequirement,
) -> PolicyRule:
    cfg = Settings(_env_file=None, data_backend="sqlite", sqlite_db_path=str(db_path))
    bundle = create_persistence_bundle(cfg)
    bundle.initialize()
    try:
        return bundle.operational.create_policy_rule(
            PolicyRule(
                policy_name=name,
                policy_type=policy_type,
                configured_limit=limit,
                approval_requirement=requirement,
            )
        )
    finally:
        bundle.close()


async def _login(client: httpx.AsyncClient, email: str) -> dict[str, str]:
    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": "HitlPass#2026"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


# ---------------------------------------------------------------------------
# 1. Full HITL Approval Workflow (auto_commit=False default -> Rep Commits)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_hitl_escalation_approval_notification_and_controlled_commit(tmp_path: Path) -> None:
    db_file = tmp_path / "f06_hitl_flow.db"
    _seed_user(db_file, email="rep@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-003"])
    mgr = _seed_user(db_file, email="mgr@dist.in", role=UserRole.SALES_MANAGER)
    _seed_user(db_file, email="aud@dist.in", role=UserRole.AUDITOR)

    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f06-hitl-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            rep_h = await _login(client, "rep@dist.in")
            mgr_h = await _login(client, "mgr@dist.in")
            aud_h = await _login(client, "aud@dist.in")

            # 1. Rep drafts ₹1,000 cash for Lakshmi Traders (KV-RET-003 on CREDIT_HOLD 26,900 > 25,000)
            txn_id = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=rep_h,
                    json={"retailer_id": "KV-RET-003", "cash_received": "1000.00"},
                )
            ).json()["id"]

            r_val = await client.post(f"/api/v1/transactions/{txn_id}/validate", headers=rep_h)
            assert r_val.json()["validation"]["decision"] == "REQUIRES_APPROVAL"

            conf_id = (
                await client.post(
                    f"/api/v1/transactions/{txn_id}/confirm",
                    headers=rep_h,
                    json={"confirmation_text": "₹1,000 cash for Lakshmi Traders"},
                )
            ).json()["confirmation"]["id"]

            # Direct commit BEFORE approval MUST fail -> 409 POLICY_VIOLATION
            assert (
                await client.post(
                    f"/api/v1/transactions/{txn_id}/commit",
                    headers=rep_h,
                    json={"confirmation_id": conf_id},
                )
            ).status_code == 409

            # 2. Escalate to HITL
            r_esc = await client.post(
                "/api/v1/approvals/escalate",
                headers=rep_h,
                json={"transaction_id": txn_id, "reason": "Retailer is on credit hold"},
            )
            assert r_esc.status_code == 201
            exc_id = r_esc.json()["id"]
            assert r_esc.json()["assigned_manager_id"] == mgr.id
            assert r_esc.json()["approval_status"] == "PENDING"

            # Idempotent escalate returns same pending exception
            r_esc_dup = await client.post(
                "/api/v1/approvals/escalate",
                headers=rep_h,
                json={"transaction_id": txn_id},
            )
            assert r_esc_dup.json()["id"] == exc_id

            # 3. Manager received notification & inspects enriched detail (live Odoo ledger)
            mgr_notifs = await client.get("/api/v1/notifications?unread_only=true", headers=mgr_h)
            assert mgr_notifs.status_code == 200
            assert mgr_notifs.json()["unread_count"] == 1

            r_detail = await client.get(f"/api/v1/approvals/{exc_id}", headers=mgr_h)
            assert r_detail.status_code == 200
            assert r_detail.json()["ledger"]["account_status"] == "CREDIT_HOLD"
            assert Decimal(r_detail.json()["ledger"]["credit_overage"]) == Decimal("1900.00")

            # 4. Manager approves with auto_commit=False (default) -> APPROVED, NOT silently committed!
            r_app = await client.post(
                f"/api/v1/approvals/{exc_id}/approve",
                headers=mgr_h,
                json={"comment": "Approved partial cash collection for overdue account"},
            )
            assert r_app.status_code == 200
            assert r_app.json()["exception"]["approval_status"] == "APPROVED"
            assert r_app.json()["transaction"]["transaction_status"] == "APPROVED"
            assert r_app.json()["erp_result"] is None

            # 5. Rep receives notification & marks read
            rep_notifs = await client.get("/api/v1/notifications", headers=rep_h)
            assert rep_notifs.json()["unread_count"] == 1
            notif_id = rep_notifs.json()["notifications"][0]["id"]
            assert (await client.post(f"/api/v1/notifications/{notif_id}/read", headers=rep_h)).json()["read"] is True
            # Another user cannot mark rep's notification read -> 403
            assert (await client.post(f"/api/v1/notifications/{notif_id}/read", headers=mgr_h)).status_code == 403

            # 6. Rep commits approved transaction -> succeeds in Odoo! Balance drops 26,900 -> 25,900
            r_commit = await client.post(
                f"/api/v1/transactions/{txn_id}/commit",
                headers=rep_h,
                json={"confirmation_id": conf_id},
            )
            assert r_commit.status_code == 200
            assert r_commit.json()["transaction"]["transaction_status"] == "COMPLETED"
            assert Decimal(r_commit.json()["erp_result"]["updated_outstanding_balance"]) == Decimal("25900.00")

            # 7. Audit hash chain remains 100% intact across entire HITL lifecycle
            r_verify = await client.get("/api/v1/audit/verify", headers=aud_h)
            assert r_verify.status_code == 200
            assert r_verify.json()["intact"] is True


# ---------------------------------------------------------------------------
# 2. Explicit auto_commit=True Execution & Confirmation Guard
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_hitl_approve_with_explicit_auto_commit(tmp_path: Path) -> None:
    db_file = tmp_path / "f06_autocommit.db"
    _seed_user(db_file, email="rep@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    _seed_user(db_file, email="mgr@dist.in", role=UserRole.SALES_MANAGER)
    _seed_policy(
        db_file,
        name="Damaged Return Cap",
        policy_type=PolicyType.RETURN_CAP,
        limit=Decimal("1500.00"),
        requirement=ApprovalRequirement.MANAGER_APPROVAL,
    )

    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f06-auto-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            rep_h = await _login(client, "rep@dist.in")
            mgr_h = await _login(client, "mgr@dist.in")

            # Draft ₹2,000 damaged return (exceeds ₹1,500 cap) -> validate
            txn_id = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=rep_h,
                    json={
                        "retailer_id": "KV-RET-001",
                        "return_amount": "2000.00",
                        "return_type": "damaged_goods",
                    },
                )
            ).json()["id"]
            await client.post(f"/api/v1/transactions/{txn_id}/validate", headers=rep_h)

            # Escalating BEFORE rep confirmation MUST fail -> 409 CONFIRMATION_REQUIRED
            r_unconf_esc = await client.post(
                "/api/v1/approvals/escalate", headers=rep_h, json={"transaction_id": txn_id}
            )
            assert r_unconf_esc.status_code == 409
            assert r_unconf_esc.json()["error"]["code"] == "CONFIRMATION_REQUIRED"

            # Rep confirms v1 -> escalate succeeds
            await client.post(
                f"/api/v1/transactions/{txn_id}/confirm",
                headers=rep_h,
                json={"confirmation_text": "₹2,000 damaged return for Kumar Stores", "expected_version": 1},
            )
            exc_id = (
                await client.post("/api/v1/approvals/escalate", headers=rep_h, json={"transaction_id": txn_id})
            ).json()["id"]

            # Rep edits draft to v2 (invalidating v1 confirmation): manager auto_commit=True MUST fail -> 409 CONFIRMATION_REQUIRED
            await client.patch(
                f"/api/v1/transactions/{txn_id}",
                headers=rep_h,
                json={"return_amount": "2000.00", "return_type": "damaged_goods", "notes": "Updated carton note"},
            )
            await client.post(f"/api/v1/transactions/{txn_id}/validate", headers=rep_h)

            r_no_conf = await client.post(
                f"/api/v1/approvals/{exc_id}/approve",
                headers=mgr_h,
                json={"comment": "Approve & commit", "auto_commit": True},
            )
            assert r_no_conf.status_code == 409
            assert r_no_conf.json()["error"]["code"] == "CONFIRMATION_REQUIRED"

            # Rep confirms v2 -> Manager approves with explicit auto_commit=True -> commits to Odoo!
            await client.post(
                f"/api/v1/transactions/{txn_id}/confirm",
                headers=rep_h,
                json={"confirmation_text": "₹2,000 damaged return for Kumar Stores v2", "expected_version": 2},
            )
            r_auto = await client.post(
                f"/api/v1/approvals/{exc_id}/approve",
                headers=mgr_h,
                json={"comment": "Verified damaged carton photo; authorized immediate commit", "auto_commit": True},
            )
            assert r_auto.status_code == 200
            assert r_auto.json()["transaction"]["transaction_status"] == "COMPLETED"
            assert r_auto.json()["erp_result"]["erp_transaction_id"].startswith("RET:")
            assert Decimal(r_auto.json()["erp_result"]["updated_outstanding_balance"]) == Decimal("16500.00")


# ---------------------------------------------------------------------------
# 3. Rejection Path, Scope Enforcement & Unauthorized Role Blocks
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_hitl_rejection_and_strict_manager_scope_security(tmp_path: Path) -> None:
    db_file = tmp_path / "f06_security.db"
    _seed_user(db_file, email="rep@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001", "KV-RET-003"])
    mgr1 = _seed_user(db_file, email="mgr1@dist.in", role=UserRole.SALES_MANAGER, distributor="dist_01")
    _seed_user(db_file, email="mgr2@dist.in", role=UserRole.SALES_MANAGER, distributor="dist_01")
    _seed_user(db_file, email="other_mgr@dist2.in", role=UserRole.SALES_MANAGER, distributor="dist_02")
    _seed_user(db_file, email="admin@dist.in", role=UserRole.DISTRIBUTOR_ADMIN, distributor="dist_01")
    _seed_user(db_file, email="aud@dist.in", role=UserRole.AUDITOR, distributor="dist_01")
    _seed_policy(
        db_file,
        name="Hard Block Limit",
        policy_type=PolicyType.APPROVAL_THRESHOLD,
        limit=Decimal("40000.00"),
        requirement=ApprovalRequirement.BLOCK,
    )

    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f06-sec-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            rep_h = await _login(client, "rep@dist.in")
            mgr1_h = await _login(client, "mgr1@dist.in")
            mgr2_h = await _login(client, "mgr2@dist.in")
            other_mgr_h = await _login(client, "other_mgr@dist2.in")
            admin_h = await _login(client, "admin@dist.in")
            aud_h = await _login(client, "aud@dist.in")

            # Hard-blocked txn CANNOT be escalated -> 409
            blk_txn = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=rep_h,
                    json={"retailer_id": "KV-RET-001", "cash_received": "45000.00"},
                )
            ).json()["id"]
            assert (
                await client.post("/api/v1/approvals/escalate", headers=rep_h, json={"transaction_id": blk_txn})
            ).status_code == 409

            # Escalate valid CREDIT_HOLD txn explicitly to mgr1
            txn_id = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=rep_h,
                    json={"retailer_id": "KV-RET-003", "cash_received": "500.00"},
                )
            ).json()["id"]
            await client.post(f"/api/v1/transactions/{txn_id}/validate", headers=rep_h)
            conf_id = (
                await client.post(
                    f"/api/v1/transactions/{txn_id}/confirm",
                    headers=rep_h,
                    json={"confirmation_text": "₹500 cash for Lakshmi Traders"},
                )
            ).json()["confirmation"]["id"]
            exc_id = (
                await client.post(
                    "/api/v1/approvals/escalate",
                    headers=rep_h,
                    json={"transaction_id": txn_id, "assigned_manager_id": mgr1.id},
                )
            ).json()["id"]

            # Unauthorized actors CANNOT approve/reject -> all 403!
            for headers in (rep_h, admin_h, aud_h, mgr2_h, other_mgr_h):
                resp = await client.post(
                    f"/api/v1/approvals/{exc_id}/approve",
                    headers=headers,
                    json={"comment": "Unauthorized attempt"},
                )
                assert resp.status_code == 403

            # Missing/short comment -> 422
            assert (
                await client.post(f"/api/v1/approvals/{exc_id}/reject", headers=mgr1_h, json={"comment": "no"})
            ).status_code == 422

            # Assigned mgr1 rejects with valid reason -> REJECTED + rep notified
            r_rej = await client.post(
                f"/api/v1/approvals/{exc_id}/reject",
                headers=mgr1_h,
                json={"comment": "Must collect at least ₹2,000 before clearing credit hold"},
            )
            assert r_rej.status_code == 200
            assert r_rej.json()["exception"]["approval_status"] == "REJECTED"
            assert r_rej.json()["transaction"]["transaction_status"] == "REJECTED"

            # Double-deciding already rejected exception -> 409
            assert (
                await client.post(
                    f"/api/v1/approvals/{exc_id}/approve",
                    headers=mgr1_h,
                    json={"comment": "Changed mind"},
                )
            ).status_code == 409

            # Rep attempting to commit rejected transaction -> 409
            assert (
                await client.post(
                    f"/api/v1/transactions/{txn_id}/commit",
                    headers=rep_h,
                    json={"confirmation_id": conf_id},
                )
            ).status_code == 409

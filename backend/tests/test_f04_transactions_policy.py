"""Automated unit and API tests for F04: Transaction Lifecycle, Policy Engine & Confirmation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import ERPIntegrationError
from app.main import create_app
from app.models.entities import PolicyRule, User
from app.models.enums import (
    ApprovalRequirement,
    ConfirmationStatus,
    PolicyType,
    ReturnType,
    TransactionStatus,
    UserRole,
)
from app.persistence.factory import create_persistence_bundle
from app.security.passwords import hash_password
from tests.test_f03_odoo_erp import _make_adapter


def _seed_user(db_path: Path, *, email: str, role: UserRole, retailers: list[str]) -> User:
    cfg = Settings(_env_file=None, data_backend="sqlite", sqlite_db_path=str(db_path))
    bundle = create_persistence_bundle(cfg)
    bundle.initialize()
    try:
        return bundle.operational.create_user(
            User(
                name=f"User {email}",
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


def _seed_policy(
    db_path: Path,
    *,
    name: str,
    policy_type: PolicyType,
    limit: Decimal,
    requirement: ApprovalRequirement = ApprovalRequirement.MANAGER_APPROVAL,
    role: UserRole | None = None,
    scope: str = "ALL",
) -> PolicyRule:
    cfg = Settings(_env_file=None, data_backend="sqlite", sqlite_db_path=str(db_path))
    bundle = create_persistence_bundle(cfg)
    bundle.initialize()
    try:
        return bundle.operational.create_policy_rule(
            PolicyRule(
                policy_name=name,
                policy_type=policy_type,
                applicable_role=role,
                retailer_scope=scope,
                configured_limit=limit,
                approval_requirement=requirement,
            )
        )
    finally:
        bundle.close()


async def _login(client: httpx.AsyncClient, email: str) -> str:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "TestPass#2026"},
    )
    assert resp.status_code == 200
    return resp.json()["access_token"]


# ---------------------------------------------------------------------------
# 1. Full Happy Path + Idempotent Replay + Post-Commit Immutability
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_transaction_full_lifecycle_idempotent_commit_and_immutability(tmp_path: Path) -> None:
    db_file = tmp_path / "f04_happy.db"
    _seed_user(db_file, email="rep1@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    adapter, fake_obj = _make_adapter()

    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f04-test-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok = await _login(client, "rep1@dist.in")
            headers = {"Authorization": f"Bearer {tok}"}

            # 1. Draft combined ₹10,000 cash + ₹2,000 damaged goods return for Kumar Stores
            r_draft = await client.post(
                "/api/v1/transactions/draft",
                headers=headers,
                json={
                    "retailer_id": "KV-RET-001",
                    "cash_received": "10000.00",
                    "return_amount": "2000.00",
                    "return_type": "damaged_goods",
                    "idempotency_key": "idem_happy_001",
                    "notes": "Cash + damaged biscuit carton",
                },
            )
            assert r_draft.status_code == 201
            txn = r_draft.json()
            txn_id = txn["id"]
            assert txn["transaction_type"] == "COMBINED_PAYMENT_AND_RETURN"
            assert txn["transaction_version"] == 1
            assert txn["transaction_status"] == "DRAFT"

            # 2. Validate against live Odoo ledger
            r_val = await client.post(f"/api/v1/transactions/{txn_id}/validate", headers=headers)
            assert r_val.status_code == 200
            assert r_val.json()["validation"]["decision"] == "ALLOWED"
            assert Decimal(r_val.json()["validation"]["projected_outstanding_balance"]) == Decimal("6500.00")
            assert r_val.json()["transaction"]["transaction_status"] == "AWAITING_CONFIRMATION"

            # 3. Confirm read-back bound to v1
            r_conf = await client.post(
                f"/api/v1/transactions/{txn_id}/confirm",
                headers=headers,
                json={
                    "confirmation_text": "₹10,000 cash and ₹2,000 damaged return for Kumar Stores",
                    "expected_version": 1,
                },
            )
            assert r_conf.status_code == 200
            conf_id = r_conf.json()["confirmation"]["id"]
            assert r_conf.json()["transaction"]["transaction_status"] == "CONFIRMED"

            # 4. Commit to Odoo ERP
            r_commit = await client.post(
                f"/api/v1/transactions/{txn_id}/commit",
                headers=headers,
                json={"confirmation_id": conf_id, "idempotency_key": "idem_happy_001"},
            )
            assert r_commit.status_code == 200
            commit_body = r_commit.json()
            assert commit_body["transaction"]["transaction_status"] == "COMPLETED"
            assert commit_body["transaction"]["external_erp_transaction_id"].startswith("COMB:PAY:")
            assert commit_body["erp_result"]["duplicate_prevented"] is False
            assert Decimal(commit_body["erp_result"]["updated_outstanding_balance"]) == Decimal("6500.00")
            create_count_after_first = len(fake_obj.create_calls)

            # 5. Duplicate commit replay -> idempotent, zero extra Odoo postings!
            r_replay = await client.post(
                f"/api/v1/transactions/{txn_id}/commit",
                headers=headers,
                json={"confirmation_id": conf_id, "idempotency_key": "idem_happy_001"},
            )
            assert r_replay.status_code == 200
            assert r_replay.json()["erp_result"]["duplicate_prevented"] is True
            assert len(fake_obj.create_calls) == create_count_after_first

            # 6. Committed transaction is immutable -> PATCH rejected with 409
            r_edit = await client.patch(
                f"/api/v1/transactions/{txn_id}",
                headers=headers,
                json={"cash_received": "15000.00"},
            )
            assert r_edit.status_code == 409


# ---------------------------------------------------------------------------
# 2. Mid-Workflow Correction Invalidates Prior Confirmation (Barge-In Rule)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_correction_bumps_version_and_invalidates_prior_confirmation(tmp_path: Path) -> None:
    db_file = tmp_path / "f04_correction.db"
    _seed_user(db_file, email="rep1@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    adapter, _ = _make_adapter()

    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f04-corr-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok = await _login(client, "rep1@dist.in")
            headers = {"Authorization": f"Bearer {tok}"}

            # Draft ₹10,000 -> validate -> confirm v1
            txn_id = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=headers,
                    json={"retailer_id": "KV-RET-001", "cash_received": "10000.00"},
                )
            ).json()["id"]
            assert (await client.post(f"/api/v1/transactions/{txn_id}/validate", headers=headers)).status_code == 200
            conf_v1 = (
                await client.post(
                    f"/api/v1/transactions/{txn_id}/confirm",
                    headers=headers,
                    json={"confirmation_text": "₹10,000 cash for Kumar Stores", "expected_version": 1},
                )
            ).json()["confirmation"]["id"]

            # Representative interrupts & corrects to ₹12,000!
            r_patch = await client.patch(
                f"/api/v1/transactions/{txn_id}",
                headers=headers,
                json={"cash_received": "12000.00"},
            )
            assert r_patch.status_code == 200
            assert r_patch.json()["transaction"]["transaction_version"] == 2
            assert r_patch.json()["transaction"]["transaction_status"] == "DRAFT"
            assert r_patch.json()["invalidated_confirmations"] == 1

            # Trying to commit with stale v1 confirmation MUST fail -> 409 CONFIRMATION_REQUIRED
            r_stale_commit = await client.post(
                f"/api/v1/transactions/{txn_id}/commit",
                headers=headers,
                json={"confirmation_id": conf_v1},
            )
            assert r_stale_commit.status_code == 409
            assert r_stale_commit.json()["error"]["code"] == "CONFIRMATION_REQUIRED"

            # Trying to confirm v2 with stale expected_version=1 MUST fail -> 409
            assert (await client.post(f"/api/v1/transactions/{txn_id}/validate", headers=headers)).status_code == 200
            r_stale_ver = await client.post(
                f"/api/v1/transactions/{txn_id}/confirm",
                headers=headers,
                json={"confirmation_text": "₹12,000 cash", "expected_version": 1},
            )
            assert r_stale_ver.status_code == 409

            # Confirm v2 and commit -> balance drops from 18,500 to 6,500!
            conf_v2 = (
                await client.post(
                    f"/api/v1/transactions/{txn_id}/confirm",
                    headers=headers,
                    json={"confirmation_text": "₹12,000 cash for Kumar Stores", "expected_version": 2},
                )
            ).json()["confirmation"]["id"]
            r_commit = await client.post(
                f"/api/v1/transactions/{txn_id}/commit",
                headers=headers,
                json={"confirmation_id": conf_v2},
            )
            assert r_commit.status_code == 200
            assert Decimal(r_commit.json()["erp_result"]["updated_outstanding_balance"]) == Decimal("6500.00")


# ---------------------------------------------------------------------------
# 3. Confirmation Bypass & Expiration Enforcement
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_confirmation_bypass_and_expiration_blocked(tmp_path: Path) -> None:
    db_file = tmp_path / "f04_bypass.db"
    _seed_user(db_file, email="rep1@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    adapter, _ = _make_adapter()

    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f04-bypass-secret-key-at-least-32-bytes-long",
        confirmation_ttl_minutes=15,
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok = await _login(client, "rep1@dist.in")
            headers = {"Authorization": f"Bearer {tok}"}

            txn_a = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=headers,
                    json={"retailer_id": "KV-RET-001", "cash_received": "1000.00"},
                )
            ).json()["id"]
            txn_b = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=headers,
                    json={"retailer_id": "KV-RET-001", "cash_received": "2000.00"},
                )
            ).json()["id"]

            await client.post(f"/api/v1/transactions/{txn_a}/validate", headers=headers)
            conf_a = (
                await client.post(
                    f"/api/v1/transactions/{txn_a}/confirm",
                    headers=headers,
                    json={"confirmation_text": "Confirm A"},
                )
            ).json()["confirmation"]["id"]

            # Using txn_a's confirmation to commit txn_b MUST fail -> 409
            r_cross = await client.post(
                f"/api/v1/transactions/{txn_b}/commit",
                headers=headers,
                json={"confirmation_id": conf_a},
            )
            assert r_cross.status_code == 409
            assert r_cross.json()["error"]["code"] == "CONFIRMATION_REQUIRED"

            # Expire conf_a artificially and try committing txn_a -> MUST fail 409 and mark EXPIRED
            stored_conf = app.state.persistence.operational.get_confirmation(conf_a)
            stored_conf.confirmed_at = datetime.now(timezone.utc) - timedelta(minutes=30)
            app.state.persistence.operational.update_confirmation(stored_conf)

            r_expired = await client.post(
                f"/api/v1/transactions/{txn_a}/commit",
                headers=headers,
                json={"confirmation_id": conf_a},
            )
            assert r_expired.status_code == 409
            assert app.state.persistence.operational.get_confirmation(conf_a).confirmation_status == ConfirmationStatus.EXPIRED


# ---------------------------------------------------------------------------
# 4. Dynamic Policy Engine: Odoo CREDIT_HOLD, DB RETURN_CAP & BLOCK Rules
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_dynamic_policy_engine_blocks_unapproved_violations(tmp_path: Path) -> None:
    db_file = tmp_path / "f04_policy.db"
    _seed_user(
        db_file,
        email="rep1@dist.in",
        role=UserRole.FIELD_REPRESENTATIVE,
        retailers=["KV-RET-001", "KV-RET-003"],
    )
    _seed_policy(
        db_file,
        name="Max Unapproved Return Cap",
        policy_type=PolicyType.RETURN_CAP,
        limit=Decimal("1500.00"),
        requirement=ApprovalRequirement.MANAGER_APPROVAL,
    )
    _seed_policy(
        db_file,
        name="Hard Single-Txn Block Limit",
        policy_type=PolicyType.APPROVAL_THRESHOLD,
        limit=Decimal("40000.00"),
        requirement=ApprovalRequirement.BLOCK,
    )

    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f04-policy-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok = await _login(client, "rep1@dist.in")
            headers = {"Authorization": f"Bearer {tok}"}

            # Case A: Return ₹2,000 exceeds configured RETURN_CAP ₹1,500 -> REQUIRES_APPROVAL
            txn_ret = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=headers,
                    json={
                        "retailer_id": "KV-RET-001",
                        "return_amount": "2000.00",
                        "return_type": "damaged_goods",
                    },
                )
            ).json()["id"]
            r_val_ret = await client.post(f"/api/v1/transactions/{txn_ret}/validate", headers=headers)
            assert r_val_ret.status_code == 200
            assert r_val_ret.json()["validation"]["decision"] == "REQUIRES_APPROVAL"
            assert r_val_ret.json()["transaction"]["transaction_status"] == "AWAITING_MANAGER_APPROVAL"

            # Even if rep confirms read-back, direct commit MUST be blocked -> 409 POLICY_VIOLATION
            conf_ret = (
                await client.post(
                    f"/api/v1/transactions/{txn_ret}/confirm",
                    headers=headers,
                    json={"confirmation_text": "₹2,000 damaged return"},
                )
            ).json()["confirmation"]["id"]
            r_commit_ret = await client.post(
                f"/api/v1/transactions/{txn_ret}/commit",
                headers=headers,
                json={"confirmation_id": conf_ret},
            )
            assert r_commit_ret.status_code == 409
            assert r_commit_ret.json()["error"]["code"] == "POLICY_VIOLATION"

            # Case B: Lakshmi Traders (KV-RET-003) on Odoo CREDIT_HOLD (26,900 > 25,000);
            # ₹1,000 cash leaves projected 25,900 > 25,000 -> REQUIRES_APPROVAL (ODOO_CREDIT_LIMIT)
            txn_hold = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=headers,
                    json={"retailer_id": "KV-RET-003", "cash_received": "1000.00"},
                )
            ).json()["id"]
            r_val_hold = await client.post(f"/api/v1/transactions/{txn_hold}/validate", headers=headers)
            assert r_val_hold.status_code == 200
            assert r_val_hold.json()["validation"]["decision"] == "REQUIRES_APPROVAL"
            violation_ids = [v["policy_id"] for v in r_val_hold.json()["validation"]["violated_policies"]]
            assert "ODOO_CREDIT_LIMIT" in violation_ids

            # Case C: ₹45,000 cash exceeds hard BLOCK threshold ₹40,000 -> BLOCKED / REJECTED
            txn_blk = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=headers,
                    json={"retailer_id": "KV-RET-001", "cash_received": "45000.00"},
                )
            ).json()["id"]
            r_val_blk = await client.post(f"/api/v1/transactions/{txn_blk}/validate", headers=headers)
            assert r_val_blk.json()["validation"]["decision"] == "BLOCKED"
            assert r_val_blk.json()["transaction"]["transaction_status"] == "REJECTED"
            r_conf_blk = await client.post(
                f"/api/v1/transactions/{txn_blk}/confirm",
                headers=headers,
                json={"confirmation_text": "Trying to confirm blocked txn"},
            )
            assert r_conf_blk.status_code == 409


# ---------------------------------------------------------------------------
# 5. ERP Failure Handling & RBAC Isolation
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_erp_failure_marks_failed_and_rbac_isolates_transactions(tmp_path: Path) -> None:
    db_file = tmp_path / "f04_err_rbac.db"
    _seed_user(db_file, email="rep1@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    _seed_user(db_file, email="rep2@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    _seed_user(db_file, email="mgr@dist.in", role=UserRole.SALES_MANAGER, retailers=[])

    adapter, _ = _make_adapter()
    # Force post_payment to fail simulating live Odoo outage
    adapter.post_payment = MagicMock(side_effect=ERPIntegrationError("Odoo XML-RPC timeout"))

    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f04-err-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            rep1 = {"Authorization": f"Bearer {await _login(client, 'rep1@dist.in')}"}
            rep2 = {"Authorization": f"Bearer {await _login(client, 'rep2@dist.in')}"}
            mgr = {"Authorization": f"Bearer {await _login(client, 'mgr@dist.in')}"}

            # Rep1 cannot draft for unassigned retailer KV-RET-003 -> 403
            assert (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=rep1,
                    json={"retailer_id": "KV-RET-003", "cash_received": "1000.00"},
                )
            ).status_code == 403

            # Manager cannot draft rep transaction -> 403
            assert (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=mgr,
                    json={"retailer_id": "KV-RET-001", "cash_received": "1000.00"},
                )
            ).status_code == 403

            # Rep1 creates, validates, confirms, then ERP fails on commit -> 502 & FAILED status
            txn_id = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=rep1,
                    json={"retailer_id": "KV-RET-001", "cash_received": "5000.00"},
                )
            ).json()["id"]
            await client.post(f"/api/v1/transactions/{txn_id}/validate", headers=rep1)
            conf_id = (
                await client.post(
                    f"/api/v1/transactions/{txn_id}/confirm",
                    headers=rep1,
                    json={"confirmation_text": "₹5,000 cash for Kumar Stores"},
                )
            ).json()["confirmation"]["id"]

            r_fail = await client.post(
                f"/api/v1/transactions/{txn_id}/commit",
                headers=rep1,
                json={"confirmation_id": conf_id},
            )
            assert r_fail.status_code == 502
            stored = app.state.persistence.operational.get_transaction(txn_id)
            assert stored.transaction_status == TransactionStatus.FAILED
            assert stored.external_erp_transaction_id is None

            # Rep2 CANNOT view Rep1's transaction -> 403; Manager CAN view -> 200
            assert (await client.get(f"/api/v1/transactions/{txn_id}", headers=rep2)).status_code == 403
            r_mgr_get = await client.get(f"/api/v1/transactions/{txn_id}", headers=mgr)
            assert r_mgr_get.status_code == 200
            assert r_mgr_get.json()["transaction"]["transaction_status"] == "FAILED"


@pytest.mark.asyncio
async def test_hard_block_on_zero_balance_and_overpayment(tmp_path: Path) -> None:
    db_file = tmp_path / "f04_zero_bal_block.db"
    _seed_user(db_file, email="rep@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])

    adapter, fake_obj = _make_adapter()
    # Set Kumar Stores (KV-RET-001) outstanding balance to ₹0.00
    for partner in fake_obj.partners:
        if partner["ref"] == "KV-RET-001":
            partner["credit"] = 0.0

    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f04-zero-bal-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            token = await _login(client, "rep@dist.in")
            rep_h = {"Authorization": f"Bearer {token}"}

            # 1) Collecting cash when balance is ₹0.00 MUST be HARD BLOCKED
            r_draft = await client.post(
                "/api/v1/transactions/draft",
                headers=rep_h,
                json={"retailer_id": "KV-RET-001", "cash_received": "500.00"},
            )
            assert r_draft.status_code == 201
            zero_txn_id = r_draft.json()["id"]

            r_val = await client.post(f"/api/v1/transactions/{zero_txn_id}/validate", headers=rep_h)
            assert r_val.status_code == 200
            assert r_val.json()["validation"]["decision"] == "BLOCKED"
            assert r_val.json()["transaction"]["transaction_status"] == "REJECTED"
            assert any(
                v["policy_id"] == "ODOO_ZERO_BALANCE_COLLECTION"
                for v in r_val.json()["validation"]["violated_policies"]
            )
            assert (
                await client.post(
                    f"/api/v1/transactions/{zero_txn_id}/confirm",
                    headers=rep_h,
                    json={"confirmation_text": "Attempt confirm"},
                )
            ).status_code == 409

            # 2) Positive balance ₹1,000.00: collecting ₹1,500.00 MUST also be HARD BLOCKED
            for partner in fake_obj.partners:
                if partner["ref"] == "KV-RET-001":
                    partner["credit"] = 1000.0

            over_txn_id = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=rep_h,
                    json={"retailer_id": "KV-RET-001", "cash_received": "1500.00"},
                )
            ).json()["id"]
            r_over_val = await client.post(f"/api/v1/transactions/{over_txn_id}/validate", headers=rep_h)
            assert r_over_val.status_code == 200
            assert r_over_val.json()["validation"]["decision"] == "BLOCKED"
            assert r_over_val.json()["transaction"]["transaction_status"] == "REJECTED"
            assert any(
                v["policy_id"] == "ODOO_OVERPAYMENT_EXCEEDS_BALANCE"
                for v in r_over_val.json()["validation"]["violated_policies"]
            )

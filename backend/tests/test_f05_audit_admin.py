"""Automated unit and API tests for F05: Immutable Audit Pipeline & Admin Management APIs."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.core.config import Settings
from app.core.logging import REDACTED
from app.main import create_app
from app.models.entities import User
from app.models.enums import ActorType, UserRole, UserStatus
from app.persistence.factory import create_persistence_bundle
from app.security.passwords import hash_password
from app.services.audit_service import GENESIS_HASH, AuditService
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
                password_hash=hash_password("AdminPass#2026"),
                role=role,
                assigned_distributor=distributor,
                assigned_retailer_ids=retailers or [],
            )
        )
    finally:
        bundle.close()


async def _login(client: httpx.AsyncClient, email: str, password: str = "AdminPass#2026") -> str:
    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


# ---------------------------------------------------------------------------
# 1. SHA-256 Hash-Chain Integrity & Tamper Detection Unit Tests
# ---------------------------------------------------------------------------
def test_audit_service_hash_chain_and_tamper_detection(tmp_path: Path) -> None:
    cfg = Settings(_env_file=None, data_backend="sqlite", sqlite_db_path=str(tmp_path / "chain.db"))
    bundle = create_persistence_bundle(cfg)
    bundle.initialize()
    try:
        svc = AuditService(bundle.analytics)
        e1 = svc.record(
            actor_type=ActorType.USER,
            actor_id="usr_1",
            event_type="AUTH_LOGIN",
            result_status="SUCCESS",
            request_metadata={"email": "a@b.in", "password": "secret-password"},
        )
        e2 = svc.record(
            actor_type=ActorType.AGENT,
            actor_id="usr_1",
            transaction_id="txn_1",
            event_type="POLICY_VALIDATION",
            tool_name="check_policy",
            result_status="ALLOWED",
        )
        e3 = svc.record(
            actor_type=ActorType.USER,
            actor_id="usr_1",
            transaction_id="txn_1",
            event_type="TRANSACTION_COMMITTED",
            tool_name="commit_txn",
            result_status="SUCCESS",
        )
        assert e1 is not None and e2 is not None and e3 is not None
        assert e1.previous_hash == GENESIS_HASH
        assert e2.previous_hash == e1.event_hash
        assert e3.previous_hash == e2.event_hash
        assert e1.request_metadata["password"] == REDACTED

        events = svc.query(limit=50)
        verify_ok = AuditService.verify_chain(events)
        assert verify_ok["intact"] is True
        assert verify_ok["checked_count"] == 3
        assert verify_ok["broken_event_ids"] == []

        # Tamper with event 2 payload -> chain verification MUST fail and pinpoint e2.id
        tampered_events = [
            ev.model_copy(update={"result_status": "FORGED"}) if ev.id == e2.id else ev
            for ev in events
        ]
        verify_bad = AuditService.verify_chain(tampered_events)
        assert verify_bad["intact"] is False
        assert e2.id in verify_bad["broken_event_ids"]
    finally:
        bundle.close()


# ---------------------------------------------------------------------------
# 2. Audit Query & Verification APIs + RBAC Enforcement
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_audit_apis_filtering_verification_and_rbac(tmp_path: Path) -> None:
    db_file = tmp_path / "f05_audit_api.db"
    rep = _seed_user(db_file, email="rep@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    _seed_user(db_file, email="mgr@dist.in", role=UserRole.SALES_MANAGER)
    _seed_user(db_file, email="aud@dist.in", role=UserRole.AUDITOR)
    _seed_user(db_file, email="admin@dist.in", role=UserRole.DISTRIBUTOR_ADMIN)

    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f05-audit-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            rep_h = {"Authorization": f"Bearer {await _login(client, 'rep@dist.in')}"}
            mgr_h = {"Authorization": f"Bearer {await _login(client, 'mgr@dist.in')}"}
            aud_h = {"Authorization": f"Bearer {await _login(client, 'aud@dist.in')}"}
            admin_h = {"Authorization": f"Bearer {await _login(client, 'admin@dist.in')}"}

            # Generate real ledger read & draft transaction audit trail
            assert (await client.get("/api/v1/retailers/KV-RET-001/ledger", headers=rep_h)).status_code == 200
            txn_id = (
                await client.post(
                    "/api/v1/transactions/draft",
                    headers=rep_h,
                    json={"retailer_id": "KV-RET-001", "cash_received": "5000.00"},
                )
            ).json()["id"]

            # RBAC: Rep & Manager denied -> 403; Auditor & Admin allowed -> 200
            assert (await client.get("/api/v1/audit/events", headers=rep_h)).status_code == 403
            assert (await client.get("/api/v1/audit/events", headers=mgr_h)).status_code == 403
            assert (await client.get("/api/v1/audit/verify", headers=rep_h)).status_code == 403

            # Auditor queries filtered by transaction_id & event_type
            r_txn = await client.get(f"/api/v1/audit/events?transaction_id={txn_id}", headers=aud_h)
            assert r_txn.status_code == 200
            assert r_txn.json()["count"] == 1
            assert r_txn.json()["events"][0]["event_type"] == "TRANSACTION_DRAFT_CREATED"
            assert r_txn.json()["events"][0]["event_hash"] is not None

            r_actor = await client.get(f"/api/v1/audit/events?actor_id={rep.id}&event_type=LEDGER_READ", headers=aud_h)
            assert r_actor.status_code == 200
            assert r_actor.json()["count"] == 1

            # Verify cryptographic hash chain across all events
            r_verify = await client.get("/api/v1/audit/verify", headers=admin_h)
            assert r_verify.status_code == 200
            assert r_verify.json()["intact"] is True
            assert r_verify.json()["checked_count"] >= 6


# ---------------------------------------------------------------------------
# 3. Admin User CRUD, Distributor Scoping & Self-Lockout Protection
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_admin_user_management_rbac_and_security(tmp_path: Path) -> None:
    db_file = tmp_path / "f05_admin_users.db"
    admin = _seed_user(db_file, email="admin@dist.in", role=UserRole.DISTRIBUTOR_ADMIN, distributor="dist_01")
    other_dist_user = _seed_user(db_file, email="other@dist2.in", role=UserRole.FIELD_REPRESENTATIVE, distributor="dist_02")
    _seed_user(db_file, email="aud@dist.in", role=UserRole.AUDITOR, distributor="dist_01")

    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f05-users-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            admin_h = {"Authorization": f"Bearer {await _login(client, 'admin@dist.in')}"}
            aud_h = {"Authorization": f"Bearer {await _login(client, 'aud@dist.in')}"}

            # Non-admin denied -> 403
            assert (await client.get("/api/v1/admin/users", headers=aud_h)).status_code == 403
            assert (await client.get("/api/v1/admin/health", headers=aud_h)).status_code == 403

            # Admin creates new Field Rep -> 201, sanitized response, can immediately log in
            r_create = await client.post(
                "/api/v1/admin/users",
                headers=admin_h,
                json={
                    "name": "Deepak Sales Rep",
                    "email": "deepak@dist.in",
                    "password": "DeepakPassword#99",
                    "role": "FIELD_REPRESENTATIVE",
                    "assigned_retailer_ids": ["KV-RET-001"],
                },
            )
            assert r_create.status_code == 201
            assert "password_hash" not in r_create.text
            assert "DeepakPassword#99" not in r_create.text
            new_user_id = r_create.json()["id"]

            # Newly created user logs in successfully
            new_tok = await _login(client, "deepak@dist.in", password="DeepakPassword#99")
            assert len(new_tok) > 20

            # Duplicate email -> 409
            r_dup = await client.post(
                "/api/v1/admin/users",
                headers=admin_h,
                json={
                    "name": "Dup",
                    "email": "deepak@dist.in",
                    "password": "AnotherPassword#1",
                    "role": "FIELD_REPRESENTATIVE",
                },
            )
            assert r_dup.status_code == 409

            # List users only returns dist_01 users (excludes dist_02)
            r_list = await client.get("/api/v1/admin/users", headers=admin_h)
            assert r_list.status_code == 200
            emails = [u["email"] for u in r_list.json()["users"]]
            assert "deepak@dist.in" in emails
            assert "other@dist2.in" not in emails

            # Cross-distributor update blocked -> 403
            r_cross = await client.patch(
                f"/api/v1/admin/users/{other_dist_user.id}",
                headers=admin_h,
                json={"status": "SUSPENDED"},
            )
            assert r_cross.status_code == 403

            # Admin self-suspension blocked -> 409
            r_self = await client.patch(
                f"/api/v1/admin/users/{admin.id}",
                headers=admin_h,
                json={"status": "SUSPENDED"},
            )
            assert r_self.status_code == 409

            # Valid update on distributor user -> 200
            r_upd = await client.patch(
                f"/api/v1/admin/users/{new_user_id}",
                headers=admin_h,
                json={"assigned_retailer_ids": ["KV-RET-001", "KV-RET-002"]},
            )
            assert r_upd.status_code == 200
            assert r_upd.json()["assigned_retailer_ids"] == ["KV-RET-001", "KV-RET-002"]

            # Admin health returns live persistence + ERP info
            r_health = await client.get("/api/v1/admin/health", headers=admin_h)
            assert r_health.status_code == 200
            assert r_health.json()["erp"]["integration_mode"] == "LIVE_ODOO_ERP"


# ---------------------------------------------------------------------------
# 4. Admin Dynamic Policy CRUD -> Immediately Enforced by F04 Policy Engine
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_admin_policy_crud_dynamically_enforced_in_transactions(tmp_path: Path) -> None:
    db_file = tmp_path / "f05_policies.db"
    _seed_user(db_file, email="admin@dist.in", role=UserRole.DISTRIBUTOR_ADMIN)
    _seed_user(db_file, email="rep@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])

    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f05-pol-secret-key-at-least-32-bytes-long",
    )
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            admin_h = {"Authorization": f"Bearer {await _login(client, 'admin@dist.in')}"}
            rep_h = {"Authorization": f"Bearer {await _login(client, 'rep@dist.in')}"}

            # Admin creates RETURN_CAP = ₹1,500
            r_pol = await client.post(
                "/api/v1/admin/policies",
                headers=admin_h,
                json={
                    "policy_name": "Damaged Return Cap",
                    "policy_type": "RETURN_CAP",
                    "configured_limit": "1500.00",
                    "approval_requirement": "MANAGER_APPROVAL",
                },
            )
            assert r_pol.status_code == 201
            policy_id = r_pol.json()["id"]

            # Listing policies includes both Firestore policy & live Odoo seed policies
            r_list = await client.get("/api/v1/admin/policies", headers=admin_h)
            assert r_list.status_code == 200
            assert r_list.json()["count"] == 1
            assert len(r_list.json()["odoo_seed_policies"]) == 3

            # Rep drafts ₹2,000 return -> immediately triggers REQUIRES_APPROVAL!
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
            r_val1 = await client.post(f"/api/v1/transactions/{txn_id}/validate", headers=rep_h)
            assert r_val1.json()["validation"]["decision"] == "REQUIRES_APPROVAL"

            # Admin raises RETURN_CAP to ₹5,000 -> re-validating same draft now returns ALLOWED!
            r_patch = await client.patch(
                f"/api/v1/admin/policies/{policy_id}",
                headers=admin_h,
                json={"configured_limit": "5000.00"},
            )
            assert r_patch.status_code == 200

            r_val2 = await client.post(f"/api/v1/transactions/{txn_id}/validate", headers=rep_h)
            assert r_val2.json()["validation"]["decision"] == "ALLOWED"

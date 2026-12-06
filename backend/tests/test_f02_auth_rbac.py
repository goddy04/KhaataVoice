"""Automated unit, RBAC, and security tests for F02: Authentication, RBAC & Security Middleware."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import Depends

from app.core.config import Settings
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.main import create_app
from app.models.entities import User
from app.models.enums import UserRole, UserStatus
from app.persistence.factory import create_persistence_bundle
from app.persistence.firestore_repo import FirestoreOperationalRepository
from app.security.dependencies import require_permissions, require_roles
from app.security.jwt_tokens import create_access_token, decode_access_token
from app.security.passwords import hash_password, verify_password
from app.security.rbac import (
    Permission,
    assert_distributor_scope,
    assert_retailer_access,
    get_permissions_for_role,
    has_permission,
)


def _seed_user(
    db_path: Path,
    *,
    email: str,
    password: str,
    role: UserRole,
    status: UserStatus = UserStatus.ACTIVE,
    distributor: str = "dist_01",
    retailer_ids: list[str] | None = None,
) -> User:
    cfg = Settings(_env_file=None, data_backend="sqlite", sqlite_db_path=str(db_path))
    bundle = create_persistence_bundle(cfg)
    bundle.initialize()
    try:
        user = User(
            name=f"Test {role.value}",
            email=email,
            auth_identifier=f"local:{email}",
            password_hash=hash_password(password),
            role=role,
            status=status,
            assigned_distributor=distributor,
            assigned_retailer_ids=retailer_ids or [],
        )
        return bundle.operational.create_user(user)
    finally:
        bundle.close()


# ---------------------------------------------------------------------------
# 1. Argon2id Password Hashing
# ---------------------------------------------------------------------------
def test_argon2id_password_hashing_and_verification() -> None:
    hashed = hash_password("StrongPass#2026")
    assert hashed.startswith("$argon2id$")
    assert verify_password("StrongPass#2026", hashed) is True
    assert verify_password("WrongPass#2026", hashed) is False
    assert verify_password("StrongPass#2026", None) is False

    with pytest.raises(ValueError):
        hash_password("short")


# ---------------------------------------------------------------------------
# 2. JWT Creation, Expiry & Tamper Protection
# ---------------------------------------------------------------------------
def test_jwt_lifecycle_expiry_and_tamper_rejection() -> None:
    cfg = Settings(
        _env_file=None,
        jwt_secret_key="test-signing-key-with-sufficient-entropy-1234",
        jwt_issuer="khaatavoice-test",
    )
    user = User(
        name="Field Rep",
        email="rep@dist.in",
        auth_identifier="local:rep@dist.in",
        role=UserRole.FIELD_REPRESENTATIVE,
        assigned_distributor="dist_01",
    )

    token, expires_in, jti, _ = create_access_token(user, cfg)
    assert expires_in == 1800
    payload = decode_access_token(token, cfg)
    assert payload.sub == user.id
    assert payload.role == UserRole.FIELD_REPRESENTATIVE.value
    assert payload.distributor == "dist_01"
    assert payload.jti == jti

    # Tampered signature rejected
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(AuthenticationError):
        decode_access_token(tampered, cfg)

    # Expired token rejected
    expired_token, _, _, _ = create_access_token(user, cfg, expires_delta=timedelta(seconds=-5))
    with pytest.raises(AuthenticationError, match="expired"):
        decode_access_token(expired_token, cfg)

    # Wrong issuer rejected
    other_issuer_cfg = cfg.model_copy(update={"jwt_issuer": "other-issuer"})
    with pytest.raises(AuthenticationError):
        decode_access_token(token, other_issuer_cfg)


# ---------------------------------------------------------------------------
# 3. 5-Role Server-Side RBAC Matrix & Resource Scoping
# ---------------------------------------------------------------------------
def test_five_role_rbac_matrix_and_scoping() -> None:
    rep = User(
        name="Rep",
        email="rep@dist.in",
        auth_identifier="local:rep",
        role=UserRole.FIELD_REPRESENTATIVE,
        assigned_distributor="dist_01",
        assigned_retailer_ids=["ret_sharma"],
    )
    delivery = User(
        name="Delivery",
        email="del@dist.in",
        auth_identifier="local:del",
        role=UserRole.DELIVERY_REPRESENTATIVE,
        assigned_distributor="dist_01",
        assigned_retailer_ids=["ret_sharma"],
    )
    manager = User(
        name="Manager",
        email="mgr@dist.in",
        auth_identifier="local:mgr",
        role=UserRole.SALES_MANAGER,
        assigned_distributor="dist_01",
    )
    admin = User(
        name="Admin",
        email="admin@dist.in",
        auth_identifier="local:admin",
        role=UserRole.DISTRIBUTOR_ADMIN,
        assigned_distributor="dist_01",
    )
    auditor = User(
        name="Auditor",
        email="aud@dist.in",
        auth_identifier="local:aud",
        role=UserRole.AUDITOR,
        assigned_distributor="dist_01",
    )

    # Representatives
    assert has_permission(rep, Permission.TRANSACTION_CREATE_DRAFT)
    assert has_permission(rep, Permission.AGENT_SESSION_USE)
    assert not has_permission(rep, Permission.APPROVAL_DECIDE)
    assert not has_permission(rep, Permission.ADMIN_USERS_MANAGE)
    assert not has_permission(rep, Permission.AUDIT_READ)
    assert has_permission(delivery, Permission.TRANSACTION_COMMIT_OWN)

    # Manager
    assert has_permission(manager, Permission.APPROVAL_DECIDE)
    assert not has_permission(manager, Permission.ADMIN_POLICIES_MANAGE)
    assert not has_permission(manager, Permission.TRANSACTION_CREATE_DRAFT)

    # Admin
    assert has_permission(admin, Permission.ADMIN_USERS_MANAGE)
    assert has_permission(admin, Permission.ADMIN_POLICIES_MANAGE)
    assert has_permission(admin, Permission.ANALYTICS_READ_FULL)
    assert not has_permission(admin, Permission.APPROVAL_DECIDE)

    # Auditor (read-only compliance)
    assert has_permission(auditor, Permission.AUDIT_READ)
    assert has_permission(auditor, Permission.APPROVAL_READ_DISTRIBUTOR)
    assert not has_permission(auditor, Permission.APPROVAL_DECIDE)
    assert not has_permission(auditor, Permission.ADMIN_USERS_MANAGE)

    # Retailer scoping
    assert_retailer_access(rep, "ret_sharma", retailer_distributor_id="dist_01")
    with pytest.raises(AuthorizationError):
        assert_retailer_access(rep, "ret_unassigned", retailer_distributor_id="dist_01")

    # Distributor scoping
    assert_distributor_scope(manager, "dist_01")
    with pytest.raises(AuthorizationError):
        assert_distributor_scope(manager, "dist_other")
    with pytest.raises(AuthorizationError):
        assert_retailer_access(manager, "ret_any", retailer_distributor_id="dist_other")

    assert Permission.AUDIT_READ.value in get_permissions_for_role(UserRole.AUDITOR)


# ---------------------------------------------------------------------------
# 4. Auth Endpoints: Login, Me, Logout + Persistent Token Revocation
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_auth_login_me_logout_and_restart_revocation(tmp_path: Path) -> None:
    db_file = tmp_path / "f02_auth.db"
    rep = _seed_user(
        db_file,
        email="ravi@dist.in",
        password="FieldRepPass#1",
        role=UserRole.FIELD_REPRESENTATIVE,
        retailer_ids=["ret_01", "ret_02"],
    )
    _seed_user(
        db_file,
        email="suspended@dist.in",
        password="FieldRepPass#1",
        role=UserRole.FIELD_REPRESENTATIVE,
        status=UserStatus.SUSPENDED,
    )

    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f02-test-secret-key-at-least-32-bytes-long",
    )

    app = create_app(settings=cfg)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Invalid credentials -> 401 generic error
            bad_pw = await client.post(
                "/api/v1/auth/login",
                json={"email": "ravi@dist.in", "password": "WrongPassword!"},
            )
            assert bad_pw.status_code == 401
            assert bad_pw.headers.get("WWW-Authenticate") == "Bearer"
            assert bad_pw.json()["error"]["message"] == "Invalid email or password"

            unknown = await client.post(
                "/api/v1/auth/login",
                json={"email": "nobody@dist.in", "password": "WrongPassword!"},
            )
            assert unknown.status_code == 401
            assert unknown.json()["error"]["message"] == "Invalid email or password"

            # 2. Suspended user -> 403
            suspended = await client.post(
                "/api/v1/auth/login",
                json={"email": "suspended@dist.in", "password": "FieldRepPass#1"},
            )
            assert suspended.status_code == 403

            # 3. Valid login -> 200 + JWT + security headers + no password_hash
            ok = await client.post(
                "/api/v1/auth/login",
                json={"email": "RAVI@dist.in", "password": "FieldRepPass#1"},
            )
            assert ok.status_code == 200
            assert ok.headers["X-Content-Type-Options"] == "nosniff"
            assert ok.headers["X-Frame-Options"] == "DENY"
            assert ok.headers["Cache-Control"] == "no-store"
            login_body = ok.json()
            assert login_body["token_type"] == "bearer"
            assert "password_hash" not in ok.text
            assert "FieldRepPass#1" not in ok.text
            token = login_body["access_token"]

            # 4. GET /api/v1/auth/me without token -> 401
            no_auth = await client.get("/api/v1/auth/me")
            assert no_auth.status_code == 401

            # 5. GET /api/v1/auth/me with valid token -> 200 + explicit permissions
            me = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert me.status_code == 200
            me_body = me.json()
            assert me_body["id"] == rep.id
            assert me_body["role"] == "FIELD_REPRESENTATIVE"
            assert "transaction:create:draft" in me_body["permissions"]
            assert "password_hash" not in me.text

            # 6. Audit events recorded with zero password leakage
            audits = app.state.persistence.analytics.query_audit_events(event_type="AUTH_LOGIN")
            assert len(audits) >= 3
            assert all("FieldRepPass#1" not in a.model_dump_json() for a in audits)

            # 7. POST /api/v1/auth/logout revokes token
            out = await client.post(
                "/api/v1/auth/logout",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert out.status_code == 200
            assert out.json()["status"] == "logged_out"

            # 8. Reusing logged-out token fails with 401
            after_logout = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert after_logout.status_code == 401
            assert "revoked" in after_logout.json()["error"]["message"].lower()

    # 9. Restart app against same SQLite DB -> token MUST remain revoked!
    app_restarted = create_app(settings=cfg)
    async with app_restarted.router.lifespan_context(app_restarted):
        transport = httpx.ASGITransport(app=app_restarted)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            still_revoked = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert still_revoked.status_code == 401


# ---------------------------------------------------------------------------
# 5. FastAPI Role & Permission Guard Dependencies
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_fastapi_role_and_permission_guards(tmp_path: Path) -> None:
    db_file = tmp_path / "f02_rbac_guards.db"
    _seed_user(db_file, email="rep@dist.in", password="Password#1", role=UserRole.FIELD_REPRESENTATIVE)
    _seed_user(db_file, email="mgr@dist.in", password="Password#1", role=UserRole.SALES_MANAGER)
    _seed_user(db_file, email="aud@dist.in", password="Password#1", role=UserRole.AUDITOR)

    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f02-rbac-test-secret-key-at-least-32-bytes",
    )
    app = create_app(settings=cfg)

    @app.get("/_test/manager-only")
    def _mgr_route(user: User = Depends(require_roles(UserRole.SALES_MANAGER))):
        return {"ok": True, "actor": user.id}

    @app.get("/_test/audit-perm")
    def _audit_route(user: User = Depends(require_permissions(Permission.AUDIT_READ))):
        return {"ok": True, "actor": user.id}

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            rep_tok = (
                await client.post("/api/v1/auth/login", json={"email": "rep@dist.in", "password": "Password#1"})
            ).json()["access_token"]
            mgr_tok = (
                await client.post("/api/v1/auth/login", json={"email": "mgr@dist.in", "password": "Password#1"})
            ).json()["access_token"]
            aud_tok = (
                await client.post("/api/v1/auth/login", json={"email": "aud@dist.in", "password": "Password#1"})
            ).json()["access_token"]

            assert (await client.get("/_test/manager-only", headers={"Authorization": f"Bearer {mgr_tok}"})).status_code == 200
            assert (await client.get("/_test/manager-only", headers={"Authorization": f"Bearer {rep_tok}"})).status_code == 403
            assert (await client.get("/_test/manager-only", headers={"Authorization": f"Bearer {aud_tok}"})).status_code == 403

            assert (await client.get("/_test/audit-perm", headers={"Authorization": f"Bearer {aud_tok}"})).status_code == 200
            assert (await client.get("/_test/audit-perm", headers={"Authorization": f"Bearer {rep_tok}"})).status_code == 403
            assert (await client.get("/_test/audit-perm", headers={"Authorization": f"Bearer {mgr_tok}"})).status_code == 403


# ---------------------------------------------------------------------------
# 6. Rate Limiting Middleware (Brute-Force Login Protection)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_login_rate_limiting_returns_429_with_retry_after(tmp_path: Path) -> None:
    db_file = tmp_path / "f02_ratelimit.db"
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        rate_limit_enabled=True,
        auth_rate_limit_per_minute=3,
    )
    app = create_app(settings=cfg)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            for _ in range(3):
                resp = await client.post(
                    "/api/v1/auth/login",
                    json={"email": "x@dist.in", "password": "bad"},
                )
                assert resp.status_code == 401

            blocked = await client.post(
                "/api/v1/auth/login",
                json={"email": "x@dist.in", "password": "bad"},
            )
            assert blocked.status_code == 429
            assert int(blocked.headers["Retry-After"]) >= 1
            assert blocked.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"


# ---------------------------------------------------------------------------
# 7. Firestore Persistent Token Revocation Unit Test
# ---------------------------------------------------------------------------
def test_firestore_repo_revoke_and_check_token() -> None:
    mock_client = MagicMock()
    doc_ref = MagicMock()
    mock_client.collection.return_value.document.return_value = doc_ref

    repo = FirestoreOperationalRepository(
        project="khaatavoice-prod", database="(default)", client=mock_client
    )
    exp = datetime.now(timezone.utc) + timedelta(minutes=30)
    repo.revoke_token("jti_abc123", exp)
    mock_client.collection.assert_called_with("revoked_tokens")
    doc_ref.set.assert_called_once()

    doc_ref.get.return_value = MagicMock(exists=True)
    assert repo.is_token_revoked("jti_abc123") is True

    doc_ref.get.return_value = MagicMock(exists=False)
    assert repo.is_token_revoked("jti_missing") is False


@pytest.mark.asyncio
async def test_jury_quick_login_lists_active_users_and_enforces_rbac_and_toggle(tmp_path: Path) -> None:
    db_file = tmp_path / "f02_quick_login.db"
    rep = _seed_user(
        db_file,
        email="rep@dist.in",
        password="FieldRepPass#1",
        role=UserRole.FIELD_REPRESENTATIVE,
        retailer_ids=["KV-RET-001"],
    )
    mgr = _seed_user(
        db_file,
        email="mgr@dist.in",
        password="MgrPass#1",
        role=UserRole.SALES_MANAGER,
    )
    suspended = _seed_user(
        db_file,
        email="suspended@dist.in",
        password="SuspPass#1",
        role=UserRole.FIELD_REPRESENTATIVE,
        status=UserStatus.SUSPENDED,
    )

    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f02-quick-secret-key-at-least-32-bytes-long",
        jury_quick_login_enabled=True,
    )
    app = create_app(settings=cfg)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            r_list = await client.get("/api/v1/auth/quick-login-users")
            assert r_list.status_code == 200
            data = r_list.json()
            assert data["enabled"] is True
            assert data["count"] == 2
            ids = {u["id"] for u in data["users"]}
            assert ids == {rep.id, mgr.id}
            assert all("password_hash" not in u for u in data["users"])

            # Quick login as rep -> valid JWT & RBAC preserved
            r_login_rep = await client.post("/api/v1/auth/quick-login", json={"user_id": rep.id})
            assert r_login_rep.status_code == 200
            tok = r_login_rep.json()["access_token"]
            assert r_login_rep.json()["user"]["role"] == "FIELD_REPRESENTATIVE"
            me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
            assert me.status_code == 200
            assert me.json()["id"] == rep.id

            # Suspended account still blocked -> 403
            r_susp = await client.post("/api/v1/auth/quick-login", json={"user_id": suspended.id})
            assert r_susp.status_code == 403

    # Disabled toggle shuts down quick login cleanly
    cfg_disabled = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f02-quick-secret-key-at-least-32-bytes-long",
        jury_quick_login_enabled=False,
    )
    app_disabled = create_app(settings=cfg_disabled)
    async with app_disabled.router.lifespan_context(app_disabled):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_disabled), base_url="http://test"
        ) as client:
            r_off = await client.get("/api/v1/auth/quick-login-users")
            assert r_off.status_code == 200
            assert r_off.json()["enabled"] is False
            assert r_off.json()["users"] == []
            assert (
                await client.post("/api/v1/auth/quick-login", json={"user_id": rep.id})
            ).status_code == 403

# F02: Authentication, RBAC & Security Middleware

- **Status:** Completed – Approved
- **Master Prompt Mapping:** Phases 1–2; Sections G (Authentication), H (Role-Based Access Control and Security), K.5 (Security Tests)
- **Dependencies:** `F01` (Completed – Approved)

---

## 1. Objectives & Requirements

Implement production-grade authentication, server-side role-based access control (RBAC), and security middleware for KhaataVoice per `masterPrompt.md` Sections G and H:

1. **Authentication REST API (Section G):**
   - `POST /api/v1/auth/login` — Authenticates active users via email + password, verifies Argon2id password hash, issues a short-lived signed JWT access token (`sub`, `role`, `distributor`, `jti`, `iat`, `exp`), records an audit event (never logging credentials), and returns token metadata plus sanitized user profile.
   - `POST /api/v1/auth/logout` — Requires a valid non-revoked bearer token, persists the token `jti` into the revocation store until expiry (works across restarts and Cloud Run instances), records a logout audit event, and returns logout confirmation.
   - `GET /api/v1/auth/me` — Requires a valid non-revoked bearer token and returns the authenticated user's profile, role, assigned distributor, assigned retailer IDs, and server-derived explicit permission list (never exposing `password_hash`).
2. **Password Handling & Short-Lived JWTs (Section H):**
   - Strong memory-hard password hashing via **Argon2id** (`argon2-cffi`).
   - Short-lived JWT access tokens (`PyJWT`, default 30 minutes, configurable via `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`) with unique `jti`, issuer, and strict signature/expiry checks.
   - Persistent token revocation store implemented across both **Cloud Firestore** (`revoked_tokens` collection) and **SQLite** (`revoked_tokens` table for offline tests).
3. **Explicit Server-Side RBAC Policy Matrix (Section H):**
   - Enforces permissions across all 5 canonical roles:
     - `FIELD_REPRESENTATIVE`
     - `DELIVERY_REPRESENTATIVE`
     - `SALES_MANAGER`
     - `DISTRIBUTOR_ADMIN`
     - `AUDITOR`
   - Reusable backend FastAPI dependencies and authorization helpers (`get_current_user`, `require_roles(...)`, `require_permissions(...)`, `assert_retailer_access(...)`, `assert_distributor_scope(...)`) to be consumed directly by `F03`–`F10` and the `F07` Governance Agent Gateway.
   - Enforces retailer-assignment scoping for representatives and distributor-level scoping for managers/admins/auditors.
4. **Rate Limiting & Security Headers Middleware (Section H):**
   - Sliding-window rate limiter protecting API endpoints (default `120 req/min`) and applying a stricter limit on `/api/v1/auth/login` (default `20 req/min`) to mitigate brute-force login attempts, returning HTTP `429 Too Many Requests` with `Retry-After`.
   - Security response headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store` on `/api/v1/auth/*`).
5. **Operator User Bootstrap Script (Non-Hardcoded Credentials):**
   - Provide `backend/scripts/bootstrap_user.py` CLI to create/update initial users across all 5 roles in Cloud Firestore (or SQLite in test mode) using CLI arguments or interactive/env input — never hardcoding production passwords in tracked files.

---

## 2. Expected Behaviour

- Valid credentials for an `ACTIVE` user return HTTP `200` with `{ access_token, token_type: "bearer", expires_in, user }` where `user` contains `permissions` and omits `password_hash`.
- Invalid password or unknown email returns HTTP `401 Unauthorized` with a generic error message (`Invalid email or password`) to prevent account enumeration.
- `INACTIVE` or `SUSPENDED` users attempting login or using an existing token receive HTTP `403 Forbidden`.
- Missing, malformed, expired, tampered, or revoked JWTs receive HTTP `401 Unauthorized`.
- Calling `POST /api/v1/auth/logout` immediately invalidates the bearer token; any subsequent request with that token returns HTTP `401 Unauthorized`, even after server restart.
- Calling a role- or permission-protected route with an insufficient role returns HTTP `403 Forbidden` with typed error code `FORBIDDEN`.
- Representatives attempting to access an unassigned retailer receive HTTP `403 Forbidden`; managers attempting cross-distributor actions receive HTTP `403 Forbidden`.
- Exceeding the configured rate limit returns HTTP `429 Too Many Requests` with `Retry-After` header.
- Auth failures and successes emit redacted `AuditEvent` records to the configured analytics store (BigQuery in `GCP_LIVE`, SQLite in `SQLITE_TEST`) without blocking auth if analytics experiences a transient failure (logged as warning).

---

## 3. Architectural & Component Changes

### Backend
- `backend/requirements.txt` — Add `PyJWT>=2.9.0,<3.0.0`, `argon2-cffi>=23.1.0,<26.0.0`.
- `.env.example` & `backend/app/core/config.py` — Add `RATE_LIMIT_ENABLED`, `RATE_LIMIT_REQUESTS_PER_MINUTE`, `AUTH_RATE_LIMIT_PER_MINUTE`, `JWT_ISSUER`.
- `backend/app/core/exceptions.py` — Add `AuthenticationError` (`401`), `AuthorizationError` (`403`), `RateLimitExceededError` (`429`).
- `backend/app/persistence/interfaces.py`, `firestore_repo.py`, `sqlite_repo.py` — Add persistent token revocation methods `revoke_token(jti, expires_at)` and `is_token_revoked(jti)` (Firestore `revoked_tokens` collection; SQLite `revoked_tokens` table).
- `backend/app/security/__init__.py`
- `backend/app/security/passwords.py` — Argon2id hashing and verification (`hash_password`, `verify_password`).
- `backend/app/security/jwt_tokens.py` — JWT creation & verification (`create_access_token`, `decode_access_token`) with `jti`, `iss`, `iat`, `exp`, `sub`, `role`, `distributor`.
- `backend/app/security/rbac.py` — Explicit `Permission` enum, `ROLE_PERMISSIONS` matrix for all 5 roles, `get_permissions_for_role()`, `has_permission()`, `assert_retailer_access()`, `assert_distributor_scope()`.
- `backend/app/security/dependencies.py` — FastAPI dependencies: `get_current_user`, `get_current_token_payload`, `require_roles(...)`, `require_permissions(...)`.
- `backend/app/security/rate_limit.py` — Sliding-window rate-limiting middleware with stricter auth-login bucket & `Retry-After` header.
- `backend/app/api/v1/auth.py` — `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me` plus sanitized `UserPublicProfile` schema.
- `backend/app/main.py` — Register security headers middleware, rate-limiter middleware, and `/api/v1/auth` router.
- `backend/scripts/bootstrap_user.py` — CLI tool for creating/updating users in Firestore (or SQLite test DB) with Argon2id hashed passwords.

### Frontend
- None in `F02` (Login UI is scoped to `F11`).

### Database / Persistence
- **Cloud Firestore:** Adds `revoked_tokens/{jti}` collection (`jti`, `expires_at`, `revoked_at`).
- **SQLite (Offline Tests):** Adds `revoked_tokens` table (`jti PRIMARY KEY`, `expires_at`).

---

## 4. Detailed Implementation Plan

1. Add `PyJWT` and `argon2-cffi` to `backend/requirements.txt` and install in `.venv`.
2. Extend `config.py`, `.env.example`, and `exceptions.py` with rate-limit/JWT settings and `401`/`403`/`429` typed exceptions.
3. Extend `OperationalRepository` + `FirestoreOperationalRepository` + `SQLiteOperationalRepository` with persistent `revoke_token` and `is_token_revoked`.
4. Implement `backend/app/security/` (`passwords.py`, `jwt_tokens.py`, `rbac.py`, `dependencies.py`, `rate_limit.py`).
5. Implement `backend/app/api/v1/auth.py` (`login`, `logout`, `me`) and register router + security middlewares in `backend/app/main.py`.
6. Implement `backend/scripts/bootstrap_user.py`.
7. Write and execute comprehensive automated security, auth, and RBAC tests in `backend/tests/test_f02_auth_rbac.py`, plus re-run `F01` regression tests.

---

## 5. Acceptance Criteria

- [x] `POST /api/v1/auth/login` authenticates active users with Argon2id password verification and returns a short-lived signed JWT.
- [x] Invalid credentials return `401` with a generic error; inactive/suspended users return `403`.
- [x] `GET /api/v1/auth/me` returns authenticated user profile + explicit server-derived permissions and never exposes `password_hash`.
- [x] `POST /api/v1/auth/logout` persistently revokes the token's `jti`; reusing the logged-out token fails with `401` even across app restart.
- [x] Expired and signature-tampered tokens are rejected with `401`.
- [x] Explicit server-side RBAC matrix enforces permissions for all 5 roles (`FIELD_REPRESENTATIVE`, `DELIVERY_REPRESENTATIVE`, `SALES_MANAGER`, `DISTRIBUTOR_ADMIN`, `AUDITOR`).
- [x] Retailer assignment scoping blocks reps from accessing unassigned retailers; distributor scoping blocks cross-distributor access.
- [x] Rate limiting enforces stricter limits on `/api/v1/auth/login` and returns `429` with `Retry-After`.
- [x] Security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Cache-Control: no-store` on auth routes) are present.
- [x] All `F01` + `F02` automated tests pass with zero regressions (21/21).

---

## 6. Testing Plan & Verification Strategy

- **Unit & Security tests (`backend/tests/test_f02_auth_rbac.py`):**
  - Argon2id hash/verify roundtrip & mismatch rejection.
  - JWT encode/decode, expiry rejection, tampered-signature rejection, wrong-issuer rejection.
  - Complete 5-role RBAC permission matrix verification + retailer/distributor scoping checks.
  - Login (`200`), wrong password (`401`), unknown email (`401`), suspended/inactive user (`403`), missing password hash (`401`).
  - `/api/v1/auth/me` valid (`200`, no `password_hash`, explicit permissions), missing token (`401`), tampered token (`401`), expired token (`401`).
  - `/api/v1/auth/logout` revokes token persistently (verified across new app/repository instance).
  - Role-guarded & permission-guarded endpoint enforcement (`200` for permitted role, `403` for unauthorized role).
  - Brute-force rate-limit enforcement returning `429` + `Retry-After`.
  - Security headers & zero-password-leakage in audit logs.
  - Firestore `revoke_token` / `is_token_revoked` unit test.
- **Regression tests:** Re-run `backend/tests/test_f01_foundation.py` to confirm zero breaking changes.

---

## 7. Post-Implementation Record

### Files Created / Modified
- **Created:**
  - `backend/app/security/__init__.py`
  - `backend/app/security/passwords.py` — Argon2id hashing (`time_cost=2`, `64 MiB`, `parallelism=2`) & constant-time verification.
  - `backend/app/security/jwt_tokens.py` — Short-lived signed JWT creation & strict validation (`sub`, `role`, `distributor`, `jti`, `iss`, `iat`, `exp`).
  - `backend/app/security/rbac.py` — Explicit `Permission` enum, 5-role `ROLE_PERMISSIONS` matrix, `get_permissions_for_role`, `has_permission`, `assert_retailer_access`, `assert_distributor_scope`.
  - `backend/app/security/dependencies.py` — FastAPI dependencies (`get_current_token_payload`, `get_current_user`, `require_roles`, `require_permissions`).
  - `backend/app/security/rate_limit.py` — Sliding-window rate-limiting middleware with stricter `/api/v1/auth/login` bucket & `Retry-After`.
  - `backend/app/api/v1/auth.py` — `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`, sanitized `UserPublicProfile`, redacted auth audit logging.
  - `backend/scripts/bootstrap_user.py` — Operator CLI to create/update users in Firestore (or SQLite test DB) with Argon2id hashed passwords.
  - `backend/tests/test_f02_auth_rbac.py` — 7 comprehensive auth, RBAC, scoping, revocation, and rate-limiting test suites.
- **Modified:**
  - `backend/requirements.txt` (added `PyJWT`, `argon2-cffi`).
  - `.env.example` & `backend/app/core/config.py` (added `JWT_ISSUER`, rate-limit settings).
  - `backend/app/core/exceptions.py` (added `AuthenticationError`, `AuthorizationError`, `RateLimitExceededError`).
  - `backend/app/persistence/interfaces.py`, `firestore_repo.py`, `sqlite_repo.py` (added persistent `revoke_token` & `is_token_revoked`).
  - `backend/app/main.py` (mounted `auth_router`, `RateLimitMiddleware`, security headers, `WWW-Authenticate: Bearer` on 401).
  - `DEVELOPMENT_PROGRESS.md`, `docs/REQUIREMENT_TRACEABILITY_MATRIX.md`.

### Key Technical Decisions
- **Persistent Token Revocation:** Logout persists revoked `jti` entries in Firestore (`revoked_tokens/{jti}`) / SQLite (`revoked_tokens`), guaranteeing logged-out tokens remain invalid across server restarts and multi-instance Cloud Run scaling.
- **Non-Blocking Auth Audit Logging:** Auth success/failure/logout events emit redacted `AuditEvent` records to BigQuery (`khaatavoice_audit.audit_events`) or SQLite without blocking authentication if analytics experiences transient latency.
- **Generic Login Failure Messages:** Unknown email and wrong password both return HTTP `401` `"Invalid email or password"` to prevent account enumeration.

### Impact on Existing Features
- `F01` OperationalRepository interface extended with `revoke_token` and `is_token_revoked` (implemented on both Firestore and SQLite backends). All 14 `F01` tests continue to pass cleanly.

### Automated Test Results
- **`pytest backend/tests -v`:** **21 passed, 0 failed** in `3.10s` (14 `F01` regression + 7 `F02` auth/RBAC/security tests).

### Known Limitations / Outstanding Issues
- Rate limiter uses in-memory per-instance sliding windows (suitable for single-instance / hackathon Cloud Run; distributed multi-instance rate limiting can later back onto Redis/Cloud Armor).
- Admin user CRUD REST endpoints (`GET/POST/PATCH /api/v1/admin/users`) are scoped to `F05`; initial users can be created via `backend/scripts/bootstrap_user.py`.

---

## 8. Post-Approval Amendment — Toggleable Jury Quick-Login Endpoints

- **Modified Files:**
  - `backend/app/core/config.py`: Added `jury_quick_login_enabled: bool = True` (`JURY_QUICK_LOGIN_ENABLED`).
  - `backend/app/api/v1/auth.py`:
    - Added `GET /api/v1/auth/quick-login-users` (`QuickLoginUsersResponse`) returning active `UserPublicProfile` accounts sorted by role (`FIELD_REPRESENTATIVE`, `DELIVERY_REPRESENTATIVE`, `SALES_MANAGER`, `DISTRIBUTOR_ADMIN`, `AUDITOR`) and name without exposing `password_hash`. Returns `{ enabled: false, count: 0, users: [] }` when `JURY_QUICK_LOGIN_ENABLED=false`.
    - Added `POST /api/v1/auth/quick-login` (`QuickLoginRequest(user_id=...)`) verifying `jury_quick_login_enabled` (`403` when disabled), verifying the user exists (`401`) and is `ACTIVE` (`403` on suspended/inactive users), issuing a real signed short-lived JWT via `create_access_token()`, and recording `AUTH_LOGIN` (`auth_mode: "jury_quick_login"`) to BigQuery/SQLite audit logs.
    - Preserved `POST /api/v1/auth/login` (Argon2id + rate limiting + generic `401` on invalid credentials), `POST /api/v1/auth/logout`, and `GET /api/v1/auth/me` unchanged.
  - `backend/tests/test_f02_auth_rbac.py`: Added `test_jury_quick_login_lists_active_users_and_enforces_rbac_and_toggle` verifying active-only listing, zero `password_hash` exposure, JWT/RBAC parity, suspended-user `403`, and `jury_quick_login_enabled=False` enforcement.
- **Verification:** `D:\KhaataVoice\backend\.venv\Scripts\python.exe -m pytest backend/tests -v` — **56 passed, 0 failed**.

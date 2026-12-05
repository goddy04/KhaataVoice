# F05: Immutable BigQuery Audit Pipeline & Admin Management APIs

- **Status:** Implemented – Awaiting Approval
- **Master Prompt Mapping:** Phases 2 & 7; Sections F.8 (Audit Events), G (Administration), H (RBAC), I.7 (Administrator Dashboard APIs), I.8 (Audit Dashboard APIs)
- **Dependencies:** `F01` (Completed – Approved), `F02` (Completed – Approved), `F04` (Completed – Approved)

---

## 1. Objectives & Requirements

Implement tamper-evident compliance audit logging backed by BigQuery (`khaatavoice_audit.audit_events`) and complete RBAC-protected Administrator & Audit REST APIs per `masterPrompt.md` Sections F.8, G, and H:

1. **Tamper-Resistant Hash-Chained Audit Service (`AuditService`):**
   - Computes deterministic SHA-256 hash chain over every emitted `AuditEvent` (`previous_hash` → `event_hash`, starting from `"GENESIS"`), making unauthorized alteration or deletion cryptographically detectable.
   - Redacts sensitive fields (`password`, `token`, `secret`, `api_key`, `authorization`) via `redact_payload()` prior to hashing and persistence.
   - Persists append-only audit records into live BigQuery (`khaatavoice_audit.audit_events`, keyless ADC) in `GCP_LIVE` mode or SQLite in offline unit tests (`SQLITE_TEST`).
   - Provides `verify_chain(events)` cryptographic integrity checker detecting modified payloads or broken hash links.
   - Standardizes audit emission across existing `F02` auth, `F03` ledger reads, `F04` transaction lifecycle, and `F05` admin operations through a single shared `app.state.audit_service`.
2. **Audit Query & Integrity Verification REST APIs (Section I.8):**
   - Strictly restricted to `Permission.AUDIT_READ` (`AUDITOR` and `DISTRIBUTOR_ADMIN` only; representatives and sales managers receive `403 Forbidden`).
   - `GET /api/v1/audit/events` — Filterable by `actor_id`, `retailer_id`, `transaction_id`, `event_type`, `start_time`, `end_time`, `limit`.
   - `GET /api/v1/audit/verify` — Verifies hash-chain integrity across recent audit records (`checked_count`, `intact`, `broken_event_ids`).
3. **Administrator Management REST APIs (Section G):**
   - Strictly restricted to `DISTRIBUTOR_ADMIN` (`Permission.ADMIN_USERS_MANAGE`, `Permission.ADMIN_POLICIES_MANAGE`, `Permission.SYSTEM_HEALTH_READ`).
   - **Users:**
     - `GET /api/v1/admin/users` — Lists users scoped to admin's `assigned_distributor` (sanitized `UserPublicProfile`, zero `password_hash` exposure).
     - `POST /api/v1/admin/users` — Creates a user in the admin's distributor with Argon2id hashed password, role, status, and assigned retailer IDs; emits hash-chained `ADMIN_USER_CREATED` audit event (zero credential leakage).
     - `PATCH /api/v1/admin/users/{user_id}` — Updates user name, role, status, assigned retailers, or optional password reset (enforces distributor scope, prevents admin self-suspension/demotion lockout `409`); emits `ADMIN_USER_UPDATED` audit event.
   - **Policies:**
     - `GET /api/v1/admin/policies` (`?active_only=`) — Lists Firestore/DB `PolicyRule` entries AND surfaces live Odoo seed credit policies (`odoo_seed_policies`) retrieved from Odoo ERP so admins see the complete active rule picture.
     - `POST /api/v1/admin/policies` — Creates a dynamic `PolicyRule` (`CREDIT_LIMIT`, `RETURN_CAP`, `APPROVAL_THRESHOLD`, `TRANSACTION_TYPE_RESTRICTION`, `RETAILER_STATUS`); emits `ADMIN_POLICY_CREATED` audit event.
     - `PATCH /api/v1/admin/policies/{policy_id}` — Updates policy limit, scope, role, approval requirement, or `active_status`; emits `ADMIN_POLICY_UPDATED` audit event.
   - **System & Integration Health:**
     - `GET /api/v1/admin/health` — Returns detailed live Cloud Firestore, BigQuery (`khaatavoice_audit`), Odoo 19.0 ERP, and Vertex AI configuration readiness.

---

## 2. Expected Behaviour

- Every audit event persisted via `AuditService.record(...)` carries non-empty `previous_hash` and 64-char SHA-256 `event_hash` linking sequentially to the preceding event.
- `GET /api/v1/audit/verify` returns `intact: true` on unmodified chains and `intact: false` with the exact `broken_event_ids` if any record is tampered with.
- `AUDITOR` and `DISTRIBUTOR_ADMIN` can query `/api/v1/audit/events` and `/api/v1/audit/verify`; `FIELD_REPRESENTATIVE`, `DELIVERY_REPRESENTATIVE`, and `SALES_MANAGER` receive HTTP `403`.
- Only `DISTRIBUTOR_ADMIN` can access `/api/v1/admin/*`; all other 4 roles receive HTTP `403`.
- Creating a `PolicyRule` via `POST /api/v1/admin/policies` immediately affects live `POST /api/v1/transactions/{id}/validate` decisions in `F04` without server restart.
- Admins cannot edit users belonging to a different distributor (`403`) and cannot suspend/deactivate their own account (`409`).

---

## 3. Architectural & Component Changes

### Backend
- `backend/app/services/audit_service.py` — Thread-safe `AuditService` implementing SHA-256 hash chaining, automatic secret redaction, non-blocking persistence to `AnalyticsRepository`, and `verify_chain()`.
- `backend/app/api/v1/audit.py` — `GET /api/v1/audit/events` and `GET /api/v1/audit/verify`.
- `backend/app/api/v1/admin.py` — `GET/POST/PATCH /api/v1/admin/users`, `GET/POST/PATCH /api/v1/admin/policies`, and `GET /api/v1/admin/health`.
- `backend/app/api/v1/auth.py`, `retailers.py`, `transactions.py`, `services/transaction_service.py` — Route all audit emissions through shared `app.state.audit_service` so every system event joins the tamper-evident hash chain.
- `backend/app/main.py` — Initialize `app.state.audit_service` in lifespan and mount `audit_router` and `admin_router`.

### Frontend
- None in `F05` (Admin & Audit Dashboards are scoped to `F13`).

### Database / Persistence
- Uses existing BigQuery `khaatavoice_audit.audit_events` (fields `previous_hash`, `event_hash` already created in `F01`) and Cloud Firestore `users` & `policy_rules` collections (or SQLite in offline tests). Zero schema migrations needed!

---

## 4. Detailed Implementation Plan

1. Implement `backend/app/services/audit_service.py` with canonical SHA-256 hash computation, thread-safe chain tip tracking, secret redaction, and `verify_chain()`.
2. Wire `app.state.audit_service` into `backend/app/main.py` and unify audit emission in `auth.py`, `retailers.py`, `transactions.py`, and `transaction_service.py`.
3. Implement `backend/app/api/v1/audit.py` (`GET /api/v1/audit/events`, `GET /api/v1/audit/verify`).
4. Implement `backend/app/api/v1/admin.py` (`GET/POST/PATCH /api/v1/admin/users`, `GET/POST/PATCH /api/v1/admin/policies`, `GET /api/v1/admin/health`).
5. Mount `audit_router` and `admin_router` in `backend/app/main.py`.
6. Write comprehensive automated tests in `backend/tests/test_f05_audit_admin.py` and run full `F01`–`F05` regression suite.

---

## 5. Acceptance Criteria

- [x] Every audit event recorded through `AuditService` has valid SHA-256 `previous_hash` and `event_hash`, with sensitive fields redacted before hashing.
- [x] `AuditService.verify_chain()` passes on intact chains and catches tampered event payloads or broken links.
- [x] `GET /api/v1/audit/events` supports filtering by `actor_id`, `retailer_id`, `transaction_id`, `event_type`, and date range, restricted strictly to `AUDITOR` and `DISTRIBUTOR_ADMIN`.
- [x] `GET/POST/PATCH /api/v1/admin/users` enforces `DISTRIBUTOR_ADMIN` role, distributor scoping, Argon2id hashing, self-lockout protection, and zero `password_hash` exposure.
- [x] `GET/POST/PATCH /api/v1/admin/policies` manages live dynamic policies in Firestore/DB alongside live Odoo seed policies, immediately enforced by `F04` `check_policy()`.
- [x] `GET /api/v1/admin/health` reports live persistence + ERP + AI config status restricted to `DISTRIBUTOR_ADMIN`.
- [x] All `F01`–`F05` automated tests pass with zero regressions (34/34).

---

## 6. Testing Plan & Verification Strategy

- **Unit & API tests (`backend/tests/test_f05_audit_admin.py`):**
  - Hash chain generation across multiple events + tamper detection (`verify_chain` detects modified `result_status` or `request_metadata`).
  - `GET /api/v1/audit/events` filtering (`event_type`, `actor_id`, `transaction_id`, `retailer_id`) + `GET /api/v1/audit/verify` returning `intact: true`.
  - RBAC enforcement on `/api/v1/audit/*` (`AUDITOR` & `DISTRIBUTOR_ADMIN` -> `200`; `FIELD_REPRESENTATIVE` & `SALES_MANAGER` -> `403`).
  - Admin User CRUD (`POST`, `GET`, `PATCH`, new user can log in immediately with Argon2id password, duplicate email -> `409`, cross-distributor edit -> `403`, self-suspension -> `409`, non-admin -> `403`, zero password leakage in responses or audit logs).
  - Admin Policy CRUD (`POST`, `GET` including `odoo_seed_policies`, `PATCH` deactivate/update limit) + live integration verification that a newly created `RETURN_CAP` policy via `/api/v1/admin/policies` immediately triggers `REQUIRES_APPROVAL` in `POST /api/v1/transactions/{id}/validate`!
  - `GET /api/v1/admin/health` returns `200` for admin and `403` for non-admin.
- **Regression tests:** Re-run `test_f01_foundation.py`, `test_f02_auth_rbac.py`, `test_f03_odoo_erp.py`, and `test_f04_transactions_policy.py`.

---

## 7. Post-Implementation Record

### Files Created / Modified
- **Created:**
  - `backend/app/services/audit_service.py` — Thread-safe SHA-256 hash-chained `AuditService` with `GENESIS` chain seeding, secret redaction before hashing, BigQuery/SQLite append, and `verify_chain()` tamper detection.
  - `backend/app/api/v1/audit.py` — `GET /api/v1/audit/events` (filtered) and `GET /api/v1/audit/verify`, strictly protected by `Permission.AUDIT_READ` (`AUDITOR`, `DISTRIBUTOR_ADMIN`).
  - `backend/app/api/v1/admin.py` — `GET/POST/PATCH /api/v1/admin/users`, `GET/POST/PATCH /api/v1/admin/policies` (combining Firestore policies + live Odoo seed policies), and `GET /api/v1/admin/health`, strictly protected by `DISTRIBUTOR_ADMIN` permissions.
  - `backend/tests/test_f05_audit_admin.py` — 4 comprehensive test suites covering SHA-256 chain verification & tamper detection, filtered audit APIs & RBAC, admin user CRUD + distributor scoping + self-lockout protection, and live admin policy enforcement inside `F04` transaction validation.
- **Modified:**
  - `backend/app/main.py` (initialized `app.state.audit_service`, mounted `audit_router` and `admin_router`).
  - `backend/app/api/v1/auth.py`, `retailers.py`, `transactions.py`, `services/transaction_service.py` (unified audit emission through `AuditService` so all platform events participate in the SHA-256 hash chain).
  - `DEVELOPMENT_PROGRESS.md`, `docs/REQUIREMENT_TRACEABILITY_MATRIX.md`.

### Key Technical Decisions
- **Unified Cryptographic Hash Chain:** Every module (`F02` auth, `F03` ledger reads, `F04` transaction lifecycle, `F05` admin changes) now writes via `app.state.audit_service`, producing a single contiguous SHA-256 hash chain stored in BigQuery (`khaatavoice_audit.audit_events`).
- **Odoo Seed + Admin Policy Visibility:** `GET /api/v1/admin/policies` displays both Firestore-stored configurable `PolicyRule` entries and live `odoo_seed_policies` fetched from Odoo ERP so administrators have complete visibility without duplicating financial records.

### Impact on Existing Features
- All existing `F01`–`F04` audit records now automatically include cryptographic `previous_hash` and `event_hash` fields. Zero breaking changes; all 30 prior tests continue to pass cleanly.

### Automated Test Results
- **`pytest backend/tests -v`:** **34 passed, 0 failed** in `8.44s`.

### Known Limitations / Outstanding Issues
- BigQuery streaming inserts (`insert_rows_json`) are immediately queryable in `khaatavoice_audit.audit_events`; audit records emitted prior to `F05` without `event_hash` are safely skipped during `verify_chain()` (`checked_count` counts hash-chained records).
- HITL exception routing & manager approval endpoints are scoped to `F06`.

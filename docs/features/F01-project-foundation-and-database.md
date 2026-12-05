# F01: Project Foundation, Configuration & GCP Firestore/BigQuery Persistence Layer

- **Status:** Implemented – Awaiting Approval
- **Master Prompt Mapping:** Phase 1; Sections E.2, E.4, E.6, F.1–F.10, L
- **Dependencies:** None

---

## 1. Objectives & Requirements

Establish the production-ready backend foundation, secure configuration system, canonical domain models, and persistent database/analytics layer for KhaataVoice:

1. **Monorepo Foundation & FastAPI Core:**
   - Establish clean module boundaries under `backend/app/` (`core`, `models`, `persistence`, `api`).
   - Provide FastAPI app factory with OpenAPI docs, CORS configuration, structured logging with secret redaction, request tracing, and global exception handling.
   - Provide non-secret `.env.example` containing all configuration variables (`DATA_BACKEND=gcp`, `GEMINI_PROVIDER=vertexai`, `GOOGLE_CLOUD_PROJECT=khaatavoice-prod`, `GOOGLE_CLOUD_LOCATION=us-central1`, `FIRESTORE_DATABASE=(default)`, `BIGQUERY_DATASET=khaatavoice_audit`, `BIGQUERY_LOCATION=asia-south1`, and Odoo/JWT placeholders). Never commit real keys or passwords.
2. **Canonical Data Models (All 9 Entities from `masterPrompt.md` Section F):**
   - `User` (5 roles: `FIELD_REPRESENTATIVE`, `DELIVERY_REPRESENTATIVE`, `SALES_MANAGER`, `DISTRIBUTOR_ADMIN`, `AUDITOR`)
   - `Retailer` (ERP reference metadata only; Odoo remains authoritative for live financial balances)
   - `Transaction` (versioned via `transaction_version`, unique `idempotency_key`, `external_erp_transaction_id`, `confirmation_id`, `policy_validation_id`)
   - `AgentSession` (explicit 11-state enum from Section D.6; never stores raw audio indefinitely)
   - `TransactionConfirmation` (version-bound to `(transaction_id, transaction_version)` with invalidation timestamp)
   - `PolicyRule` (configurable business rules composing with Odoo seed policies)
   - `HITLException` (exception workflow & manager decision tracking)
   - `AuditEvent` (tamper-resistant hash-chain fields for immutable compliance logs)
   - `TransactionUsageCost` (explicit `measurement_type` `MEASURED` vs `ESTIMATED` and `pricing_source`)
3. **Live GCP Persistence Default (`DATA_BACKEND=gcp`) with Keyless ADC:**
   - **Cloud Firestore (`google-cloud-firestore`):** Operational store connecting via `firestore.Client(project=..., database=...)` to Native-mode `(default)` in `asia-south1` for `users`, `retailers`, `transactions`, `agent_sessions`, `transaction_confirmations`, `policy_rules`, and `hitl_exceptions`. Uses Firestore transactions to enforce idempotency-key uniqueness.
   - **BigQuery (`google-cloud-bigquery`):** Compliance & analytics store connecting via `bigquery.Client(project=...)` to existing dataset `khaatavoice_audit` (`asia-south1`). Auto-creates `audit_events` and `transaction_usage_costs` tables with strict schemas and time partitioning if they do not exist yet.
   - **Keyless Authentication:** Zero hardcoded JSON key paths or service account files. Uses Application Default Credentials (ADC) locally and the attached `khaatavoice-backend` Service Account on Cloud Run.
4. **Offline Unit-Test Fallback (`DATA_BACKEND=sqlite`):**
   - Isolated SQLite repository & analytics implementation strictly for offline automated unit testing without GCP network dependency, enforcing identical schemas, indexes, and unique idempotency constraints.
5. **Observability & Integration Mode Transparency:**
   - `GET /health` and `GET /api/v1/system/status` clearly surface `persistence_mode` (`GCP_LIVE` vs `SQLITE_TEST`), configured GCP project/database/dataset, Gemini provider mode, and live persistence connectivity health — without leaking credentials.

---

## 2. Expected Behaviour

- Starting the backend with default configuration (`DATA_BACKEND=gcp`) initializes keyless ADC `FirestoreOperationalRepository` and `BigQueryAnalyticsRepository` targeting `khaatavoice-prod`, `(default)`, and `khaatavoice_audit`.
- Calling `ensure_tables()` (via `backend/scripts/init_db.py` or startup) verifies dataset `khaatavoice_audit` and auto-creates `audit_events` and `transaction_usage_costs` if missing.
- Running with `DATA_BACKEND=sqlite` uses a local SQLite database file (or `:memory:`) implementing the identical repository contract for deterministic offline unit tests.
- Attempting to persist a duplicate `idempotency_key` on `transactions` raises a typed `DuplicateIdempotencyKeyError` in both Firestore and SQLite implementations.
- `GET /health` returns HTTP 200 with service liveness; `GET /api/v1/system/status` returns structured configuration metadata (explicitly showing `persistence_mode`: `GCP_LIVE` or `SQLITE_TEST`, and non-secret connection status).
- Sensitive fields (`password`, `token`, `secret`, `api_key`, `authorization`) are automatically redacted in structured logs and never exposed via status endpoints.

---

## 3. Architectural & Component Changes

### Backend
- `backend/pyproject.toml` & `backend/requirements.txt` — Python 3.12 dependencies (`fastapi`, `uvicorn`, `pydantic`, `pydantic-settings`, `google-cloud-firestore`, `google-cloud-bigquery`, `google-genai`, `pytest`, `httpx`).
- `backend/app/core/config.py` — Typed `Settings` loader using `pydantic-settings`.
- `backend/app/core/logging.py` — Structured logger with sensitive-key scrubbing filter.
- `backend/app/core/exceptions.py` — Typed domain & persistence exception hierarchy (`EntityNotFoundError`, `DuplicateIdempotencyKeyError`, `PersistenceError`, `ConfigurationError`).
- `backend/app/models/enums.py` — Canonical application enums (5 RBAC roles, 11 agent states, transaction/confirmation/approval/policy/measurement enums).
- `backend/app/models/entities.py` — Strict Pydantic v2 models for all 9 entities from Section F.
- `backend/app/persistence/interfaces.py` — Abstract `OperationalRepository`, `AnalyticsRepository`, and `PersistenceManager` protocols/ABCs.
- `backend/app/persistence/firestore_repo.py` — Live Cloud Firestore implementation (keyless ADC + transactional idempotency lock collection).
- `backend/app/persistence/bigquery_repo.py` — Live BigQuery implementation (keyless ADC + auto-create `audit_events` and `transaction_usage_costs` tables in `khaatavoice_audit`).
- `backend/app/persistence/sqlite_repo.py` — Offline test SQLite implementation (identical contract + SQL indexes & constraints).
- `backend/app/persistence/factory.py` — Persistence backend factory & FastAPI dependency provider.
- `backend/app/api/v1/system.py` — `GET /health` and `GET /api/v1/system/status` endpoints.
- `backend/app/main.py` — FastAPI app factory, CORS, request logging middleware, error handlers, lifespan hook.
- `backend/scripts/init_db.py` — Reproducible database/table initialization & connectivity verification CLI.

### Frontend
- None in `F01` (React PWA shell is scoped to `F11`).

### Database / Persistence
- **Cloud Firestore Collections (Operational):** `users`, `retailers`, `transactions`, `idempotency_keys`, `agent_sessions`, `transaction_confirmations`, `policy_rules`, `hitl_exceptions`.
- **BigQuery Tables in `khaatavoice_audit` (`asia-south1`):** `audit_events`, `transaction_usage_costs` (time-partitioned by `timestamp` / `created_at`).
- **SQLite Tables (Offline Unit Test Mode Only):** Mirroring all 9 entities with indexes and `UNIQUE` constraints.

### Configuration
- `.env.example` — Non-secret environment configuration template at workspace root.

---

## 4. Detailed Implementation Plan

1. Create `.env.example` with non-secret defaults matching `ADR-001`, `ADR-002`, and `ADR-003`.
2. Scaffold `backend/` Python package, `requirements.txt`, and `pyproject.toml`.
3. Implement `core/config.py`, `core/logging.py`, and `core/exceptions.py`.
4. Implement `models/enums.py` and `models/entities.py` covering all 9 entities with strict validation rules (non-negative monetary values, currency normalization, version >= 1, UTC timestamps).
5. Define `persistence/interfaces.py` and implement:
   - `persistence/firestore_repo.py` (keyless `firestore.Client(project=..., database=...)`, atomic idempotency enforcement via Firestore transaction on `idempotency_keys/{key}` + `transactions/{id}`).
   - `persistence/bigquery_repo.py` (keyless `bigquery.Client(project=...)`, auto-creating `audit_events` and `transaction_usage_costs` in `khaatavoice_audit` if missing, streaming insert + parameterized query support).
   - `persistence/sqlite_repo.py` (complete mirror for offline unit tests).
   - `persistence/factory.py`.
6. Implement `api/v1/system.py`, `main.py`, and `scripts/init_db.py`.
7. Write and run comprehensive automated tests in `backend/tests/test_f01_foundation.py`.

---

## 5. Acceptance Criteria

- [x] `.env.example` exists with all required non-secret placeholders and zero real credentials.
- [x] `Settings` defaults cleanly to `DATA_BACKEND=gcp`, `GEMINI_PROVIDER=vertexai`, `GOOGLE_CLOUD_PROJECT=khaatavoice-prod`, `GOOGLE_CLOUD_LOCATION=us-central1`, `FIRESTORE_DATABASE=(default)`, `BIGQUERY_DATASET=khaatavoice_audit`, `BIGQUERY_LOCATION=asia-south1`.
- [x] Neither `firestore_repo.py` nor `bigquery_repo.py` references any hardcoded JSON key file path; both use keyless ADC.
- [x] All 9 entities from `masterPrompt.md` Section F are implemented with strict Pydantic v2 validation and UTC timestamps.
- [x] Duplicate `idempotency_key` inserts are rejected deterministically.
- [x] BigQuery adapter auto-creates `audit_events` and `transaction_usage_costs` tables inside `khaatavoice_audit` when absent (verified both in unit tests and live against `khaatavoice-prod` via `init_db.py`).
- [x] FastAPI server starts cleanly, exposes `/health`, `/api/v1/system/status`, and `/openapi.json`, and never leaks secrets.
- [x] Sensitive values are scrubbed from structured logs.
- [x] All `F01` automated tests pass (14/14).

---

## 6. Testing Plan & Verification Strategy

- **Unit tests (`backend/tests/test_f01_foundation.py`):**
  - Default configuration values & provider/backend validation.
  - Validation of all 9 entity schemas (happy paths + boundary/invalid inputs: negative monetary amounts, invalid roles, invalid version `< 1`).
  - Log redaction filter verifying passwords/API keys/tokens are masked.
  - SQLite persistence full CRUD roundtrip across all 9 entities, persistence across re-open, duplicate `idempotency_key` rejection, and query filters.
  - Firestore adapter unit tests verifying keyless `firestore.Client(project=..., database=...)` instantiation, collection routing, and transactional idempotency lock logic.
  - BigQuery adapter unit tests verifying keyless `bigquery.Client(project=...)` instantiation, `NotFound` -> auto-`create_table` for both `audit_events` and `transaction_usage_costs` in `khaatavoice_audit`, row insertion, and parameterized queries.
- **API / Integration tests:**
  - `GET /health`, `GET /api/v1/system/status`, and `GET /openapi.json` via FastAPI `TestClient`.
  - Verify `persistence_mode` accurately reflects `SQLITE_TEST` vs `GCP_LIVE` and zero secrets appear in API responses.
- **Live GCP Verification (user-executable with local ADC):**
  - Run `python backend/scripts/init_db.py` with `DATA_BACKEND=gcp` and active `gcloud auth application-default login` to verify live Firestore `(default)` connectivity and BigQuery `khaatavoice_audit` table creation in `khaatavoice-prod`.

---

## 7. Post-Implementation Record

### Files Created / Modified
- **Created:**
  - `.env.example` — Non-secret configuration template (`DATA_BACKEND=gcp`, `GEMINI_PROVIDER=vertexai`, `GOOGLE_CLOUD_PROJECT=khaatavoice-prod`, `FIRESTORE_DATABASE=(default)`, `BIGQUERY_DATASET=khaatavoice_audit`, `BIGQUERY_LOCATION=asia-south1`, Odoo & JWT placeholders).
  - `backend/requirements.txt` & `backend/pyproject.toml` — Backend dependency & pytest configuration.
  - `backend/app/core/config.py` — Typed `pydantic-settings` config with `public_summary()` secret isolation and `persistence_mode_label`.
  - `backend/app/core/exceptions.py` — Typed domain & persistence exception hierarchy.
  - `backend/app/core/logging.py` — Redacting JSON structured logger scrubbing passwords, tokens, API keys, and bearer headers.
  - `backend/app/models/enums.py` — All 5 RBAC roles, all 11 agent session states, and transaction/policy/approval/measurement enums.
  - `backend/app/models/entities.py` — Strict Pydantic v2 models for all 9 entities in `masterPrompt.md` Section F.
  - `backend/app/persistence/interfaces.py` — Abstract `OperationalRepository`, `AnalyticsRepository`, and `PersistenceBundle`.
  - `backend/app/persistence/firestore_repo.py` — Live Cloud Firestore adapter (keyless ADC, transactional idempotency lock collection `idempotency_keys`).
  - `backend/app/persistence/bigquery_repo.py` — Live BigQuery adapter (keyless ADC, auto-creating day-partitioned `audit_events` and `transaction_usage_costs` in `khaatavoice_audit`, parameterized queries).
  - `backend/app/persistence/sqlite_repo.py` — Isolated offline unit-test SQLite adapter (`DATA_BACKEND=sqlite`).
  - `backend/app/persistence/factory.py` — Persistence backend selector (`GCP_LIVE` vs `SQLITE_TEST`).
  - `backend/app/api/v1/system.py` — `GET /health` and `GET /api/v1/system/status`.
  - `backend/app/main.py` — FastAPI app factory, CORS, request-ID middleware, typed error handler, and lifespan management.
  - `backend/scripts/init_db.py` — Reproducible live GCP / offline SQLite initialization and health check CLI.
  - `backend/tests/test_f01_foundation.py` — 14 automated unit & ASGI integration tests.
- **Modified:**
  - `DEVELOPMENT_PROGRESS.md`, `docs/REQUIREMENT_TRACEABILITY_MATRIX.md`.

### Key Technical Decisions
- **Python 3.13 Virtualenv (`.venv`):** Created using standard Windows CPython 3.13 (`C:\Users\godwi\AppData\Local\Programs\Python\Python313\python.exe`) rather than the Inkscape MinGW Python on PATH so prebuilt `win_amd64` wheels (`pydantic-core`, `grpcio`, `google-cloud-firestore`, `google-cloud-bigquery`, `google-genai`) install cleanly.
- **Transactional Idempotency in Firestore:** Enforced via a dedicated `idempotency_keys/{idempotency_key}` lock document checked and written atomically alongside `transactions/{id}` inside `@firestore.transactional`.
- **ASGI Test Transport:** Used `httpx.AsyncClient(transport=httpx.ASGITransport(app=app))` with `app.router.lifespan_context(app)` to avoid Starlette `TestClient` deprecation warnings and ensure clean async execution.

### Impact on Existing Features
- None (first implemented feature; establishes foundational contracts for `F02`–`F14`).

### Automated Test Results
- **`pytest backend/tests -v`:** **14 passed, 0 failed** in `1.47s` (covering config defaults, secret isolation, log redaction, enums, entity validations, SQLite 9-entity CRUD + restart durability + duplicate idempotency rejection, Firestore keyless ADC & transactional idempotency, BigQuery keyless ADC & auto-table-creation, and FastAPI `/health`, `/api/v1/system/status`, `/openapi.json`).
- **Live GCP Verification (`.\.venv\Scripts\python.exe backend\scripts\init_db.py`):** **Exit code 0** — verified keyless ADC connection to `khaatavoice-prod`:
  - Cloud Firestore `(default)` (`asia-south1`): `healthy`.
  - BigQuery `khaatavoice_audit` (`asia-south1`): `healthy`; auto-created `khaatavoice-prod.khaatavoice_audit.audit_events` and `khaatavoice-prod.khaatavoice_audit.transaction_usage_costs`.

### Known Limitations / Outstanding Issues
- `erp.integration_mode` currently reports `UNCONFIGURED` until `.env` is populated and `F03` (Live Odoo ERP Integration Adapter) is implemented.
- Auth/RBAC endpoints are scoped to `F02`.

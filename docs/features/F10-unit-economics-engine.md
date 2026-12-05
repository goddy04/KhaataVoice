# F10: BigQuery Per-Transaction Unit Economics Engine & Usage Metering *(Evaluator Priority 3)*

- **Status:** Implemented – Awaiting Approval
- **Master Prompt Mapping:** Phase 8; Sections C (Priority 3 — Concrete Per-Transaction Unit Economics), F.9 (Transaction Usage & Cost Records), G (Analytics APIs), I.9 (Unit Economics Dashboard data)
- **Dependencies:** `F04`, `F05`, `F06`, `F08` (All Completed – Approved)

---

## 1. Objectives & Requirements

Directly satisfy **Evaluator Feedback Priority 3** by building a concrete, auditable, non-fabricated per-transaction unit economics and usage metering engine backed by **BigQuery (`khaatavoice_audit.transaction_usage_costs`)** and **Cloud Firestore (`cost_assumptions`)**:

1. **Admin-Configurable Cost & Pricing Assumptions (`CostAssumptions`):**
   - Persist per-distributor cost assumptions in Cloud Firestore (`cost_assumptions` collection; SQLite fallback for offline tests).
   - Separate clearly into:
     - **Published AI Unit Rates** (Vertex AI Gemini 2.5 Flash Live native-audio rates: text input/output per 1M tokens, audio input/output per 1M tokens, tokens-per-second conversion, pricing source label).
     - **Infrastructure Estimates** (Cloud Run compute per txn, Firestore operations per txn, BigQuery audit/usage insert per txn, Odoo ERP API overhead per txn, retry penalty multiplier).
     - **Operational & Manual Baseline Assumptions** (manual processing minutes, automated processing minutes, manual staff hourly wage, manager hourly wage, HITL review minutes per exception, failed-transaction recovery minutes, monthly fixed operating cost, working days per month, USD→INR display rate).
   - Expose `GET /api/v1/admin/cost-assumptions` and `PATCH /api/v1/admin/cost-assumptions` (`DISTRIBUTOR_ADMIN` only, with hash-chained audit logging).

2. **Real Per-Transaction Usage Metering (`UnitEconomicsService`):**
   - Automatically persist a `TransactionUsageCost` record into BigQuery `khaatavoice_audit.transaction_usage_costs` whenever:
     - A transaction commits to Odoo ERP (`COMPLETED`), linking real `MEASURED` Gemini Live telemetry (`audio_input_seconds`, `audio_output_seconds`, `input_tokens`, `output_tokens`, `retry_count`, `model_identifier`) from the active `AgentSession` if present.
     - An ERP commit fails (`FAILED`), capturing retry/failure recovery overhead.
     - A Sales Manager approves or rejects a HITL exception (`HITLException`), capturing the attributable manager review `human_handling_cost_usd`.
   - Avoid double-counting Gemini audio vs total tokens: Vertex AI `usage_metadata` token counts include audio tokens; split measured tokens cleanly into audio vs text portions using measured PCM duration so `measured_ai_cost_usd` reflects actual published Vertex AI billing.
   - Strictly separate `measured_ai_cost_usd` (`MEASURED` from Vertex AI telemetry) from `estimated_ai_cost_usd`, `infrastructure_cost_usd`, and `human_handling_cost_usd` (`ESTIMATED`), tagging every record with `measurement_type` (`MEASURED`, `ESTIMATED`, or `MIXED`) and explicit `pricing_source`.

3. **Concrete Analytics & Volume-Scaling Economics APIs (`analytics.py`):**
   - `GET /api/v1/analytics/overview` — Transaction volume, status distribution, total cash/returns (INR), straight-through automation rate, HITL escalation rate, average cost per transaction, total AI/infra/HITL costs, and estimated net savings.
   - `GET /api/v1/analytics/transactions` — Per-transaction cost ledger joining operational transactions with BigQuery `transaction_usage_costs` records plus daily trend series.
   - `GET /api/v1/analytics/agent-usage` — Measured Gemini Live usage (audio input/output seconds, input/output tokens, retries, interruptions, tool calls, per-model breakdown).
   - `GET /api/v1/analytics/unit-economics` — Full Evaluator Priority 3 economic model:
     - Observed BigQuery cost totals & per-transaction averages (USD & INR)
     - Manual baseline cost vs automated cost, time saved per transaction, savings per transaction, cost reduction %
     - Daily & monthly projected net benefit across configurable transaction volumes (`100`, `500`, `1,000`, `5,000` txns/day), including monthly fixed operating cost and break-even monthly transaction volume
     - Explicit `data_basis` (`OBSERVED_BIGQUERY_RECORDS` vs `MODEL_ASSUMPTIONS_ONLY` when zero transactions are metered yet) and `transparency_disclosures` so illustrative estimates are never presented as measured results.
   - RBAC enforcement: accessible to `DISTRIBUTOR_ADMIN`, `SALES_MANAGER`, and `AUDITOR` (`ANALYTICS_READ_SUMMARY`); blocked (`403`) for field/delivery representatives.

---

## 2. Expected Behaviour

- Committing a voice-driven transaction records a real `TransactionUsageCost` row in BigQuery (`khaatavoice_audit.transaction_usage_costs`) containing the exact `input_tokens`, `output_tokens`, `audio_input_seconds`, `audio_output_seconds`, `measured_ai_cost_usd`, `infrastructure_cost_usd`, `human_handling_cost_usd`, `total_estimated_cost_usd`, `pricing_source`, and `measurement_type`.
- Updating assumptions via `PATCH /api/v1/admin/cost-assumptions` persists to Firestore/SQLite, writes an `ADMIN_COST_ASSUMPTIONS_UPDATED` hash-chained audit event, and immediately reflects in `GET /api/v1/analytics/unit-economics` volume projections and manual-vs-automated savings.
- If zero transactions have been metered yet, `GET /api/v1/analytics/unit-economics` reports `transactions_metered: 0` honestly and labels volume projections clearly as `MODEL_ASSUMPTIONS_ONLY`.

---

## 3. Architectural & Component Changes

### Backend
- `backend/app/models/entities.py` — Add `CostAssumptions` entity with explicit Vertex AI published rates, infra estimates, and manual/HITL baseline assumptions.
- `backend/app/persistence/interfaces.py`, `firestore_repo.py`, `sqlite_repo.py` — Add `get_cost_assumptions(distributor_id)` and `upsert_cost_assumptions(assumptions)` on `OperationalRepository` (`cost_assumptions` collection / SQLite table).
- `backend/app/services/unit_economics_service.py` — Core cost metering calculator, BigQuery usage cost recorder, and analytics/volume-scaling aggregation engine.
- `backend/app/services/transaction_service.py` & `backend/app/agent/governance_gateway.py` — Automatically record `TransactionUsageCost` (including session telemetry when present) upon ERP commit success or failure.
- `backend/app/services/hitl_service.py` — Record attributable manager `human_handling_cost_usd` on HITL approval/rejection.
- `backend/app/api/v1/analytics.py` — Implement all 4 `/api/v1/analytics/{overview,transactions,agent-usage,unit-economics}` endpoints with strict RBAC.
- `backend/app/api/v1/admin.py` — Add `GET /api/v1/admin/cost-assumptions` and `PATCH /api/v1/admin/cost-assumptions`.
- `backend/app/main.py` — Register `analytics_router`.
- `backend/scripts/verify_unit_economics.py` — Live GCP Firestore + BigQuery unit economics verification script.
- `backend/tests/test_f10_unit_economics.py` — Comprehensive automated tests covering metering math, automatic commit/failure/HITL persistence, admin assumption updates, analytics endpoints, and RBAC.

---

## 4. Detailed Implementation Plan

1. Add `CostAssumptions` entity to `entities.py` and implement `get_cost_assumptions` / `upsert_cost_assumptions` in `interfaces.py`, `firestore_repo.py`, and `sqlite_repo.py`.
2. Build `backend/app/services/unit_economics_service.py` with transparent `MEASURED` vs `ESTIMATED` cost calculation, BigQuery persistence, and full overview / transactions / agent-usage / unit-economics volume scaling analytics.
3. Wire automatic metering hooks cleanly (non-blocking on analytics failure) into `TransactionService.commit_transaction`, `GovernanceAgentGateway` (passing active `session`), and `HITLService.approve_exception` / `reject_exception`.
4. Add `backend/app/api/v1/analytics.py`, extend `backend/app/api/v1/admin.py` with cost-assumptions endpoints, and mount `analytics_router` in `backend/app/main.py`.
5. Write and execute `backend/tests/test_f10_unit_economics.py` + full `F01`–`F10` regression suite.
6. Run `backend/scripts/verify_unit_economics.py` live against Cloud Firestore + BigQuery `khaatavoice_audit.transaction_usage_costs`.

---

## 5. Acceptance Criteria

- [x] `CostAssumptions` persists per distributor in Cloud Firestore and SQLite and is configurable via `GET`/`PATCH /api/v1/admin/cost-assumptions` (audited, `DISTRIBUTOR_ADMIN` only).
- [x] `UnitEconomicsService` calculates `measured_ai_cost_usd` from real Vertex AI token & audio measurements without double-counting, and keeps `infrastructure_cost_usd` and `human_handling_cost_usd` clearly labeled as `ESTIMATED`.
- [x] Committing a transaction (voice or REST), encountering an ERP failure, and approving/rejecting a HITL exception automatically persist `TransactionUsageCost` records to BigQuery (`khaatavoice_audit.transaction_usage_costs`) / SQLite.
- [x] All 4 endpoints (`/api/v1/analytics/overview`, `/transactions`, `/agent-usage`, `/unit-economics`) return real aggregated data, daily/monthly volume scaling (`100`, `500`, `1,000`, `5,000` txns/day), break-even metrics, and explicit `MEASURED` vs `ESTIMATED` labels.
- [x] RBAC blocks unauthorized roles (`FIELD_REPRESENTATIVE`, `DELIVERY_REPRESENTATIVE` receive `403` on analytics & admin cost assumptions).
- [x] Live GCP Firestore + BigQuery verification succeeds via keyless ADC.
- [x] All `F01`–`F10` automated tests pass with zero regressions.

---

## 6. Testing Plan & Verification Strategy

- **Unit & Integration Tests (`backend/tests/test_f10_unit_economics.py`):**
  - Cost calculation precision for voice-driven commit (`MIXED`), REST-only commit (`ESTIMATED`), HITL-escalated approval, and failed ERP recovery.
  - Automatic BigQuery/SQLite cost persistence triggered from `GovernanceAgentGateway` (`commit_txn`), `TransactionService`, and `HITLService`.
  - Admin `GET`/`PATCH /api/v1/admin/cost-assumptions` persistence, validation, and hash-chained audit logging.
  - All 4 `/api/v1/analytics/*` endpoints (with metered data and empty-state honesty check) + RBAC isolation (`403` for reps).
- **Live GCP Verification (`backend/scripts/verify_unit_economics.py`):**
  - Verifies live Cloud Firestore `cost_assumptions` and BigQuery `khaatavoice_audit.transaction_usage_costs` read/write roundtrip via keyless ADC.
- **Regression Suite:** Re-run all `F01`–`F09` tests.

---

## 7. Post-Implementation Record

- **Implemented Date:** 2026-12-05
- **Files Created / Modified:**
  - `backend/app/models/entities.py` — Added `CostAssumptions` entity with explicit published Vertex AI Gemini 2.5 Flash Live token rates, estimated infra costs, HITL manager review rates, manual baseline time/wage, fixed monthly cost, and INR display FX rate.
  - `backend/app/persistence/{interfaces,firestore_repo,sqlite_repo}.py` — Added `get_cost_assumptions()` and `upsert_cost_assumptions()` (`cost_assumptions` collection in Firestore / table in SQLite).
  - `backend/app/services/unit_economics_service.py` — Implemented `UnitEconomicsService`: zero-double-counting Vertex AI audio+token cost math, append-only BigQuery `TransactionUsageCost` metering (`record_transaction_commit_cost`, `record_hitl_decision_cost`), per-transaction cost rollup, and all 4 analytics aggregations with multi-volume scaling & honest empty-state labeling (`OBSERVED_BIGQUERY_RECORDS` vs `MODEL_ASSUMPTIONS_ONLY`).
  - `backend/app/services/transaction_service.py`, `backend/app/agent/governance_gateway.py`, `backend/app/services/hitl_service.py` — Wired non-blocking automatic metering hooks on ERP commit success/failure and HITL approve/reject decisions.
  - `backend/app/api/v1/analytics.py` — Added `GET /api/v1/analytics/{overview,transactions,agent-usage,unit-economics}` gated by `Permission.ANALYTICS_READ_SUMMARY`.
  - `backend/app/api/v1/admin.py` — Added `GET`/`PATCH /api/v1/admin/cost-assumptions` gated by `Permission.ADMIN_SETTINGS_MANAGE` with hash-chained audit logging.
  - `backend/app/main.py` — Registered `analytics_router`.
  - `backend/scripts/verify_unit_economics.py` — Live keyless-ADC GCP Firestore + BigQuery verification script.
  - `backend/tests/test_f10_unit_economics.py` — 3 comprehensive unit & integration test suites covering cost math, automatic commit/HITL/failure metering, admin assumption updates, analytics APIs, empty-state honesty, and RBAC.
- **Verification Results:**
  - `pytest backend\tests -v`: **52 passed, 0 failed** (`3` new `F10` tests + `49` `F01`–`F09` regression tests).
  - Live GCP verification (`backend/scripts/verify_unit_economics.py`): Connected cleanly to `GCP_LIVE` Firestore `(default)` and BigQuery `khaatavoice_audit` via keyless ADC; initialized `dist_01` `cost_assumptions`, verified `MODEL_ASSUMPTIONS_ONLY` honesty when `transactions_metered == 0`, computed `89.12%` cost reduction (`₹18.90` manual vs `₹2.06` automated baseline, break-even `224` txns/month, `₹434,144.76/month` projected net benefit at `1,000 txns/day`).

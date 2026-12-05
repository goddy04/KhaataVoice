# F03: Live Odoo ERP Integration Adapter & Retailer Ledger APIs *(Evaluator Priority 1)*

- **Status:** Implemented – Awaiting Approval
- **Master Prompt Mapping:** Phase 3; Sections B.5 (`get_retailer_ledger`), B.8 (`commit_txn` ERP layer), C (Priority 1 — Live ERP/Ledger Integration), E.4, G (Retailers)
- **Dependencies:** `F01` (Completed – Approved), `F02` (Completed – Approved)

---

## 1. Objectives & Requirements

Directly satisfy **Evaluator Feedback Priority 1** by integrating KhaataVoice with the live deployed **Odoo 19.0 ERP** instance (`db="ERP"`, `INR` currency, `l10n_in` localization) as the single authoritative financial ledger — with zero mocked ledger responses in live mode:

1. **Dedicated Backend `ERPIntegrationAdapter` Interface & Live `OdooERPAdapter`:**
   - All financial ledger reads and writes pass strictly through the backend adapter (the AI agent never accesses Odoo directly).
   - Connects via Odoo's official XML-RPC API (`/xmlrpc/2/common`, `/xmlrpc/2/object`) using environment configuration (`ODOO_URL`, `ODOO_DB`, `ODOO_USERNAME`, `ODOO_PASSWORD`, `ODOO_TIMEOUT_SECONDS`) — zero credentials in code or git.
   - Explicitly exposes `integration_mode = "LIVE_ODOO_ERP"` on every response and system health check.
2. **All Required ERP Capabilities (Section C Priority 1):**
   - **Retailer lookup & search:** List and resolve retailers (`res.partner` with `customer_rank > 0` / `ref` like `KV-RET-%`), supporting lookup by `KV-RET-xxx` code, Odoo numeric ID, or name search.
   - **Live ledger retrieval (`get_retailer_ledger`):** Fetches real-time `credit` (outstanding balance), `credit_limit`, `use_partner_credit_limit`, computed `available_credit` & `credit_overage`, derived `account_status` (`ACTIVE`, `CREDIT_HOLD`, `RESTRICTED`, `INACTIVE`), Odoo seed credit policy metadata, recent posted invoices, recent payments, and recent returns/credit notes.
   - **Transaction history (`get_retailer_transactions`):** Fetches combined posted `account.move` (`out_invoice`, `out_refund`) and `account.payment` (`inbound`) history sorted chronologically.
   - **Payment posting (`post_payment`):** Creates and posts a real inbound `account.payment` in Odoo 19.0 (`payment_type="inbound"`, `partner_type="customer"`, `memo="KV:<idempotency_key>"`, resolving `cash` journal or fallback `bank` journal + inbound `Manual Payment` method line, then calling `action_post`), returning the Odoo payment ID & document name (e.g., `PBNK1/2026/00001`).
   - **Return / Damaged-Goods posting (`post_return`):** Creates and posts a real customer credit note (`account.move`, `move_type="out_refund"`, `ref="KV:<idempotency_key>"`, `Sales` journal, `Local Sales` income account, tax-exempt adjustment line, then `action_post`), returning the Odoo credit note ID & number (e.g., `RINV/26-27/0001`).
   - **Combined Payment + Return posting (`post_combined_transaction`):** Executes both legs with deterministic sub-keys (`KV:<key>:PAY` and `KV:<key>:RET`) so partial retries remain idempotent.
   - **Transaction status retrieval (`get_transaction_status`):** Fetches live status of an Odoo payment or move by ERP reference.
   - **Idempotent execution:** Before creating any payment or credit note in Odoo, searches Odoo by deterministic idempotency tag (`memo` on `account.payment`, `ref` on `account.move`) and returns the existing posted reference (`duplicate_prevented=True`) rather than creating duplicate financial entries.
   - **Error handling & logging:** All XML-RPC/network/Odoo fault errors raise typed `ERPIntegrationError` (`502`) and are logged cleanly (never reporting failed ERP calls as successes).
3. **RBAC-Protected Retailer REST APIs (Section G):**
   - `GET /api/v1/retailers` (optional `?search=` filter)
   - `GET /api/v1/retailers/{retailer_id}`
   - `GET /api/v1/retailers/{retailer_id}/ledger`
   - `GET /api/v1/retailers/{retailer_id}/transactions`
   - Server-side RBAC enforced: Representatives (`FIELD_REPRESENTATIVE`, `DELIVERY_REPRESENTATIVE`) can only access their assigned retailers; `SALES_MANAGER`, `DISTRIBUTOR_ADMIN`, and `AUDITOR` can access retailers within their distributor scope.
4. **System Health Integration:**
   - Extend `GET /api/v1/system/status` to include live Odoo ERP health (`integration_mode`, Odoo server version, active DB, and live connectivity status without leaking credentials).

---

## 2. Live Odoo 19.0 Discovery Findings (Verified Against Deployed Instance)

- **Server:** Odoo `19.0-20261203`, database `ERP`, company currency `INR` (`l10n_in` installed).
- **Seeded KhaataVoice Retailers (`res.partner`):**
  - `KV-RET-001` (ID `6`): Kumar Stores — Receivable `₹18,500`, Credit Limit `₹50,000`
  - `KV-RET-002` (ID `7`): Sri Murugan Supermarket — Receivable `₹17,900`, Credit Limit `₹45,000`
  - `KV-RET-003` (ID `8`): Lakshmi Traders — Receivable `₹26,900`, Credit Limit `₹25,000` *(Credit Hold — over limit)*
  - `KV-RET-004` (ID `9`): Balaji Agencies — Receivable `₹14,500`, Credit Limit `₹35,000`
  - `KV-RET-005` (ID `10`): New India Stores — Receivable `₹10,400`, Credit Limit `₹30,000`
- **Odoo 19.0 Schema Details Confirmed:**
  - `account.payment` uses field `memo` (not `ref`) for payment reference tags.
  - Available inbound journal: `Bank` (`id=6`, `Manual Payment` inbound method line `id=1`); adapter prefers `cash` journal if later added and falls back to `bank`.
  - Sales journal `id=1` (`INV`) and income account `39` (`Local Sales`) used for customer credit notes (`out_refund`).

---

## 3. Architectural & Component Changes

### Backend
- `backend/app/core/exceptions.py` — Add `ERPIntegrationError` (`502`), `ERPNotConfiguredError` (`503`).
- `backend/app/erp/__init__.py`
- `backend/app/erp/schemas.py` — Typed Pydantic v2 ERP DTOs (`ERPRetailerSummary`, `ERPLedgerSnapshot`, `ERPSeedPolicy`, `ERPTransactionRecord`, `ERPPostingResult`, `ERPTransactionStatus`).
- `backend/app/erp/interfaces.py` — Abstract `ERPIntegrationAdapter` contract.
- `backend/app/erp/odoo_adapter.py` — Production `OdooERPAdapter` implementing full Odoo 19.0 XML-RPC integration (lookup, ledger, seed credit policy extraction, history, idempotent payment/return/combined posting, status retrieval, health check).
- `backend/app/erp/factory.py` — Adapter factory wired into `FastAPI` lifespan (`app.state.erp`).
- `backend/app/api/v1/retailers.py` — Authenticated & RBAC-scoped REST endpoints:
  - `GET /api/v1/retailers`
  - `GET /api/v1/retailers/{retailer_id}`
  - `GET /api/v1/retailers/{retailer_id}/ledger`
  - `GET /api/v1/retailers/{retailer_id}/transactions`
- `backend/app/api/v1/system.py` & `backend/app/main.py` — Wire `app.state.erp`, mount `retailers_router`, expose live ERP health in `/api/v1/system/status`.
- `backend/scripts/verify_odoo.py` — Read-only live Odoo verification CLI printing live ERP health, retailers, and a sample live ledger (safe, zero writes by default; optional `--test-write` flag to verify live payment + credit-note posting & idempotency).

### Frontend
- None in `F03` (Retailer Lookup UI is scoped to `F11`).

### Database / Persistence
- Odoo ERP (`ERP` database) is the authoritative financial ledger.
- Firestore optionally caches synced `Retailer` reference metadata (`external_erp_id`, `name`, `credit_limit`) on lookup without ever treating Firestore as a competing balance source.

---

## 4. Detailed Implementation Plan

1. Add `ERPIntegrationError` and `ERPNotConfiguredError` to `backend/app/core/exceptions.py`.
2. Create `backend/app/erp/schemas.py` and `backend/app/erp/interfaces.py`.
3. Implement `backend/app/erp/odoo_adapter.py` with XML-RPC timeout transport, lazy/cached authentication (`uid`), safe field parsing, Odoo 19 `account.payment` (`memo`) & `account.move` (`out_refund`) posting, idempotency checks, and clean error wrapping.
4. Create `backend/app/erp/factory.py` and wire into `backend/app/main.py` and `backend/app/api/v1/system.py`.
5. Implement `backend/app/api/v1/retailers.py` with strict `F02` RBAC & retailer-assignment scoping plus redacted `LEDGER_READ` audit emission.
6. Create `backend/scripts/verify_odoo.py`.
7. Write comprehensive unit & API tests in `backend/tests/test_f03_odoo_erp.py` (with isolated unit-test doubles for offline tests) AND execute live verification against the deployed Odoo 19.0 instance!

---

## 5. Acceptance Criteria

- [x] `OdooERPAdapter` connects cleanly to live Odoo 19.0 (`db="ERP"`) using `.env` config with zero credentials in git.
- [x] `GET /api/v1/retailers` returns live Odoo retailers (`KV-RET-001`–`KV-RET-005`), filtered strictly by RBAC retailer assignments for representatives.
- [x] `GET /api/v1/retailers/{id}/ledger` returns live Odoo receivable balance, credit limit, available credit, `CREDIT_HOLD` detection for over-limit retailers (e.g., Lakshmi Traders), Odoo seed credit policy, and `integration_mode: "LIVE_ODOO_ERP"`.
- [x] `GET /api/v1/retailers/{id}/transactions` returns live posted Odoo invoices, payments, and returns.
- [x] Payment posting (`post_payment`), return credit-note posting (`post_return`), and combined posting (`post_combined_transaction`) enforce idempotency and prevent duplicate financial entries.
- [x] Failed Odoo operations raise `ERPIntegrationError` (`502`) and are never reported as successes.
- [x] Representatives attempting to read an unassigned retailer's ledger receive HTTP `403 Forbidden`.
- [x] `/api/v1/system/status` surfaces live Odoo ERP health (`LIVE_ODOO_ERP`, Odoo `19.0`) with zero credential leakage.
- [x] All `F01` + `F02` + `F03` automated tests pass (25/25), plus live Odoo verification succeeds.

---

## 6. Testing Plan & Verification Strategy

- **Unit & API tests (`backend/tests/test_f03_odoo_erp.py`):**
  - `OdooERPAdapter` unit tests (with mocked XML-RPC transport): retailer lookup, ledger credit/overage/status calculation (`ACTIVE` vs `CREDIT_HOLD` vs `RESTRICTED`), seed policy extraction, `post_payment` (Odoo 19 `memo` field + `action_post`), `post_return` (`out_refund` + `action_post`), idempotent duplicate detection (returning `duplicate_prevented=True` without calling `create` again), combined transaction posting, transaction status lookup, and XML-RPC fault -> `ERPIntegrationError`.
  - Retailer REST API tests (`GET /api/v1/retailers`, `/{id}`, `/{id}/ledger`, `/{id}/transactions`) verifying:
    - Unauthenticated -> `401`.
    - `FIELD_REPRESENTATIVE` sees only assigned retailers and receives `403` for unassigned retailer ledgers.
    - `SALES_MANAGER` / `DISTRIBUTOR_ADMIN` / `AUDITOR` see distributor retailers and live ledgers (`200`).
    - ERP failure returns `502` with typed error payload.
    - `LEDGER_READ` audit event is recorded.
  - `/api/v1/system/status` includes `erp.status == "healthy"` and `integration_mode == "LIVE_ODOO_ERP"`.
- **Live Odoo ERP Verification:**
  - Run `python backend/scripts/verify_odoo.py` against live Odoo 19.0 (`ERP` database) to verify real retailer lookup, live balances, Lakshmi Traders `CREDIT_HOLD`, and invoice history.
- **Regression tests:** Re-run `test_f01_foundation.py` and `test_f02_auth_rbac.py`.

---

## 7. Post-Implementation Record

### Files Created / Modified
- **Created:**
  - `backend/app/erp/__init__.py`
  - `backend/app/erp/schemas.py` — Typed ERP DTOs (`ERPRetailerSummary`, `ERPLedgerSnapshot`, `ERPSeedPolicy`, `ERPTransactionRecord`, `ERPPostingResult`, `ERPTransactionStatus`).
  - `backend/app/erp/interfaces.py` — Abstract `ERPIntegrationAdapter` contract.
  - `backend/app/erp/odoo_adapter.py` — Production `OdooERPAdapter` over Odoo 19.0 XML-RPC (retailer lookup by code/ID/name, live ledger + credit-hold detection + Odoo seed credit policy, posted history, idempotent `account.payment` (`memo`) & `account.move` (`out_refund`) posting, combined transaction posting, transaction status lookup, health check).
  - `backend/app/erp/factory.py` — `create_erp_adapter(settings)` wired into FastAPI lifespan.
  - `backend/app/api/v1/retailers.py` — Authenticated & RBAC-scoped `GET /api/v1/retailers`, `/{retailer_id}`, `/{retailer_id}/ledger`, `/{retailer_id}/transactions` + redacted `LEDGER_READ` audit emission.
  - `backend/scripts/verify_odoo.py` — Safe read-only live Odoo verification CLI.
  - `backend/tests/test_f03_odoo_erp.py` — Unit tests for `OdooERPAdapter` (lookup, ledger status, idempotent posting, error handling) and RBAC Retailer API integration tests.
- **Modified:**
  - `backend/app/core/exceptions.py` (added `ERPIntegrationError` `502`, `ERPNotConfiguredError` `503`).
  - `backend/app/api/v1/system.py` (added live `erp` health block in `/api/v1/system/status`).
  - `backend/app/main.py` (wired `erp_override` / `app.state.erp`, mounted `retailers_router`).
  - `DEVELOPMENT_PROGRESS.md`, `docs/REQUIREMENT_TRACEABILITY_MATRIX.md`.

### Key Technical Decisions
- **Odoo 19.0 Compatibility:** Live schema inspection confirmed Odoo 19 uses `memo` (not `ref`) on `account.payment` and currently has a `Bank` inbound journal (`id=6`) with `Manual Payment` method line (`id=1`). `OdooERPAdapter` prefers a `cash` journal if added later and falls back cleanly to `bank`, while storing deterministic idempotency tags (`KV:<idempotency_key>`) on `account.payment.memo` and `account.move.ref`.
- **Single Source of Truth:** Firestore only stores non-authoritative retailer reference metadata on lookup; live receivable balances, credit limits, and posted entries always come from Odoo ERP.
- **Credential Hygiene:** Local `.env` (verified gitignored by `.gitignore:2`) holds Odoo connection values; zero credentials appear in tracked files or API responses.

### Impact on Existing Features
- `/api/v1/system/status` now returns an additional `erp` health object (backwards compatible; all `F01` and `F02` tests pass with zero regressions).

### Automated & Live Verification Results
- **`pytest backend/tests -v`:** **25 passed, 0 failed** in `3.69s` (14 `F01` + 7 `F02` + 4 `F03` tests).
- **Live Odoo 19.0 Verification (`verify_odoo.py --retailer KV-RET-003`):** Exit code `0`, `status: "healthy"`, `server_version: "19.0-20261203"`, `database: "ERP"`, retrieved all 5 live retailers (`KV-RET-001`–`KV-RET-005`) and Lakshmi Traders' live `CREDIT_HOLD` ledger (`₹26,900` / `₹25,000`, `107.6%`, `INV/26-27/0005` & `INV/26-27/0006`).

### Known Limitations / Outstanding Issues
- Transaction draft creation, policy engine evaluation, mandatory confirmation, and ERP commit orchestration endpoints (`POST /api/v1/transactions/*`) are scoped to `F04` and will invoke `OdooERPAdapter.post_payment` / `post_return` / `post_combined_transaction`.

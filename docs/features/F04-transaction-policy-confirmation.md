# F04: Core Transaction Lifecycle, Dynamic Policy Engine & Confirmation Enforcement

- **Status:** Completed – Approved
- **Master Prompt Mapping:** Phase 2; Sections B.2 (Structured Extraction Validation), B.6 (`check_policy`), B.7 (Mandatory Spoken Read-Back & Backend Confirmation Enforcement), B.8 (`commit_txn`), G (Transactions)
- **Dependencies:** `F01` (Completed – Approved), `F02` (Completed – Approved), `F03` (Completed – Approved)

---

## 1. Objectives & Requirements

Build the authoritative server-side financial transaction engine that enforces business policy validation, version-bound confirmation, idempotency, and controlled live Odoo ERP execution — ensuring that neither the frontend nor the AI agent can bypass business rules or write arbitrary data to the ledger:

1. **Structured Transaction Draft & Versioned Corrections (Section B.2, B.7, G):**
   - `POST /api/v1/transactions/draft` creates a versioned (`transaction_version = 1`) draft transaction after resolving the retailer against live Odoo ERP, enforcing RBAC (`TRANSACTION_CREATE_DRAFT` + retailer assignment), and validating strict Pydantic monetary schemas (cash payment, product return, damaged-goods return, or combined payment + return).
   - `PATCH /api/v1/transactions/{transaction_id}` allows pre-commit corrections (e.g., changing ₹10,000 → ₹12,000 during barge-in or review). Every material change:
     - Increments `transaction_version += 1`.
     - Immediately marks all prior `PENDING`/`CONFIRMED` confirmations for that transaction as `INVALIDATED` with `invalidated_at = utc_now()`.
     - Clears `confirmation_id` and `policy_validation_id` and resets `transaction_status = DRAFT`, forcing fresh policy revalidation and a fresh confirmation bound to the new version.
     - Rejects edits on `COMPLETED`, `COMMITTING`, or `CANCELLED` transactions (`409 Conflict`).
2. **Dynamic Policy Engine (`check_policy()`, Section B.6):**
   - Evaluates live Odoo ERP ledger data (`ERPLedgerSnapshot`, including Odoo's live `seed_policy`: `use_partner_credit_limit`, `credit_limit`, `outstanding_balance`, `account_status`) **composed with** active Firestore/DB-stored `PolicyRule` records (never hardcoded in prompts).
   - Evaluates:
     - Retailer account status (`INACTIVE` → `BLOCKED`; `RESTRICTED` → `REQUIRES_APPROVAL`/`BLOCKED`; `CREDIT_HOLD` where projected balance remains above Odoo credit limit → `REQUIRES_APPROVAL`).
     - Active `PolicyRule` rules matching `applicable_role` and `retailer_scope` (`ALL` or retailer ID): `CREDIT_LIMIT`, `RETURN_CAP`, `APPROVAL_THRESHOLD`, `TRANSACTION_TYPE_RESTRICTION`, `RETAILER_STATUS`.
     - Acting representative permissions and retailer scope.
   - Returns structured `PolicyValidationResult` (`validation_id`, `decision`: `ALLOWED | REQUIRES_APPROVAL | BLOCKED`, `violated_policies`, `remaining_credit`, `projected_outstanding_balance`, `credit_limit`, `applicable_limits`, `explanation`, `transaction_version`).
3. **Mandatory Backend Confirmation Enforcement (Section B.7):**
   - `POST /api/v1/transactions/{transaction_id}/confirm` records a `TransactionConfirmation` strictly bound to `(transaction_id, transaction_version)` and `confirmed_by = user.id`, with configurable expiration (`CONFIRMATION_TTL_MINUTES = 15`).
   - Rejects confirmation if `expected_version != txn.transaction_version`, if policy validation hasn't been executed for the current version, or if policy decision is `BLOCKED`.
   - A confirmation applies ONLY to the exact `(transaction_id, transaction_version)` it was created for and cannot authorize modified versions or unrelated transactions.
4. **Controlled, Idempotent Transaction Execution (`commit_txn()`, Section B.8):**
   - `POST /api/v1/transactions/{transaction_id}/commit` enforces all backend invariants before touching Odoo ERP:
     1. **Idempotent replay:** If the transaction is already `COMPLETED` with matching `idempotency_key` and persisted `external_erp_transaction_id`, returns the existing committed reference (`duplicate_prevented = True`) without re-posting to Odoo.
     2. **Ownership & RBAC:** Verifies `TRANSACTION_COMMIT_OWN` and actor ownership (`txn.representative_id == user.id`).
     3. **Confirmation integrity:** Verifies `confirmation_id` exists, belongs to `txn.id`, has `status == CONFIRMED`, matches exact `txn.transaction_version`, was confirmed by `user.id`, and has not expired. Missing/invalid/stale/expired confirmation returns HTTP `409` (`CONFIRMATION_REQUIRED`).
     4. **Live policy revalidation:** Re-runs `check_policy()` against live Odoo ERP immediately prior to commit; blocks commit (`409 POLICY_VIOLATION`) if `BLOCKED` or if `REQUIRES_APPROVAL` and transaction is not explicitly `APPROVED` via HITL (`F06`).
     5. **Live ERP execution:** Transitions to `COMMITTING`, calls `OdooERPAdapter.post_payment` / `post_return` / `post_combined_transaction` with `txn.idempotency_key`. Only marks `COMPLETED` and persists `external_erp_transaction_id` & `committed_at` after Odoo confirms success. On ERP error, marks `FAILED`, logs audit event, and propagates HTTP `502` (`ERP_INTEGRATION_ERROR`).
5. **RBAC-Scoped Transaction History Endpoints (Section G):**
   - `GET /api/v1/transactions` (filterable by `retailer_id`, `status`; reps see own transactions, managers/admins/auditors see distributor transactions).
   - `GET /api/v1/transactions/{transaction_id}` (returns transaction + latest confirmation + latest policy summary).

---

## 2. Expected Behaviour

- Normal flow: `POST /draft` (`v1`, `DRAFT`) → `POST /validate` (`ALLOWED`, `AWAITING_CONFIRMATION`) → `POST /confirm` (`CONFIRMED`, `v1`) → `POST /commit` (live Odoo post → `COMPLETED` + `external_erp_transaction_id` + updated Odoo balance).
- Correction flow: `POST /draft` (`v1`, ₹10,000) → `POST /validate` → `POST /confirm` (`cnf_1` for `v1`) → `PATCH /{id}` (₹12,000 → `v2`, `cnf_1` becomes `INVALIDATED`, `status = DRAFT`) → attempting `POST /commit` with `cnf_1` fails with HTTP `409 CONFIRMATION_REQUIRED` → must re-validate & re-confirm for `v2` before commit succeeds.
- Policy violation flow (e.g., Lakshmi Traders `KV-RET-003` with `CREDIT_HOLD` or return exceeding active `RETURN_CAP` rule): `POST /validate` returns `decision: "REQUIRES_APPROVAL"` with exact violated policy details; attempting `POST /commit` directly is rejected with HTTP `409 POLICY_VIOLATION` (cannot bypass HITL approval!).
- Duplicate commit replay with the same `idempotency_key`: returns `200` with `duplicate_prevented: true` and the original ERP reference, creating zero duplicate entries in Odoo.
- Every validate, confirm, commit, and failure emits redacted `AuditEvent` records to BigQuery (`khaatavoice_audit.audit_events`) / SQLite.

---

## 3. Architectural & Component Changes

### Backend
- `backend/app/core/config.py` & `.env.example` — Add `CONFIRMATION_TTL_MINUTES=15`.
- `backend/app/core/exceptions.py` — Add `InvalidStateTransitionError` (`409`), `ConfirmationRequiredError` (`409`), `PolicyViolationError` (`409`).
- `backend/app/services/__init__.py`
- `backend/app/services/policy_engine.py` — Dynamic `PolicyEngine.check_policy()` composing live Odoo `ERPLedgerSnapshot` (`seed_policy` + live balances/status) with persisted Firestore/SQLite `PolicyRule` rules.
- `backend/app/services/transaction_service.py` — Authoritative `TransactionService` orchestrating `create_draft`, `update_draft` (version bump + confirmation invalidation), `validate_transaction`, `confirm_transaction`, `commit_transaction` (revalidation + confirmation verification + idempotent live Odoo posting), and RBAC-scoped queries.
- `backend/app/api/v1/transactions.py` — REST endpoints:
  - `POST /api/v1/transactions/draft`
  - `PATCH /api/v1/transactions/{transaction_id}`
  - `POST /api/v1/transactions/{transaction_id}/validate`
  - `POST /api/v1/transactions/{transaction_id}/confirm`
  - `POST /api/v1/transactions/{transaction_id}/commit`
  - `GET /api/v1/transactions`
  - `GET /api/v1/transactions/{transaction_id}`
- `backend/app/main.py` — Mount `transactions_router`.

### Frontend
- None in `F04` (Transaction Review UI is scoped to `F11`).

### Database / Persistence
- Uses existing `transactions`, `idempotency_keys`, `transaction_confirmations`, `policy_rules` in Cloud Firestore (or SQLite in offline tests) and `audit_events` in BigQuery (`khaatavoice_audit`). No breaking schema changes required.

---

## 4. Detailed Implementation Plan

1. Add `confirmation_ttl_minutes` to `Settings` / `.env.example` and typed `409` exceptions (`InvalidStateTransitionError`, `ConfirmationRequiredError`, `PolicyViolationError`) to `exceptions.py`.
2. Implement `backend/app/services/policy_engine.py` with structured `PolicyViolation` & `PolicyValidationResult` models and `check_policy()`.
3. Implement `backend/app/services/transaction_service.py` enforcing the versioned state machine, confirmation invalidation/expiration, live Odoo revalidation, idempotent ERP commit, and redacted audit logging.
4. Implement `backend/app/api/v1/transactions.py` and mount in `backend/app/main.py`.
5. Write comprehensive unit & API integration tests in `backend/tests/test_f04_transactions_policy.py` covering every normal, correction, policy-violation, confirmation-bypass, idempotency-replay, ERP-failure, and RBAC scenario.
6. Run full `pytest` suite (`F01` + `F02` + `F03` + `F04`).

---

## 5. Acceptance Criteria

- [x] `POST /api/v1/transactions/draft` resolves retailer from live ERP, validates strict monetary schemas, enforces rep retailer assignment, and persists draft v1.
- [x] `PATCH /api/v1/transactions/{id}` increments `transaction_version`, invalidates all prior confirmations (`INVALIDATED` + `invalidated_at`), and blocks edits on committed transactions.
- [x] `check_policy()` dynamically evaluates live Odoo credit limits/status (`CREDIT_HOLD`, `RESTRICTED`, `INACTIVE`) AND persisted DB `PolicyRule` records (`RETURN_CAP`, `CREDIT_LIMIT`, `APPROVAL_THRESHOLD`, `TRANSACTION_TYPE_RESTRICTION`).
- [x] `POST /api/v1/transactions/{id}/confirm` binds confirmation strictly to `(transaction_id, transaction_version)` and rejects stale `expected_version` or unvalidated/blocked drafts.
- [x] `POST /api/v1/transactions/{id}/commit` enforces valid, non-expired, version-matching confirmation AND revalidates policy before posting to Odoo; blocks unconfirmed, stale-version, or policy-violating commits with HTTP `409`.
- [x] Committed transactions persist `external_erp_transaction_id`, `COMPLETED` status, `committed_at`, and reflect updated ERP ledger balances; duplicate commits return `duplicate_prevented: true` with zero duplicate ERP postings.
- [x] Failed ERP commits transition transaction to `FAILED`, emit failure audit event, and return HTTP `502` (never reporting success).
- [x] `GET /api/v1/transactions` and `/{id}` enforce strict RBAC visibility (reps own only; managers/admins/auditors distributor-wide).
- [x] All `F01`–`F04` automated tests pass with zero regressions (30/30).

---

## 6. Testing Plan & Verification Strategy

- **Unit & API tests (`backend/tests/test_f04_transactions_policy.py`):**
  - End-to-end happy path: draft → validate (`ALLOWED`) → confirm → commit (`COMPLETED`, Odoo balance reduced from `₹18,500` to `₹6,500` on combined `₹10,000` cash + `₹2,000` damaged return).
  - Confirmation invalidation on correction: confirm v1 (`₹10,000`) → `PATCH` to `₹12,000` (v2) → old confirmation marked `INVALIDATED` → commit with old confirmation rejected (`409 CONFIRMATION_REQUIRED`) → re-validate & confirm v2 → commit succeeds for `₹12,000`!
  - Confirmation bypass attempts: commit without confirmation, commit with another user's confirmation, commit with another transaction's confirmation, commit with expired confirmation -> all rejected (`409`).
  - Dynamic policy engine tests:
    - Live Odoo `CREDIT_HOLD` (Lakshmi Traders `KV-RET-003` over limit -> `REQUIRES_APPROVAL`, commit blocked `409 POLICY_VIOLATION`).
    - Persisted `PolicyRule` `RETURN_CAP` (e.g., cap `₹1,500`, return `₹2,000` -> `REQUIRES_APPROVAL`, commit blocked `409`).
    - Persisted `PolicyRule` `BLOCK` on `APPROVAL_THRESHOLD` -> `BLOCKED`, confirmation & commit rejected.
    - Inactive/restricted retailer (`KV-RET-099`) -> `REQUIRES_APPROVAL` / `BLOCKED`.
  - Idempotent commit replay -> returns original ERP reference with `duplicate_prevented: true`, zero extra Odoo postings.
  - ERP failure on commit -> sets status `FAILED`, emits `TRANSACTION_COMMIT_FAILED` audit, returns `502`.
  - RBAC tests: unauthorized rep trying to draft for unassigned retailer (`403`), manager trying to create/commit rep draft (`403`), rep unable to view another rep's transaction (`403`), committed transaction immutable (`PATCH` returns `409`).
- **Regression tests:** Re-run `test_f01_foundation.py`, `test_f02_auth_rbac.py`, and `test_f03_odoo_erp.py`.

---

## 7. Post-Implementation Record

### Files Created / Modified
- **Created:**
  - `backend/app/services/__init__.py`
  - `backend/app/services/policy_engine.py` — Dynamic `PolicyEngine.check_policy()` combining live Odoo `ERPLedgerSnapshot` (`seed_policy`, `credit_limit`, `outstanding_balance`, `account_status`) with persisted Firestore/SQLite `PolicyRule` records.
  - `backend/app/services/transaction_service.py` — Authoritative `TransactionService` (`create_draft`, `update_draft` with version bump + confirmation invalidation, `validate_transaction`, `confirm_transaction`, `commit_transaction` with confirmation verification + live revalidation + idempotent Odoo posting, and RBAC queries).
  - `backend/app/api/v1/transactions.py` — All 7 `/api/v1/transactions/*` REST endpoints (`draft`, `PATCH`, `validate`, `confirm`, `commit`, list, detail).
  - `backend/tests/test_f04_transactions_policy.py` — 5 comprehensive test suites covering happy path + idempotent replay + immutability, mid-workflow correction & confirmation invalidation, confirmation bypass & expiration blocking, dynamic policy engine (Odoo `CREDIT_HOLD`, DB `RETURN_CAP`, `BLOCK` threshold), ERP failure handling, and RBAC isolation.
- **Modified:**
  - `.env.example` & `backend/app/core/config.py` (`CONFIRMATION_TTL_MINUTES=15`).
  - `backend/app/core/exceptions.py` (`InvalidStateTransitionError`, `ConfirmationRequiredError`, `PolicyViolationError`).
  - `backend/app/main.py` (mounted `transactions_router`).
  - `DEVELOPMENT_PROGRESS.md`, `docs/REQUIREMENT_TRACEABILITY_MATRIX.md`.

### Key Technical Decisions
- **Defense-in-Depth Before ERP Writes:** `commit_transaction()` never trusts prior client or LLM claims — it re-checks actor ownership, confirmation status/version/TTL, AND live Odoo ERP policy validation immediately before calling `OdooERPAdapter`.
- **Automatic Confirmation Invalidation on Edits:** Any `PATCH /api/v1/transactions/{id}` increments `transaction_version`, marks all prior `PENDING`/`CONFIRMED` confirmations `INVALIDATED` with `invalidated_at`, clears `confirmation_id` & `policy_validation_id`, and resets status to `DRAFT` — guaranteeing mid-sentence barge-in corrections cannot reuse stale confirmations.
- **Clean Integration Hook for `F06` HITL:** When `check_policy()` returns `REQUIRES_APPROVAL`, transactions transition to `AWAITING_MANAGER_APPROVAL` and direct commit is blocked (`409 POLICY_VIOLATION`) unless explicitly promoted to `APPROVED` via the `F06` manager approval workflow.

### Impact on Existing Features
- Zero breaking changes; all 25 existing `F01`–`F03` tests continue to pass alongside all 5 new `F04` test suites.

### Automated Test Results
- **`pytest backend/tests -v`:** **30 passed, 0 failed** in `6.59s`.

### Known Limitations / Outstanding Issues
- Admin CRUD endpoints for `PolicyRule` management are scoped to `F05`.
- Manager exception escalation (`escalate_hitl`) and approval/rejection execution (`POST /api/v1/approvals/*`) are scoped to `F06`.

---

## 8. Post-Approval Amendment — Zero-Balance & Overpayment Hard-Block Guards

- **Modified Files (working tree):**
  - `backend/app/services/policy_engine.py` (`PolicyEngine.check_policy`)
  - `backend/tests/test_f04_transactions_policy.py` (`test_hard_block_on_zero_balance_and_overpayment`)
- **Behavior Change:** Prevents field representatives from recording cash collections or credit returns against a retailer whose Odoo receivable balance is already `₹0.00`, or whose total collection/return exceeds the retailer's open outstanding balance.
- **Exact Rule Contracts Added to `PolicyEngine.check_policy()`:**
  1. **`ODOO_ZERO_BALANCE_COLLECTION` (`ApprovalRequirement.BLOCK`):**
     - Triggers when `transaction.total_accounted_value > Decimal("0.00")` and `current_outstanding <= Decimal("0.00")`.
     - Marks decision as `BLOCKED` and sets `transaction_status = REJECTED`.
  2. **`ODOO_OVERPAYMENT_EXCEEDS_BALANCE` (`ApprovalRequirement.BLOCK`):**
     - Triggers when `transaction.total_accounted_value > Decimal("0.00")`, `current_outstanding > Decimal("0.00")`, and `transaction.total_accounted_value > current_outstanding`.
     - Marks decision as `BLOCKED` and sets `transaction_status = REJECTED`.
- **Downstream Enforcement (No Bypass):**
  - Because `ApprovalRequirement.BLOCK` sets `decision = "BLOCKED"`, `TransactionService.validate_transaction` transitions the transaction to `REJECTED`; subsequent `confirm_transaction` (`409`), `HITLService.escalate_hitl` (`409 POLICY_VIOLATION` — cannot escalate hard-blocked transactions), and `commit_transaction` live pre-commit revalidation (`409 POLICY_VIOLATION`) all refuse execution.
  - In Voice Mode (`GovernanceAgentGateway._handle_check_policy`), `BLOCKED` transitions the `AgentSession` to `SessionState.FAILED`.
- **Merge / Extension Context for Teammates:**
  - `total_accounted_value` is `cash_received + return_amount`. Both cash receipts and `out_refund` credit-note returns are therefore subject to `<= current_outstanding` unless explicitly narrowed to `cash_received` only.
  - If adding credit **order creation** (`sale.order` / `CREDIT_ORDER`, which *increases* receivable instead of reducing it), ensure these two guards apply only to collection/return amounts and **not** new credit orders.
- **Verification:** `D:\KhaataVoice\backend\.venv\Scripts\python.exe -m pytest backend/tests -v` — **54 passed, 0 failed**.

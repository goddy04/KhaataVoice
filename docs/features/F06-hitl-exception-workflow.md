# F06: Human-in-the-Loop (HITL) Exception Routing & Manager Approval Workflow

- **Status:** Completed – Approved
- **Master Prompt Mapping:** Phase 7; Sections B.9 (`escalate_hitl`), F.7 (HITL Exceptions), G (HITL), H (RBAC), I.6 (Manager Dashboard APIs), J (Steps 8–9)
- **Dependencies:** `F02` (Completed – Approved), `F04` (Completed – Approved), `F05` (Completed – Approved)

---

## 1. Objectives & Requirements

Implement the complete backend Human-in-the-Loop (HITL) exception routing, scoped manager approval/rejection, controlled post-approval execution, and in-app notification workflow per `masterPrompt.md` Sections B.9, G, and J:

1. **Exception Creation & Manager Assignment (`escalate_hitl()`):**
   - Evaluates live policy via `PolicyEngine.check_policy()` to confirm an actual `REQUIRES_APPROVAL` violation exists (refuses silently approving or escalating hard-`BLOCKED` transactions).
   - Creates a persisted `HITLException` in Cloud Firestore (`hitl_exceptions`) / SQLite linked to `transaction_id`, `policy_id`, `retailer_id`, `representative_id`, `assigned_manager_id`, `exception_reason`, and `approval_status = PENDING`.
   - Deterministically assigns an `ACTIVE` `SALES_MANAGER` within the representative's `assigned_distributor` (supports optional `assigned_manager_id` override if valid & active in the same distributor).
   - Prevents duplicate open `PENDING` exceptions for the same transaction (idempotently returns the active pending exception).
   - Transitions transaction status to `AWAITING_MANAGER_APPROVAL`, emits a hash-chained `HITL_ESCALATED` audit event (`tool_name="escalate_hitl"`), and delivers an in-app notification to the assigned manager.
2. **Scoped Manager Approval & Rejection (`approve_exception()`, `reject_exception()`):**
   - Strictly restricted to `Permission.APPROVAL_DECIDE` (`SALES_MANAGER` only; `FIELD_REPRESENTATIVE`, `DELIVERY_REPRESENTATIVE`, `DISTRIBUTOR_ADMIN`, and `AUDITOR` receive HTTP `403 Forbidden`).
   - Enforces **manager authorization scope**: manager must be the `assigned_manager_id` and belong to the representative's `assigned_distributor` (cross-distributor or unassigned manager receives `403 Forbidden`).
   - Requires a non-empty `comment` / decision reason on both approval and rejection (`422` if omitted/blank).
   - **Controlled Post-Approval Execution (Section B.9):**
     - `auto_commit` defaults to `False` (a manager approval NEVER silently commits without explicit authorization!).
     - When `auto_commit=False`: marks exception `APPROVED` with `approved_at` & `manager_comment`, promotes transaction to `APPROVED`, notifies the representative, and allows the representative to execute `POST /api/v1/transactions/{id}/commit` (which revalidates live Odoo policy and enforces valid confirmation!).
     - When `auto_commit=True` (explicitly requested by manager): revalidates live Odoo policy (blocking hard-`BLOCKED` rules), verifies an active, valid, unexpired version-matched confirmation from the representative (`409` if missing/invalid), and executes the controlled Odoo ERP commit immediately.
   - **Rejection:** marks exception `REJECTED` with `rejected_at` & `manager_comment`, marks transaction `REJECTED` (permanently blocking commit), logs `HITL_REJECTED` audit event, and notifies the representative.
3. **RBAC-Scoped Approval & Notification REST APIs (Section G):**
   - `POST /api/v1/approvals/escalate` — Escalate a policy-violating transaction to an authorized manager.
   - `GET /api/v1/approvals` (`?status=PENDING|APPROVED|REJECTED`) — RBAC-scoped list (`SALES_MANAGER` sees assigned exceptions; representatives see their own exceptions; `DISTRIBUTOR_ADMIN` and `AUDITOR` see distributor exceptions).
   - `GET /api/v1/approvals/{exception_id}` — RBAC-scoped detail enriched with proposed `transaction`, live Odoo `ledger` snapshot (for manager credit/return review per Section I.6), and representative details.
   - `POST /api/v1/approvals/{exception_id}/approve` — Manager approval (`comment`, optional `auto_commit=False`).
   - `POST /api/v1/approvals/{exception_id}/reject` — Manager rejection (`comment`).
   - `GET /api/v1/notifications` & `POST /api/v1/notifications/{notification_id}/read` — Persisted in-app notification feed for representatives and managers.

---

## 2. Expected Behaviour

- Representative drafts & validates a policy-violating transaction (e.g., Lakshmi Traders `KV-RET-003` on `CREDIT_HOLD` or return exceeding `RETURN_CAP`) → `check_policy()` returns `REQUIRES_APPROVAL`.
- Calling `POST /api/v1/approvals/escalate` creates a `PENDING` `HITLException` assigned to an active `SALES_MANAGER` in the same distributor and notifies the manager.
- Manager calls `GET /api/v1/approvals?status=PENDING` and `GET /api/v1/approvals/{id}` to inspect the proposed transaction alongside live Odoo ledger exposure.
- Manager calls `POST /api/v1/approvals/{id}/approve` (`auto_commit=False`):
  - Transaction transitions to `APPROVED` (NOT yet posted to Odoo).
  - Representative receives an in-app notification (`HITL_APPROVED`).
  - Representative calls `POST /api/v1/transactions/{txn_id}/commit` with their valid confirmation → backend revalidates and posts to live Odoo ERP (`COMPLETED`)!
- If manager calls `POST /api/v1/approvals/{id}/reject`:
  - Transaction transitions to `REJECTED`; representative receives notification (`HITL_REJECTED`); any attempt to commit fails (`409`).
- A manager outside the distributor or not assigned to the exception gets `403 Forbidden`; a representative or auditor attempting to approve gets `403 Forbidden`.

---

## 3. Architectural & Component Changes

### Backend
- `backend/app/models/entities.py` — Add `Notification` model (`id`, `user_id`, `notification_type`, `title`, `message`, `transaction_id`, `exception_id`, `read`, `created_at`).
- `backend/app/persistence/interfaces.py`, `firestore_repo.py`, `sqlite_repo.py` — Add `create_notification`, `list_notifications`, `mark_notification_read` (Firestore `notifications` collection; SQLite `notifications` table).
- `backend/app/services/hitl_service.py` — Authoritative `HITLService` (`escalate_hitl`, `list_exceptions`, `get_exception_detail`, `approve_exception`, `reject_exception`).
- `backend/app/api/v1/approvals.py` — `/api/v1/approvals/*` and `/api/v1/notifications/*` endpoints.
- `backend/app/main.py` — Mount `approvals_router` and `notifications_router`.

### Frontend
- None in `F06` (Manager Dashboard UI is scoped to `F13`).

### Database / Persistence
- Cloud Firestore: uses existing `hitl_exceptions` collection + adds `notifications` collection.
- BigQuery: emits hash-chained `HITL_ESCALATED`, `HITL_APPROVED`, `HITL_REJECTED` rows into `khaatavoice_audit.audit_events`.
- SQLite (Offline Tests): adds `notifications` table.

---

## 4. Detailed Implementation Plan

1. Add `Notification` entity to `models/entities.py` and notification CRUD methods to `OperationalRepository`, `FirestoreOperationalRepository`, and `SQLiteOperationalRepository`.
2. Implement `backend/app/services/hitl_service.py` with full RBAC scope enforcement, manager resolution, mandatory comments, controlled post-approval revalidation/execution (`auto_commit=False` default, `auto_commit=True` controlled commit), hash-chained auditing, and persistent notifications.
3. Implement `backend/app/api/v1/approvals.py` exposing `/api/v1/approvals/*` and `/api/v1/notifications/*`.
4. Mount routers in `backend/app/main.py`.
5. Write comprehensive unit & API integration tests in `backend/tests/test_f06_hitl_approvals.py` and execute the full `F01`–`F06` test suite.

---

## 5. Acceptance Criteria

- [x] `POST /api/v1/approvals/escalate` creates a persisted `HITLException` assigned to an active `SALES_MANAGER` in the same distributor, notifies the manager, and emits hash-chained `HITL_ESCALATED` audit event.
- [x] Hard-`BLOCKED` transactions cannot be escalated (`409`); duplicate pending escalations are prevented idempotently.
- [x] `GET /api/v1/approvals` and `GET /api/v1/approvals/{id}` enforce role visibility and enrich manager review with live Odoo ledger context.
- [x] `POST /api/v1/approvals/{id}/approve` requires `SALES_MANAGER` role, valid assignment/distributor scope, and non-empty comment; defaults to `auto_commit=False` (promotes to `APPROVED` without silently committing); subsequent rep commit revalidates and posts to ERP (`COMPLETED`).
- [x] `POST /api/v1/approvals/{id}/approve` with `auto_commit=True` verifies valid representative confirmation, revalidates policy, and executes controlled ERP commit.
- [x] `POST /api/v1/approvals/{id}/reject` marks exception & transaction `REJECTED`, blocks subsequent commit (`409`), and notifies the representative.
- [x] Unauthorized roles (rep, admin, auditor) and out-of-scope managers receive `403 Forbidden`.
- [x] In-app notifications (`GET /api/v1/notifications`, `POST /api/v1/notifications/{id}/read`) persist and mark read cleanly.
- [x] All `F01`–`F06` automated tests pass with zero regressions (37/37).

---

## 6. Testing Plan & Verification Strategy

- **Unit & API tests (`backend/tests/test_f06_hitl_approvals.py`):**
  - Full HITL Approval Path (`auto_commit=False`): Lakshmi Traders `KV-RET-003` `CREDIT_HOLD` → rep validates (`REQUIRES_APPROVAL`) → confirms read-back → escalates to manager → manager inspects live ledger via `GET /api/v1/approvals/{id}` → manager approves with comment → transaction is `APPROVED` (not yet committed!) → rep receives notification → rep commits → Odoo balance updated (`COMPLETED`)!
  - Explicit `auto_commit=True` Path: return exceeding `RETURN_CAP` → rep confirms & escalates → manager approves with `auto_commit=True` → backend revalidates & commits immediately to Odoo (`COMPLETED`, `erp_result` returned)!
  - Rejection Path: manager rejects with comment → transaction `REJECTED` → rep receives rejection notification → rep commit attempt blocked (`409`).
  - Scope & Security Tests: rep cannot approve (`403`), admin cannot approve (`403`), auditor cannot approve (`403`), manager from `dist_02` cannot approve `dist_01` exception (`403`), unassigned manager cannot approve (`403`), missing/blank comment fails (`422`), double-approving already approved exception fails (`409`), escalating hard-`BLOCKED` txn fails (`409`), notifications mark-as-read works & prevents reading another user's notification (`403`).
- **Regression tests:** Re-run `F01`–`F05` tests.

---

## 7. Post-Implementation Record

### Files Created / Modified
- **Created:**
  - `backend/app/services/hitl_service.py` — Authoritative `HITLService` (`escalate_hitl`, RBAC-scoped `list_exceptions` & `get_exception_detail` enriched with live Odoo ledger, strict manager-scoped `approve_exception` with `auto_commit=False` default & controlled revalidated commit on `auto_commit=True`, `reject_exception`, hash-chained audit logging, and persistent notifications).
  - `backend/app/api/v1/approvals.py` — `/api/v1/approvals/{escalate, "", {id}, {id}/approve, {id}/reject}` and `/api/v1/notifications/{"", {id}/read}`.
  - `backend/tests/test_f06_hitl_approvals.py` — 3 comprehensive test suites covering full HITL approval & controlled commit (`auto_commit=False`), explicit `auto_commit=True` with confirmation guard, rejection workflow, strict manager/distributor/role scope security, notifications, and audit chain integrity.
- **Modified:**
  - `backend/app/models/entities.py` (added `Notification` entity).
  - `backend/app/persistence/interfaces.py`, `firestore_repo.py`, `sqlite_repo.py` (added persistent `notifications` CRUD).
  - `backend/app/main.py` (mounted `approvals_router` and `notifications_router`).
  - `DEVELOPMENT_PROGRESS.md`, `docs/REQUIREMENT_TRACEABILITY_MATRIX.md`.

### Key Technical Decisions
- **No Silent Auto-Commit on Approval:** Strictly follows `masterPrompt.md` Section B.9 by defaulting `auto_commit=False`. When `auto_commit=True` is explicitly sent by an authorized manager, the backend still verifies the representative's valid confirmation and revalidates live Odoo policy before posting to Odoo.
- **Strict Manager Scope Enforcement:** Managers can only decide exceptions explicitly assigned to them within their own distributor; admins, auditors, representatives, and other managers receive HTTP `403 Forbidden`.

### Impact on Existing Features
- Zero breaking changes; all 34 prior `F01`–`F05` tests continue to pass cleanly alongside all 3 new `F06` suites.

### Automated Test Results
- **`pytest backend/tests -v`:** **37 passed, 0 failed** in `11.42s`.

### Known Limitations / Outstanding Issues
- Real-time WebSocket notification push will integrate alongside the WebSocket gateway in `F08`/`F12`; persisted REST polling (`GET /api/v1/notifications`) is fully functional now.
- Governance Agent Gateway tool wrapper (`escalate_hitl`) is scoped to `F07`.

---

## 8. Post-Approval Amendment (`07beea2` — Pre-Escalation Rep Confirmation Gate)

- **Commit:** `07beea2025840cd7d917bb2d5a726c6507a392e2` (`feat(hitl): require rep confirmation before HITL escalation in UI, API, and voice mode`)
- **Behavior Change:** Manager escalation is now strictly gated on an active, unexpired, version-matched representative `TransactionConfirmation` so unconfirmed drafts cannot reach a Sales Manager's queue.
- **Exact File & Contract Changes:**
  - `backend/app/services/transaction_service.py`: Extracted shared `TransactionService.verify_active_confirmation(..., action_label=...)` from `_verify_confirmation_for_commit(...)`.
  - `backend/app/services/hitl_service.py`: `HITLService.escalate_hitl(...)` now accepts `confirmation_id: str | None = None`, resolves `confirmation_id or txn.confirmation_id or ""`, verifies it via `verify_active_confirmation(..., action_label="escalate a transaction for manager approval")` (raising `409 CONFIRMATION_REQUIRED` if missing/invalidated/expired), and logs `confirmation_id` and `transaction_version` in `HITL_ESCALATED` `request_metadata`.
  - `backend/app/api/v1/approvals.py`: Added optional `confirmation_id: str | None` on `EscalateHITLRequest` and passed it through `escalate_transaction(...)`.
  - `backend/tests/test_f06_hitl_approvals.py`: Added confirmation before escalation in `test_hitl_approve_with_explicit_auto_commit` and asserted that escalating without confirmation fails with `409 CONFIRMATION_REQUIRED`.

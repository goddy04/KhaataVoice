# F07: Governance Agent Gateway & Stateful Agentic Tool Loop

- **Status:** Completed – Approved
- **Master Prompt Mapping:** Phase 5; Sections D.3 (Governance Agent Gateway), D.4 (Stateful Agentic Loop), D.5 (Tool Contracts), D.6 (Context and Session Management), D.7 (Failure Handling), G (Agent Sessions), H (RBAC)
- **Dependencies:** `F02`, `F03`, `F04`, `F05`, `F06` (All Completed – Approved)

---

## 1. Objectives & Requirements

Build the backend-controlled **Governance Agent Gateway** and persisted **Stateful Agentic Loop (`READ → CONFIRM → ACT`)** that sits between Gemini (wired in `F08`) and all enterprise tools, guaranteeing that security, policy enforcement, confirmation integrity, and session state are 100% server-side:

1. **Governance Agent Gateway (`GovernanceAgentGateway`):**
   - Strictly allowlists registered enterprise tools (`ALLOWED_TOOL_NAMES`) — any unregistered or arbitrary tool name is blocked server-side (`403 TOOL_NOT_ALLOWED`) and logged to the SHA-256 hash-chained audit trail (`AGENT_TOOL_BLOCKED`).
   - Enforces on every invocation:
     - Active, unexpired, non-closed `AgentSession` owned by the authenticated acting user (`session.user_id == actor.id`).
     - Server-side RBAC (`Permission.AGENT_SESSION_USE` + underlying retailer-assignment and transaction ownership checks).
     - Strict Pydantic v2 argument schema validation before execution.
     - Tool execution timeout protection (`AGENT_TOOL_TIMEOUT_SECONDS = 20`).
     - Complete auditability in BOTH `session.context_metadata["tool_invocations"]` AND BigQuery/SQLite `audit_events` (`actor_type = AGENT`, `session_id`, `transaction_id`, `tool_name`, scrubbed args/result, duration).
2. **Strict Tool Contracts (Section D.5) + Gemini Function Declarations:**
   - `get_retailer_ledger(retailer_id)` — Live Odoo ERP ledger retrieval + retailer scoping; transitions session `RETRIEVING_LEDGER` → `PROCESSING`.
   - `draft_or_update_transaction(retailer_id, cash_received, return_amount, return_type, notes)` — Creates v1 draft or updates existing active draft (automatically bumping `transaction_version` and invalidating prior confirmations on barge-in corrections!).
   - `check_policy(transaction_id?)` — Evaluates live Odoo + Firestore policies; transitions session `VALIDATING_POLICY` → `AWAITING_CONFIRMATION` (`ALLOWED`), `AWAITING_MANAGER_APPROVAL` (`REQUIRES_APPROVAL`), or `FAILED` (`BLOCKED`).
   - `record_confirmation(confirmation_text, expected_version, transaction_id?)` — Persists version-bound confirmation via `TransactionService.confirm_transaction()`.
   - `commit_txn(transaction_id, confirmation_id, idempotency_key?)` — Executes idempotent, revalidated, confirmation-verified Odoo ERP commit; transitions session `COMMITTING` → `COMPLETED` (only after Odoo confirms!) or `FAILED`.
   - `escalate_hitl(transaction_id, policy_violation?, reason?)` — Creates manager approval exception via `HITLService.escalate_hitl()`; transitions session to `AWAITING_MANAGER_APPROVAL`.
   - Exports official `google-genai` compatible tool schemas (`get_gemini_tool_declarations()`) consumed directly by `F08`.
3. **Stateful Agent Session & 11-State Machine (`AgentSessionService`, Section D.6):**
   - Persists `AgentSession` in Cloud Firestore (`agent_sessions`) / SQLite across all **11 explicit states**:
     `IDLE`, `LISTENING`, `PROCESSING`, `RETRIEVING_LEDGER`, `VALIDATING_POLICY`, `AWAITING_CONFIRMATION`, `AWAITING_MANAGER_APPROVAL`, `COMMITTING`, `COMPLETED`, `FAILED`, `NEEDS_CLARIFICATION`.
   - Stores `context_metadata` (`transcript`, `extracted_transaction`, `transaction_version`, `validation_result`, `confirmation_status`, `approval_status`, `tool_invocations`, `erp_execution_status`, `last_activity_at`) — never storing raw audio.
   - Enforces session expiration (`AGENT_SESSION_TTL_MINUTES = 60`) and rejects events/tool calls on closed or expired sessions (`409`).
4. **Agent Session REST APIs (Section G):**
   - `POST /api/v1/agent/sessions` — Create a new `AgentSession` (`IDLE`).
   - `GET /api/v1/agent/sessions` — List RBAC-scoped sessions (reps own only; managers/admins/auditors distributor-wide).
   - `GET /api/v1/agent/sessions/{session_id}` — Retrieve full persisted session state, active transaction, and tool call log.
   - `POST /api/v1/agent/sessions/{session_id}/events` — Dispatch session events (`STATE_TRANSITION`, `TRANSCRIPT_APPEND`, `TOOL_CALL`, `BARGE_IN_CORRECTION`, `CLARIFICATION_REQUESTED`).
   - `POST /api/v1/agent/sessions/{session_id}/close` — Close session (`ended_at = utc_now()`) and emit `AGENT_SESSION_CLOSED` audit event.

---

## 2. Expected Behaviour

- Representative starts a session (`POST /api/v1/agent/sessions`) → `IDLE`.
- **READ phase:** Agent invokes `get_retailer_ledger` (`KV-RET-001`), `draft_or_update_transaction` (`₹10,000 cash + ₹2,000 damaged return`), and `check_policy` → session automatically advances through `RETRIEVING_LEDGER` → `VALIDATING_POLICY` → `AWAITING_CONFIRMATION` with persisted `context_metadata`.
- **CORRECTION / BARGE-IN:** Agent invokes `draft_or_update_transaction` with corrected amount (`₹12,000`) → `transaction_version` bumps to `2`, any prior confirmation is invalidated, and attempting `commit_txn` with the stale confirmation fails cleanly!
- **CONFIRM phase:** Agent invokes `record_confirmation` bound to `v2` → backend persists confirmation.
- **ACT phase (Valid):** Agent invokes `commit_txn` → transitions `COMMITTING` → `COMPLETED` with real Odoo ERP reference & updated balance.
- **ACT phase (Policy Exception):** For Lakshmi Traders (`KV-RET-003`, `CREDIT_HOLD`), `check_policy` returns `REQUIRES_APPROVAL`; attempting `commit_txn` is blocked; invoking `escalate_hitl` creates a real manager exception and sets session state to `AWAITING_MANAGER_APPROVAL`.
- Attempting an unregistered tool (e.g., `delete_database` or `override_credit_limit`) is immediately rejected (`403`) and logged as `AGENT_TOOL_BLOCKED` in the SHA-256 hash-chained audit trail.
- Non-representative roles (`AUDITOR`, `SALES_MANAGER`, `DISTRIBUTOR_ADMIN`) attempting to open a field voice session or invoke tools receive `403`.

---

## 3. Architectural & Component Changes

### Backend
- `.env.example` & `backend/app/core/config.py` — Add `AGENT_SESSION_TTL_MINUTES=60` and `AGENT_TOOL_TIMEOUT_SECONDS=20`.
- `backend/app/core/exceptions.py` — Add `ToolNotAllowedError` (`403`) and `ToolTimeoutError` (`504`).
- `backend/app/agent/__init__.py`
- `backend/app/agent/tool_schemas.py` — Strict Pydantic v2 input/output schemas for all 6 governed tools + `get_gemini_tool_declarations()`.
- `backend/app/agent/session_service.py` — Persisted `AgentSessionService` managing the 11-state machine, transcript/context metadata, TTL expiration, and RBAC-scoped session reads.
- `backend/app/agent/governance_gateway.py` — `GovernanceAgentGateway` mediating every tool invocation with allowlist enforcement, RBAC, retailer scoping, confirmation checks, timeout protection, session state updates, and hash-chained audit logging.
- `backend/app/api/v1/agent_sessions.py` — `/api/v1/agent/sessions` REST endpoints.
- `backend/app/main.py` — Mount `agent_sessions_router`.

### Frontend
- None in `F07` (Voice Assistant UI is scoped to `F12`).

### Database / Persistence
- Uses existing `agent_sessions` collection in Cloud Firestore (or SQLite in offline tests) and `audit_events` in BigQuery (`khaatavoice_audit`). Zero schema changes needed.

---

## 4. Detailed Implementation Plan

1. Add `agent_session_ttl_minutes` & `agent_tool_timeout_seconds` to `Settings`/`.env.example` and `ToolNotAllowedError`/`ToolTimeoutError` to `exceptions.py`.
2. Create `backend/app/agent/tool_schemas.py` with strict Pydantic input models and Gemini Live API function declarations.
3. Create `backend/app/agent/session_service.py` implementing the 11-state persisted session lifecycle.
4. Create `backend/app/agent/governance_gateway.py` wiring all 6 governed tools (`get_retailer_ledger`, `draft_or_update_transaction`, `check_policy`, `record_confirmation`, `commit_txn`, `escalate_hitl`) onto `OdooERPAdapter`, `TransactionService`, `HITLService`, and `AuditService`.
5. Create `backend/app/api/v1/agent_sessions.py` and mount in `backend/app/main.py`.
6. Write comprehensive automated tests in `backend/tests/test_f07_governance_agent.py` covering normal `READ → CONFIRM → ACT`, correction/barge-in invalidation, HITL escalation, unregistered tool bypass blocking, cross-user session hijacking protection, unassigned retailer block, closed/expired session rejection, timeout handling, and audit chain verification.
7. Run full `F01`–`F07` automated test suite.

---

## 5. Acceptance Criteria

- [x] `POST /api/v1/agent/sessions`, `GET /api/v1/agent/sessions`, `GET /{id}`, `POST /{id}/events`, and `POST /{id}/close` work end to end and persist in Firestore / SQLite.
- [x] Full `READ → CONFIRM → ACT` loop succeeds through the Governance Agent Gateway (`get_retailer_ledger` → `draft_or_update_transaction` → `check_policy` → `record_confirmation` → `commit_txn`) and updates ERP ledger.
- [x] Barge-in correction (`draft_or_update_transaction`) bumps version, invalidates prior confirmation, and blocks stale-confirmation `commit_txn`.
- [x] Policy violation path routes cleanly through `check_policy` → `escalate_hitl` → `AWAITING_MANAGER_APPROVAL` and blocks unapproved `commit_txn`.
- [x] Unregistered tool names are rejected (`403 TOOL_NOT_ALLOWED`) and logged as `AGENT_TOOL_BLOCKED`.
- [x] Cross-user session access, unauthorized role session creation, and unassigned retailer tool calls are blocked (`403`).
- [x] Closed and expired sessions reject further events/tool calls (`409`).
- [x] Tool timeout raises `ToolTimeoutError` (`504`) and records failure in session + audit log.
- [x] `get_gemini_tool_declarations()` returns valid structured tool declarations ready for `F08`.
- [x] All `F01`–`F07` automated tests pass with zero regressions (40/40).

---

## 6. Testing Plan & Verification Strategy

- **Unit & API tests (`backend/tests/test_f07_governance_agent.py`):**
  - Complete `READ → CONFIRM → ACT` combined payment + damaged-return transaction via `POST /api/v1/agent/sessions/{id}/events` (`TOOL_CALL`), verifying all state transitions (`IDLE` → `RETRIEVING_LEDGER` → `AWAITING_CONFIRMATION` → `COMPLETED`), tool invocation history, and Odoo balance update.
  - Mid-session barge-in correction (`₹10,000` → `₹12,000`), verifying confirmation invalidation, blocked stale commit, re-confirm v2, and successful v2 commit.
  - HITL escalation path via `check_policy` → `escalate_hitl` on Lakshmi Traders `KV-RET-003` (`CREDIT_HOLD`).
  - Security tests: unregistered tool (`override_credit_limit`) -> `403` + `AGENT_TOOL_BLOCKED` audit; unassigned retailer `get_retailer_ledger` -> `403`; Rep 2 trying to call tools on Rep 1's session -> `403`; Manager/Auditor trying to create voice session -> `403`; closed session & expired session -> `409`; simulated tool timeout -> `504`.
  - Gemini tool declaration export validation (`get_gemini_tool_declarations()`).
  - SHA-256 audit chain remains `intact: True`.
- **Regression tests:** Re-run `F01`–`F06`.

---

## 7. Post-Implementation Record

### Files Created / Modified
- **Created:**
  - `backend/app/agent/__init__.py`
  - `backend/app/agent/tool_schemas.py` — Strict Pydantic v2 input schemas (`extra="forbid"`) for all 6 governed tools (`get_retailer_ledger`, `draft_or_update_transaction`, `check_policy`, `record_confirmation`, `commit_txn`, `escalate_hitl`), `ToolExecutionResult`, and `get_gemini_tool_declarations()`.
  - `backend/app/agent/session_service.py` — Persisted 11-state `AgentSessionService` managing Firestore/SQLite sessions, bounded transcript history, TTL expiration (`AGENT_SESSION_TTL_MINUTES`), and RBAC-scoped session reads.
  - `backend/app/agent/governance_gateway.py` — `GovernanceAgentGateway` enforcing tool allowlist (`403 TOOL_NOT_ALLOWED`), active owned session check, RBAC + retailer scoping, Pydantic schema validation, execution timeout (`504 TOOL_TIMEOUT`), stateful 11-state transitions, session tool call history, and SHA-256 hash-chained compliance audits (`actor_type=AGENT`), plus `execute_tool_async()` for `F08` WebSockets.
  - `backend/app/api/v1/agent_sessions.py` — `/api/v1/agent/tools`, `POST/GET /api/v1/agent/sessions`, `GET /sessions/{id}`, `POST /sessions/{id}/events`, `POST /sessions/{id}/close`.
  - `backend/tests/test_f07_governance_agent.py` — 3 comprehensive workflow & security test suites (full `READ → CONFIRM → ACT` loop, barge-in invalidation + HITL escalation, and allowlist/RBAC/hijack/timeout/expiry enforcement).
- **Modified:**
  - `.env.example` & `backend/app/core/config.py` (`AGENT_SESSION_TTL_MINUTES=60`, `AGENT_TOOL_TIMEOUT_SECONDS=20`).
  - `backend/app/core/exceptions.py` (`ToolNotAllowedError` `403`, `ToolTimeoutError` `504`).
  - `backend/app/main.py` (mounted `agent_sessions_router`).
  - `DEVELOPMENT_PROGRESS.md`, `docs/REQUIREMENT_TRACEABILITY_MATRIX.md`.

### Key Technical Decisions
- **Backend-Controlled Security Boundary:** Even if a prompt injection or hallucinated LLM attempts to call an unregistered tool, skip `record_confirmation`, use a stale confirmation after a correction, or query an unassigned retailer, `GovernanceAgentGateway` deterministically blocks the call server-side and records it in BigQuery `khaatavoice_audit.audit_events`.
- **Dual Sync/Async Execution:** `GovernanceAgentGateway.execute_tool()` serves REST endpoints cleanly while `execute_tool_async()` wraps execution in `asyncio.to_thread()` ready for `F08` Gemini Live WebSocket streaming.

### Impact on Existing Features
- Zero breaking changes; all 37 existing `F01`–`F06` tests continue to pass alongside all 3 new `F07` suites.

### Automated Test Results
- **`pytest backend/tests -v`:** **40 passed, 0 failed** in `16.53s`.

### Known Limitations / Outstanding Issues
- Real-time bidirectional Vertex AI Gemini Live audio streaming & WebSocket gateway are scoped to **`F08`** and will invoke `GovernanceAgentGateway.execute_tool_async()` directly on every Gemini `tool_call`.

---

## 8. Post-Approval Amendment (`07beea2` — Voice Confirmation Before Escalation)

- **Commit:** `07beea2025840cd7d917bb2d5a726c6507a392e2` (`feat(hitl): require rep confirmation before HITL escalation in UI, API, and voice mode`)
- **Behavior Change:** In voice mode, `REQUIRES_APPROVAL` from `check_policy()` no longer bypasses user read-back confirmation; explicit speaker confirmation is required before `escalate_hitl` can run.
- **Exact File & Contract Changes:**
  - `backend/app/agent/governance_gateway.py`:
    - `_handle_check_policy`: Changed `next_state` so both `ALLOWED` and `REQUIRES_APPROVAL` transition `AgentSession` to `SessionState.AWAITING_CONFIRMATION` (only `BLOCKED` transitions to `FAILED`).
    - `_handle_record_confirmation`: Included `"transaction": txn.model_dump(mode="json")` in tool response payload; keeps `txn.transaction_status == AWAITING_MANAGER_APPROVAL` intact while recording `confirmation_id`.
    - `_handle_escalate_hitl`: Passes `confirmation_id=args.confirmation_id` to `HITLService.escalate_hitl(...)` with `actor_type=ActorType.AGENT`.
  - `backend/app/agent/tool_schemas.py`: Added optional `confirmation_id` field to `EscalateHITLArgs` and updated the `escalate_hitl` Gemini function declaration description & parameters to require `record_confirmation()` before calling `escalate_hitl`.
  - `backend/app/agent/prompts.py`: Updated `MANDATORY STATEFUL TRANSACTION WORKFLOW` so on `REQUIRES_APPROVAL`, the voice agent explains the violation, asks the speaker to confirm escalating to the Sales Manager, treats explicit affirmative speech (`Yes`, `Haan`, `Confirm`, `Bhej do`, `Sari`, etc.) as confirmation, calls `record_confirmation()`, and then calls `escalate_hitl(confirmation_id=..., policy_violation=..., reason=...)`.
  - `backend/tests/test_f07_governance_agent.py`: Verified calling `escalate_hitl` without `record_confirmation` fails (`CONFIRMATION_REQUIRED`), `check_policy -> REQUIRES_APPROVAL` sets session to `AWAITING_CONFIRMATION`, and `record_confirmation` → `escalate_hitl` transitions session to `AWAITING_MANAGER_APPROVAL`.

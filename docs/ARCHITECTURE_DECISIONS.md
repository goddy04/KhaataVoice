# KhaataVoice — Architecture Decision Register (ADR)

This register documents material technical and architectural decisions finalized for KhaataVoice, resolving the open questions in Section O of [`masterPrompt.md`](../masterPrompt.md).

---

## Summary Table

| ADR ID | Topic | Status | Target Feature | Summary |
|---|---|---|---|---|
| `ADR-001` | Authoritative Financial Source of Truth (Live Odoo ERP vs. Firestore) | **Accepted** | `F01`, `F03`, `F04` | Live **Odoo** ERP is the authoritative financial ledger (retailers, balances, credit limits, seed policies, payment/return postings). Cloud Firestore stores operational workflow state, sessions, confirmations, HITL queue, and ERP references only. |
| `ADR-002` | Persistent Database & Analytics Strategy (GCP Firestore + BigQuery) | **Accepted** | `F01`, `F05`, `F10` | Default `DATA_BACKEND=gcp` connecting via keyless ADC to live Cloud Firestore (`khaatavoice-prod`, `(default)` in `asia-south1`) and BigQuery (`khaatavoice_audit` in `asia-south1`, auto-creating tables). Optional `sqlite` adapter strictly for offline unit testing; active persistence mode badge displayed in UI. |
| `ADR-003` | Gemini Live API & Vertex AI Integration Path (`google-genai` SDK) | **Accepted** | `F08`, `F09` | Official `google-genai` Python SDK defaulting to `GEMINI_PROVIDER=vertexai` (`vertexai=True`, `GOOGLE_CLOUD_PROJECT=khaatavoice-prod`, `GOOGLE_CLOUD_LOCATION=us-central1`, optional `global` for standard text calls) with keyless ADC (locally via `gcloud`, on Cloud Run via `khaatavoice-backend` Service Account). Optional `ai_studio` fallback via `GEMINI_API_KEY`. |
| `ADR-004` | Governance Agent Gateway Implementation | **Accepted** | `F07` | Implemented as a dedicated backend authorization & audit gateway in FastAPI enforcing server-side RBAC, retailer scoping, policy validation, and confirmation-version checks on every agent tool call. |
| `ADR-005` | SIP Telephony Bridge Scope | **Accepted** | Post-MVP / Optional | Isolated behind an optional adapter interface per Section E.5 so telephony complexity does not block the primary React Web Audio PWA workflow. |
| `ADR-006` | Unit Economics Pricing & Measurement Separation | **Accepted** | `F10`, `F13` | Every cost record persisted in BigQuery (`khaatavoice_audit`) tags `measurement_type` (`MEASURED` vs. `ESTIMATED`) and `pricing_source`, keeping measured Gemini token/audio telemetry separate from admin-configured manual/infrastructure assumptions. |
| `ADR-007` | Mandatory Pre-Escalation Representative Confirmation (`07beea2`) | **Accepted** | `F04`, `F06`, `F07`, `F11` | HITL manager escalation (`POST /api/v1/approvals/escalate`, `escalate_hitl` tool, and UI) requires an active, version-matched, non-expired representative `TransactionConfirmation` first; edits invalidate prior confirmations and require fresh confirmation before escalating. |
| `ADR-008` | Zero-Balance & Overpayment Collection Hard Block | **Accepted** | `F04`, `F06`, `F07` | `PolicyEngine.check_policy` hard-blocks (`BLOCK` / `REJECTED`) any cash collection or return (`total_accounted_value > 0`) when the retailer's live Odoo `outstanding_balance <= 0.00` (`ODOO_ZERO_BALANCE_COLLECTION`) or when `total_accounted_value > current_outstanding` (`ODOO_OVERPAYMENT_EXCEEDS_BALANCE`). |
| `ADR-009` | Toggleable Jury Quick Login with Credential Fallback | **Accepted** | `F02`, `F11` | `/login` defaults to a **Quick Login** toggle (`On`) listing active users grouped by role for one-click JWT sign-in via `/api/v1/auth/quick-login`, controlled by `JURY_QUICK_LOGIN_ENABLED`; toggling **Off** (or disabling server-side) renders the standard Argon2id email/password form (`/api/v1/auth/login`). |

---

## Detailed Decisions

### ADR-001: Live Odoo ERP as Authoritative Financial Source of Truth
- **Decision:** Integrate directly with the deployed live **Odoo** ERP instance via a dedicated `OdooERPAdapter` implementing the `ERPIntegrationAdapter` interface (using Odoo's official RPC API).
- **Configuration & Security:** Connection details (`ODOO_URL`, `ODOO_DB`, `ODOO_USERNAME`, `ODOO_PASSWORD` / `ODOO_API_KEY`) are supplied exclusively through environment variables / Secret Manager and never committed to source control.
- **Seed Policies & Credit Limits:** Retailer credit limits and seed credit policies live in Odoo and are retrieved dynamically through the adapter (combined with distributor-level policy rules managed in Firestore).
- **No Competing Ledger:** Firestore never acts as an independently editable financial ledger; it only tracks workflow drafts, versions, confirmations, HITL approvals, and persisted Odoo transaction IDs (`external_erp_transaction_id`).

### ADR-002: Cloud Firestore + BigQuery with Keyless ADC (`DATA_BACKEND=gcp`)
- **Decision:** Default to live Google Cloud persistence (`DATA_BACKEND=gcp`) using:
  - `google-cloud-firestore` (`firestore.Client(project=GOOGLE_CLOUD_PROJECT, database=FIRESTORE_DATABASE)`) targeting `(default)` Native-mode in `asia-south1` for operational entities (`users`, `retailers`, `transactions`, `agent_sessions`, `transaction_confirmations`, `policy_rules`, `hitl_exceptions`).
  - `google-cloud-bigquery` (`bigquery.Client(project=GOOGLE_CLOUD_PROJECT)`) targeting existing dataset `khaatavoice_audit` (`asia-south1`) for `audit_events` and `transaction_usage_costs`, auto-creating tables if they do not exist.
- **Keyless Auth:** Zero hardcoded JSON key paths or service-account JSON files in the repository or `.env`. Relies strictly on Application Default Credentials (ADC) locally and the attached `khaatavoice-backend` Service Account on Cloud Run.
- **Offline Unit-Test Fallback:** An isolated `sqlite` repository/analytics adapter (`DATA_BACKEND=sqlite`) is maintained exclusively for fast offline unit tests and CI without GCP network calls. The active persistence mode (`GCP_LIVE` vs `SQLITE_TEST`) is explicitly surfaced in API health responses and UI badges.

### ADR-003: Official `google-genai` SDK with Vertex AI Default & Keyless ADC
- **Decision:** Use the official `google-genai` Python SDK.
- **Default Provider:** `GEMINI_PROVIDER=vertexai` initializes `genai.Client(vertexai=True, project=GOOGLE_CLOUD_PROJECT, location=GOOGLE_CLOUD_LOCATION)` using `GOOGLE_CLOUD_PROJECT=khaatavoice-prod` and `GOOGLE_CLOUD_LOCATION=us-central1` (with `global` configurable for standard text calls).
- **Fallback Provider:** `GEMINI_PROVIDER=ai_studio` uses `GEMINI_API_KEY` as an optional fallback.
- **Security:** No Gemini credentials are ever exposed to the React frontend; all audio and tool interactions terminate at the FastAPI backend gateway.

### ADR-007: Mandatory Pre-Escalation Representative Confirmation (`07beea2`)
- **Commit Reference:** `07beea2025840cd7d917bb2d5a726c6507a392e2`
- **Decision:** Representatives must explicitly confirm the exact versioned transaction (`TransactionConfirmation`) **before** a policy-exception transaction can be escalated to a Sales Manager via REST API, UI, or Voice Mode.
- **Merge / Agent Contract:**
  - `TransactionService.verify_active_confirmation(...)` is the shared enforcement point for both ERP commit and HITL escalation.
  - Calling `POST /api/v1/approvals/escalate` or voice tool `escalate_hitl` without an active confirmation for the current `transaction_version` returns HTTP `409` (`CONFIRMATION_REQUIRED`).
  - In voice mode (`GovernanceAgentGateway._handle_check_policy`), a `REQUIRES_APPROVAL` decision transitions the `AgentSession` to `AWAITING_CONFIRMATION` (NOT directly to `AWAITING_MANAGER_APPROVAL`) so the agent reads back the transaction and waits for explicit user speech confirmation before calling `record_confirmation()` followed by `escalate_hitl()`.

### ADR-008: Zero-Balance & Overpayment Collection Hard Block
- **Decision:** In [`PolicyEngine.check_policy`](../backend/app/services/policy_engine.py), collections/returns (`total_accounted_value = cash_received + return_amount > 0`) are hard-blocked (`ApprovalRequirement.BLOCK`) whenever:
  1. `current_outstanding <= 0.00` (`ODOO_ZERO_BALANCE_COLLECTION`), or
  2. `total_accounted_value > current_outstanding` (`ODOO_OVERPAYMENT_EXCEEDS_BALANCE`).
- **Merge / Agent Contract:**
  - Hard-blocked transactions transition to `REJECTED` (`SessionState.FAILED` in voice mode) and cannot be confirmed, HITL-escalated, or committed to Odoo.
  - Because `check_policy` runs both during validation and immediately prior to Odoo commit, zero-balance / overpayment collections cannot slip through even if concurrent payments cleared the Odoo balance mid-workflow.
  - When integrating future **credit order** flows (`sale.order`), evaluate only collection/return credits (not new order amounts) against these two guards.

### ADR-009: Toggleable Jury Quick Login with Standard Credential Fallback
- **Decision:** Provide one-click role switching on `/login` (`Quick Login` toggle defaulted to `On`) for jury demonstrations while preserving full Argon2id password authentication when toggled `Off` or disabled by server config (`JURY_QUICK_LOGIN_ENABLED=false`).
- **Merge / Agent Contract:**
  - `GET /api/v1/auth/quick-login-users` exposes sanitized `UserPublicProfile` entries for `ACTIVE` users only (never `password_hash`).
  - `POST /api/v1/auth/quick-login` enforces `jury_quick_login_enabled` and `ACTIVE` account status, issues a standard short-lived JWT with full server-side RBAC/token revocation, and records `AUTH_LOGIN` (`auth_mode: "jury_quick_login"`) to audit logs.
  - All existing `POST /api/v1/auth/login` password/rate-limiting protections remain intact and active whenever `Quick Login` is toggled `Off`.

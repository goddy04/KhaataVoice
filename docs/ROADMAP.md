# KhaataVoice — Development Roadmap (Finalized Architecture)

This roadmap breaks down the complete **KhaataVoice** specification in [`masterPrompt.md`](../masterPrompt.md) into **14 sequential, independently implementable and testable features**, strictly governed by the incremental approval workflow in [`procedureToFollow.md`](../procedureToFollow.md):

> **Document → Implement → Summarize → Provide Testing Instructions → Wait for Approval → Proceed to Next Feature**

---

## 1. Confirmed Architecture & Stack Decisions

All four Section O architecture questions are resolved (recorded in [`docs/ARCHITECTURE_DECISIONS.md`](ARCHITECTURE_DECISIONS.md)):

1. **AI & Voice (`google-genai` SDK):** Defaults to **Vertex AI** (`GEMINI_PROVIDER=vertexai`, `vertexai=True`, `GOOGLE_CLOUD_PROJECT=khaatavoice-prod`, `GOOGLE_CLOUD_LOCATION=us-central1`, optional `global` for standard text calls) using **keyless ADC** (locally via `gcloud`, on Cloud Run via `khaatavoice-backend` Service Account). Optional `GEMINI_PROVIDER=ai_studio` fallback via `GEMINI_API_KEY`.
2. **Authoritative ERP / Financial Ledger (Live Odoo ERP):** Integrates directly with the deployed live **Odoo** ERP instance via a dedicated backend `OdooERPAdapter` (`ODOO_URL`, `ODOO_DB`, `ODOO_USERNAME`, `ODOO_PASSWORD` configured via env/secrets, never committed). Odoo is the authoritative financial ledger for retailers, balances, credit limits, seed policies, payments, and returns.
3. **Operational DB & Analytics (`DATA_BACKEND=gcp` Default):**
   - **Cloud Firestore** (`google-cloud-firestore`, `(default)` Native-mode in `asia-south1`, project `khaatavoice-prod`) for users, retailer references, policies, transaction workflow state, agent sessions, confirmations, and HITL exceptions.
   - **BigQuery** (`google-cloud-bigquery`, dataset `khaatavoice_audit`, location `asia-south1`, auto-creating tables if absent) for tamper-resistant compliance audit logs and per-transaction unit economics records.
   - Clean repository/analytics adapter abstraction with keyless ADC; optional `DATA_BACKEND=sqlite` fallback strictly for offline unit testing; active persistence & ERP integration mode badges explicitly displayed in the UI.
4. **Seed Policies:** Sourced directly from the deployed Odoo application and evaluated dynamically alongside admin-configured rules.

---

## 2. System Boundaries

1. **Client Application (React + TypeScript + Web Audio API PWA)** — Voice-first field UI and role-based enterprise dashboards; never holds Gemini or ERP credentials.
2. **Audio / Session Gateway (FastAPI WebSockets)** — Manages 16 kHz PCM audio streaming, barge-in signaling, session lifecycles, and reconnection.
3. **Gemini Conversational Agent (`google-genai` Vertex AI Live API)** — Handles real-time Hinglish/Tanglish speech, spoken responses, structured extraction, and tool invocation requests.
4. **Governance Agent Gateway** — Backend security boundary authenticating every tool call, enforcing RBAC and retailer scoping, verifying confirmation versions, and emitting audit logs.
5. **Business Policy Engine** — Authoritative backend rule evaluator combining live Odoo credit limits/seed policies with distributor rules.
6. **Odoo ERP Integration Adapter** — Isolates all financial ledger reads and writes behind a clean contract communicating with the live Odoo ERP server.
7. **Cloud Firestore Operational Store** — Stores workflow state, users, sessions, transaction versions, confirmations, policies, and HITL approval records (never a competing financial ledger).
8. **BigQuery Audit & Unit Economics Pipeline** — Persists compliance audit events and measured/estimated per-transaction cost analytics in `khaatavoice_audit`.

---

## 3. Dependency Graph

```mermaid
flowchart TD
    F01["F01: Foundation, Config & GCP Firestore/BigQuery Layer"] --> F02["F02: Auth, RBAC & Security"]
    F02 --> F03["F03: Live Odoo ERP Integration Adapter (Priority 1)"]
    F02 --> F04["F04: Transactions, Policy Engine & Confirmation"]
    F03 --> F04
    F04 --> F05["F05: BigQuery Audit Pipeline & Admin APIs"]
    F04 --> F06["F06: HITL Exception & Approval Workflow"]
    F05 --> F06
    F03 --> F07["F07: Governance Agent Gateway & Tool Loop"]
    F04 --> F07
    F05 --> F07
    F06 --> F07
    F07 --> F08["F08: Vertex AI Gemini Live Voice Agent"]
    F08 --> F09["F09: Noisy Hinglish Barge-In & Eval Harness (Priority 2)"]
    F05 --> F10["F10: BigQuery Unit Economics & Metering (Priority 3)"]
    F06 --> F10
    F08 --> F10
    F02 --> F11["F11: Frontend Core, PWA & Rep UI"]
    F03 --> F11
    F04 --> F11
    F08 --> F12["F12: Voice Assistant Primary UI"]
    F09 --> F12
    F11 --> F12
    F05 --> F13["F13: Manager, Admin, Audit & Economics UI"]
    F06 --> F13
    F10 --> F13
    F11 --> F13
    F09 --> F14["F14: E2E Verification, Hardening & Cloud Run Deployment"]
    F12 --> F14
    F13 --> F14
```

---

## 4. Feature-by-Feature Roadmap

### F01 — Project Foundation, Configuration & GCP Firestore/BigQuery Persistence Layer
- **Maps to:** Master Prompt Phase 1, Sections E, F, L.
- **Dependencies:** None.
- **Scope:**
  - Monorepo layout (`backend/`, `frontend/`, `docs/`), FastAPI application skeleton, `pydantic-settings` config, non-secret `.env.example` (`DATA_BACKEND=gcp`, `GEMINI_PROVIDER=vertexai`, `GOOGLE_CLOUD_PROJECT=khaatavoice-prod`, `GOOGLE_CLOUD_LOCATION=us-central1`, `FIRESTORE_DATABASE=(default)`, `BIGQUERY_DATASET=khaatavoice_audit`, `BIGQUERY_LOCATION=asia-south1`, Odoo placeholders).
  - Domain models & repository interfaces for all 9 entities (`users`, `retailers`, `transactions`, `agent_sessions`, `transaction_confirmations`, `policy_rules`, `hitl_exceptions`, `audit_events`, `transaction_usage_costs`).
  - Live **Cloud Firestore** repository adapter (keyless ADC via `google-cloud-firestore`) + live **BigQuery** analytics/audit adapter (keyless ADC via `google-cloud-bigquery`, auto-creating tables in `khaatavoice_audit` if missing).
  - Isolated **SQLite** adapter strictly for offline unit tests (`DATA_BACKEND=sqlite`).
  - Health endpoint (`/health` & `/api/v1/system/status`) reporting active persistence mode and integration readiness, CORS, structured logging, OpenAPI setup.

### F02 — Authentication, RBAC & Security Middleware
- **Maps to:** Master Prompt Phases 1–2, Sections G, H.
- **Dependencies:** `F01`.
- **Scope:**
  - Endpoints: `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`.
  - Secure password hashing (Argon2/bcrypt), short-lived JWT access tokens, token revocation tracking in Firestore/repo.
  - Server-side RBAC for all 5 roles (`FIELD_REPRESENTATIVE`, `DELIVERY_REPRESENTATIVE`, `SALES_MANAGER`, `DISTRIBUTOR_ADMIN`, `AUDITOR`) including distributor & retailer assignment scoping.
  - Rate limiting, strict input validation, and sensitive-data redaction in logs.

### F03 — Live Odoo ERP Integration Adapter & Retailer Ledger APIs *(Evaluator Priority 1)*
- **Maps to:** Master Prompt Phase 3, Sections B.5, B.8, C (Priority 1), E.4, G.
- **Dependencies:** `F01`, `F02`.
- **Scope:**
  - Dedicated backend `OdooERPAdapter` implementing `ERPIntegrationAdapter` via Odoo's official RPC API (with zero hardcoded credentials; reads `ODOO_*` env vars).
  - Real Odoo operations: retailer lookup (`res.partner`), live ledger retrieval (outstanding balance, credit limit, available credit, recent payments/returns, account status, Odoo seed credit policy fields), payment posting (`account.payment`), product/damaged-goods return credit-note posting (`account.move`), combined transaction posting, transaction status lookup, idempotent execution guard (preventing duplicate Odoo entries), structured error handling, and ERP audit reference persistence.
  - Explicit integration mode reporting (`LIVE_ODOO_ERP` vs isolated test double only in unit tests).
  - Backend REST endpoints: `GET /api/v1/retailers`, `GET /api/v1/retailers/{id}`, `GET /api/v1/retailers/{id}/ledger`, `GET /api/v1/retailers/{id}/transactions`.

### F04 — Core Transaction Lifecycle, Dynamic Policy Engine & Confirmation Enforcement
- **Maps to:** Master Prompt Phase 2, Sections B.2, B.6, B.7, B.8, G.
- **Dependencies:** `F01`, `F02`, `F03`.
- **Scope:**
  - Strict Pydantic transaction extraction & validation schemas (cash payments, product returns, damaged-goods returns, combined transactions).
  - Dynamic Policy Engine (`check_policy`) combining live Odoo credit limits & Odoo seed policies with Firestore-stored configurable policy rules (credit limits, return caps, permitted transaction types, retailer account status, representative permissions).
  - Versioned transaction state machine (`transaction_version`) + backend-enforced `TransactionConfirmation` bound to exact `(transaction_id, transaction_version)`: edits bump version and invalidate prior confirmations; `commit_txn` blocks unconfirmed/stale commits server-side.
  - Idempotent ERP commit orchestration posting via `OdooERPAdapter`, persisting `external_erp_transaction_id`, and reporting success only after Odoo confirms.
  - REST endpoints: `POST /api/v1/transactions/draft`, `PATCH /api/v1/transactions/{id}`, `POST /api/v1/transactions/{id}/validate`, `POST /api/v1/transactions/{id}/confirm`, `POST /api/v1/transactions/{id}/commit`, `GET /api/v1/transactions`, `GET /api/v1/transactions/{id}`.

### F05 — Immutable BigQuery Audit Pipeline & Admin Management APIs
- **Maps to:** Master Prompt Phases 2 & 7, Sections F.8, G, H.
- **Dependencies:** `F01`, `F02`, `F04`.
- **Scope:**
  - Append-only, hash-chained Audit Event pipeline writing to BigQuery (`khaatavoice_audit.audit_events`) capturing auth events, Odoo ledger reads, policy checks, confirmations, ERP commits, admin edits, and failures (with sensitive-field redaction).
  - Filtered audit query API (date range, actor, retailer, transaction, event type) restricted to `AUDITOR` and `DISTRIBUTOR_ADMIN`.
  - Admin REST APIs: `GET/POST/PATCH /api/v1/admin/users`, `GET/POST/PATCH /api/v1/admin/policies`, Odoo policy sync status, and system/integration health endpoint.

### F06 — Human-in-the-Loop (HITL) Exception Routing & Manager Approval Workflow
- **Maps to:** Master Prompt Phase 7, Sections B.9, G, J (Steps 8–9).
- **Dependencies:** `F02`, `F04`, `F05`.
- **Scope:**
  - `escalate_hitl()` service persisting HITL exceptions in Firestore linked to violated policy, retailer, representative, and authorized `SALES_MANAGER`.
  - REST endpoints: `GET /api/v1/approvals`, `GET /api/v1/approvals/{id}`, `POST /api/v1/approvals/{id}/approve`, `POST /api/v1/approvals/{id}/reject`.
  - Strict manager authorization scope checks, mandatory reason/comment enforcement, and post-approval revalidation + controlled execution workflow.
  - Representative notification mechanism (persisted notification feed + real-time WebSocket event push).

### F07 — Governance Agent Gateway & Stateful Agentic Tool Loop
- **Maps to:** Master Prompt Phase 5, Sections D.3, D.4, D.5, D.6, D.7, G.
- **Dependencies:** `F02`, `F03`, `F04`, `F05`, `F06`.
- **Scope:**
  - Backend-controlled Governance Agent Gateway mediating all tool invocations from Gemini.
  - Strict schema-validated tool registry: `get_retailer_ledger()`, `check_policy()`, `commit_txn()`, `escalate_hitl()`, plus governed draft/confirmation state tools.
  - Server-side identity, RBAC, retailer-scope, confirmation-version, timeout, and duplicate-execution checks on every call, logged to BigQuery `audit_events`.
  - Persisted Agent Session in Firestore with explicit 11-state machine (`IDLE`, `LISTENING`, `PROCESSING`, `RETRIEVING_LEDGER`, `VALIDATING_POLICY`, `AWAITING_CONFIRMATION`, `AWAITING_MANAGER_APPROVAL`, `COMMITTING`, `COMPLETED`, `FAILED`, `NEEDS_CLARIFICATION`).
  - REST endpoints: `POST /api/v1/agent/sessions`, `GET /api/v1/agent/sessions/{id}`, `POST /api/v1/agent/sessions/{id}/events`, `POST /api/v1/agent/sessions/{id}/close`.

### F08 — Vertex AI Gemini Live Voice Streaming & Multilingual Agent
- **Maps to:** Master Prompt Phase 5, Sections B.1, B.2, D.1, D.2, D.7, E.3.
- **Dependencies:** `F07`.
- **Scope:**
  - Official `google-genai` SDK integration defaulting to Vertex AI (`vertexai=True`, keyless ADC, `khaatavoice-prod` / `us-central1`) with optional `ai_studio` fallback via `GEMINI_API_KEY`.
  - WebSocket Audio/Session Gateway (`/ws/v1/agent/sessions/{session_id}`) bridging browser 16 kHz PCM audio ↔ Gemini Live bidirectional audio stream + JSON state/transcript events and automatic Governance Gateway tool-call roundtrips.
  - Multilingual Hinglish & Tanglish system instructions enforcing ambiguity clarification, mandatory spoken read-back, connection/reconnect recovery, and AI usage telemetry capture (audio input/output duration, tokens, retries, model ID).

### F09 — Noisy Field Audio Resilience, Real-Time Barge-In & Voice Evaluation Harness *(Evaluator Priority 2)*
- **Maps to:** Master Prompt Phase 6, Sections B.3, B.4, C (Priority 2), K.4.
- **Dependencies:** `F08`.
- **Scope:**
  - Full-duplex barge-in protocol: detecting incoming user speech during agent playback, immediately halting agent audio output, capturing correction utterances, bumping transaction version, invalidating prior confirmation, revalidating policy, and issuing updated spoken read-back.
  - Noise-resilient VAD tuning, silence/interruption recovery, and low-confidence clarification prompts.
  - Repeatable Voice Evaluation & Demo Harness covering Scenarios A (traffic/shop noise), B (mid-sentence number correction barge-in), C (mixed Hinglish/Tanglish combined cash + damaged return), and D (ambiguous speech clarification), generating a measured accuracy & limitations report (zero fabricated metrics).

### F10 — BigQuery Per-Transaction Unit Economics Engine & Usage Metering *(Evaluator Priority 3)*
- **Maps to:** Master Prompt Phase 8, Sections C (Priority 3), F.9, G.
- **Dependencies:** `F04`, `F05`, `F06`, `F08`.
- **Scope:**
  - Automated per-transaction usage & cost persistence in BigQuery (`khaatavoice_audit.transaction_usage_costs`) capturing measured Gemini audio/token usage, Cloud Run/DB infrastructure attribution, and human HITL handling effort.
  - Transparent calculation engine strictly separating `MEASURED` vs. `ESTIMATED` values with `pricing_source` and admin-configurable assumptions (stored in Firestore).
  - Analytics & Unit Economics REST APIs: `GET /api/v1/analytics/overview`, `GET /api/v1/analytics/transactions`, `GET /api/v1/analytics/agent-usage`, `GET /api/v1/analytics/unit-economics`, plus assumption configuration endpoints.

### F11 — Frontend Core Shell, PWA, Auth & Field Representative Interface
- **Maps to:** Master Prompt Phase 4, Sections E.1, E.5, I.1, I.2, I.4, I.5, I.10.
- **Dependencies:** `F02`, `F03`, `F04`.
- **Scope:**
  - React + TypeScript + Vite responsive PWA (`manifest.json`, service worker, active persistence mode & live Odoo ERP badges).
  - Authentication Screen, Field Representative Dashboard, Retailer Management & Lookup Screen (live Odoo ledger & history), and Transaction Review Screen (pre-confirmation edits, post-commit immutability).

### F12 — Voice Assistant Primary UI (Real-Time Audio, Transcript & Barge-In Controls)
- **Maps to:** Master Prompt Phases 4, 5, 6, Sections B.1–B.4, I.3.
- **Dependencies:** `F08`, `F09`, `F11`.
- **Scope:**
  - Browser Web Audio API `AudioWorklet` (16 kHz PCM capture + interruptible playback queue).
  - Primary Voice Assistant Screen with mic control, live listening/playback/noise indicators, explicit visual indicators for all 11 agent states, live transcript, active retailer card, extracted transaction preview, policy status, spoken confirmation tracker, Odoo commit receipt, correction/cancel controls, and optional noisy demo audio streamer.

### F13 — Manager (HITL), Administrator, Audit & Unit Economics Dashboards
- **Maps to:** Master Prompt Phases 4, 7, 8, Sections I.6, I.7, I.8, I.9, I.10.
- **Dependencies:** `F05`, `F06`, `F10`, `F11`.
- **Scope:**
  - **Manager Dashboard:** pending HITL exceptions, policy violations, live Odoo supporting ledger, scoped Approve/Reject actions with mandatory comments.
  - **Administrator Dashboard:** user/role management, policy rule CRUD + Odoo policy visibility, cost-assumption settings, live GCP/Firestore/BigQuery/Odoo/Vertex AI health monitor.
  - **Audit Dashboard:** filterable BigQuery audit log explorer (sessions, tool calls, transactions, approvals, ERP commits, actor IDs, failures).
  - **Unit Economics Dashboard:** persisted BigQuery KPIs, AI/infra/human cost breakdown charts, daily/monthly trends, volume-scaling projections, manual vs. automated savings, and explicit **Measured vs. Estimated** labels.

### F14 — End-to-End Verification, Security Hardening, Traceability & Cloud Run Deployment Packaging
- **Maps to:** Master Prompt Phases 9 & 10, Sections K, L, N, P.
- **Dependencies:** `F01`–`F13`.
- **Scope:**
  - Full automated verification across Unit, Integration, Agent Workflow (12 scenarios), Voice/Noise, Security (8 attack/bypass tests), and End-to-End Acceptance Criteria against live Odoo, Firestore, BigQuery, and Vertex AI.
  - Completed `docs/REQUIREMENT_TRACEABILITY_MATRIX.md` with verified test evidence.
  - Cloud Run deployment packaging (`Dockerfile`s, `khaatavoice-backend` service-account keyless ADC deployment guide, Firestore/BigQuery/Odoo setup guide), final `README.md`, End-to-End Demo Guide, and Known Limitations report.

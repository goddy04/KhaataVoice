# KhaataVoice — Proposed Development Roadmap

This roadmap breaks down the complete **KhaataVoice** specification in [`masterPrompt.md`](../masterPrompt.md) into **14 sequential, independently implementable and testable features**, strictly governed by the incremental approval workflow in [`procedureToFollow.md`](../procedureToFollow.md):

> **Document → Implement → Summarize → Provide Testing Instructions → Wait for Approval → Proceed to Next Feature**

---

## 1. Architectural Overview & System Boundaries

To honor the architecture principles in `masterPrompt.md` (Sections D & E), KhaataVoice enforces strict separation between eight layers:

1. **Client Application (React + TypeScript + Web Audio API PWA)** — Voice-first field UI and role-based enterprise dashboards. Never holds Gemini credentials or directly accesses databases.
2. **Audio / Session Gateway (FastAPI WebSockets)** — Manages 16 kHz PCM audio streaming, barge-in signaling, session lifecycles, and reconnection.
3. **Gemini Conversational Agent (Gemini Live API / Vertex AI)** — Handles real-time Hinglish/Tanglish understanding, spoken responses, context maintenance, structured extraction, and tool invocation requests.
4. **Governance Agent Gateway** — Backend security boundary authenticating every tool call, enforcing RBAC and retailer scoping, verifying confirmation versions, and recording audit trails.
5. **Business Policy Engine** — Authoritative backend rule evaluator for credit limits, return caps, retailer account status, and approval thresholds.
6. **ERP Integration Adapter** — Isolates all financial ledger reads and writes behind a clean contract communicating with the live ERP/Ledger Sandbox.
7. **Persistent Application Database** — Stores workflow state, users, sessions, transaction drafts/versions, confirmations, policies, HITL exceptions, and usage/cost records (Firestore-ready with local persistent mode when GCP is not configured).
8. **Audit & Unit Economics Pipeline** — Tamper-resistant audit logging and measurable per-transaction cost/savings analytics (BigQuery-ready with local persistent analytics store).

### Authoritative Financial Source of Truth
- **ERP / Ledger Sandbox** is the single authoritative financial ledger (retailer balances, credit limits, posted payments, posted returns, and transaction history).
- **Application Database (Firestore / Local Persistent DB)** stores workflow state, sessions, approvals, policies, and ERP transaction references — never acting as a competing financial ledger.

---

## 2. Dependency Graph

```mermaid
flowchart TD
    F01["F01: Foundation & Persistent DB"] --> F02["F02: Auth, RBAC & Security"]
    F02 --> F03["F03: Live ERP/Ledger Sandbox (Priority 1)"]
    F02 --> F04["F04: Transactions, Policy Engine & Confirmation"]
    F03 --> F04
    F04 --> F05["F05: Immutable Audit & Admin APIs"]
    F04 --> F06["F06: HITL Exception & Approval Workflow"]
    F05 --> F06
    F03 --> F07["F07: Governance Agent Gateway & Tool Loop"]
    F04 --> F07
    F05 --> F07
    F06 --> F07
    F07 --> F08["F08: Gemini Live Voice Streaming Agent"]
    F08 --> F09["F09: Noisy Hinglish Barge-In & Eval Harness (Priority 2)"]
    F05 --> F10["F10: Unit Economics & Metering (Priority 3)"]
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
    F09 --> F14["F14: E2E Verification, Hardening & Deployment"]
    F12 --> F14
    F13 --> F14
```

---

## 3. Feature-by-Feature Roadmap & Rationale

### F01 — Project Foundation, Configuration & Persistent Database Layer
- **Maps to:** Master Prompt Phase 1, Sections E, F, L.
- **Dependencies:** None.
- **Scope:**
  - Repository structure (`backend/`, `erp-sandbox/`, `frontend/`, `docs/`).
  - FastAPI application skeleton with configuration management (`pydantic-settings`), `.env.example`, structured logging, health checks, CORS, and OpenAPI docs.
  - Persistent database layer implementing all 9 required entities (`users`, `retailers`, `transactions`, `agent_sessions`, `transaction_confirmations`, `policy_rules`, `hitl_exceptions`, `audit_events`, `transaction_usage_costs`) with constraints, indexes, unique idempotency keys, migrations/init scripts, and repository abstraction supporting both Cloud Firestore (production GCP) and local persistent SQLite/PostgreSQL (for zero-friction local execution).
  - Architecture Decision Records finalized in `docs/ARCHITECTURE_DECISIONS.md`.
- **Why First:** Establishes clean module boundaries, persistent storage, and configuration standards before any domain logic is written.

### F02 — Authentication, RBAC & Security Middleware
- **Maps to:** Master Prompt Phases 1–2, Sections G, H.
- **Dependencies:** `F01`.
- **Scope:**
  - Endpoints: `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`.
  - Secure password hashing (Argon2/bcrypt), short-lived JWT access tokens, token revocation/logout handling.
  - Server-side RBAC for all 5 roles (`FIELD_REPRESENTATIVE`, `DELIVERY_REPRESENTATIVE`, `SALES_MANAGER`, `DISTRIBUTOR_ADMIN`, `AUDITOR`) including distributor & retailer assignment scoping.
  - Rate limiting, strict input validation, and sensitive-data redaction in logs.
- **Why Second:** Every subsequent endpoint, tool call, ERP read, and approval action depends on authenticated actor identity and server-side RBAC.

### F03 — Live ERP / Ledger Sandbox Service & Integration Adapter *(Evaluator Priority 1)*
- **Maps to:** Master Prompt Phase 3, Sections B.5, B.8, C (Priority 1), E.4, G.
- **Dependencies:** `F01`, `F02`.
- **Scope:**
  - Standalone, independently deployable persistent ERP/Ledger Sandbox service (separate FastAPI app + persistent SQLite/PostgreSQL double-entry ledger) OR configured external ERP connector, with integration mode explicitly exposed in API responses and UI (`LIVE_SANDBOX_ERP` / `EXTERNAL_ERP`).
  - Dedicated backend `ERPIntegrationAdapter` supporting: retailer lookup, live ledger retrieval (outstanding balance, credit limit, available credit, recent transactions, account status), payment posting, product/damaged-goods return posting, combined posting, transaction status lookup, idempotent execution, error propagation, and ERP audit reference generation.
  - Backend REST endpoints: `GET /api/v1/retailers`, `GET /api/v1/retailers/{id}`, `GET /api/v1/retailers/{id}/ledger`, `GET /api/v1/retailers/{id}/transactions`.
- **Why Third:** Directly prioritizes Evaluator Feedback #1 early so all downstream transaction, policy, and agent workflows run against a real persistent ledger rather than mocks.

### F04 — Core Transaction Lifecycle, Dynamic Policy Engine & Confirmation Enforcement
- **Maps to:** Master Prompt Phase 2, Sections B.2, B.6, B.7, B.8, G.
- **Dependencies:** `F01`, `F02`, `F03`.
- **Scope:**
  - Strict Pydantic extraction & transaction schemas supporting cash payments, product returns, damaged-goods returns, and combined transactions.
  - Database-driven dynamic Policy Engine (`check_policy`) validating live ERP credit limits, available credit, return caps, permitted transaction types, retailer status, and representative role permissions.
  - Versioned transaction state machine (`transaction_version`) + mandatory backend `TransactionConfirmation` enforcement: every material edit increments the version and invalidates prior confirmations; `commit_txn` blocks unconfirmed or stale-version commits server-side.
  - Idempotent ERP commit execution: revalidates policy, verifies confirmation & permissions, posts via `ERPIntegrationAdapter`, stores `external_erp_transaction_id`, and only reports success after ERP confirmation.
  - REST endpoints: `POST /api/v1/transactions/draft`, `PATCH /api/v1/transactions/{id}`, `POST /api/v1/transactions/{id}/validate`, `POST /api/v1/transactions/{id}/confirm`, `POST /api/v1/transactions/{id}/commit`, `GET /api/v1/transactions`, `GET /api/v1/transactions/{id}`.
- **Why Fourth:** Builds the authoritative financial core that the AI agent must operate through—ensuring business integrity is enforced purely server-side.

### F05 — Immutable Audit Pipeline & Admin Management APIs
- **Maps to:** Master Prompt Phases 2 & 7, Sections F.8, G, H.
- **Dependencies:** `F01`, `F02`, `F04`.
- **Scope:**
  - Append-only, hash-chained Audit Event service capturing every auth event, ledger lookup, policy check, confirmation, ERP commit, admin change, and failure (with sensitive-field scrubbing).
  - Optional BigQuery streaming export adapter alongside local persistent queryable audit store.
  - Audit query API with filters (date range, actor, retailer, transaction, event type) restricted to `AUDITOR` and `DISTRIBUTOR_ADMIN`.
  - Admin REST APIs: `GET/POST/PATCH /api/v1/admin/users`, `GET/POST/PATCH /api/v1/admin/policies`, and system/integration health endpoint.
- **Why Fifth:** Ensures full auditability is wired in before HITL approvals and autonomous agent tool calls are introduced.

### F06 — Human-in-the-Loop (HITL) Exception Routing & Manager Approval Workflow
- **Maps to:** Master Prompt Phase 7, Sections B.9, G, J (Steps 8–9).
- **Dependencies:** `F02`, `F04`, `F05`.
- **Scope:**
  - `escalate_hitl()` service creating exception records linked to violated policy, retailer, representative, and an authorized `SALES_MANAGER`.
  - REST endpoints: `GET /api/v1/approvals`, `GET /api/v1/approvals/{id}`, `POST /api/v1/approvals/{id}/approve`, `POST /api/v1/approvals/{id}/reject`.
  - Strict manager authorization scoping, mandatory approval/rejection comments where configured, and controlled post-approval revalidation + execution workflow.
  - Representative notification mechanism (persisted notification feed + real-time WebSocket event push).
- **Why Sixth:** Completes the full backend governance loop (valid commit path + exception escalation path) prior to wiring the AI agent.

### F07 — Governance Agent Gateway & Stateful Agentic Tool Loop
- **Maps to:** Master Prompt Phase 5, Sections D.3, D.4, D.5, D.6, D.7, G.
- **Dependencies:** `F02`, `F03`, `F04`, `F05`, `F06`.
- **Scope:**
  - Backend-controlled Governance Agent Gateway mediating every tool call from the AI agent.
  - Strict schema-validated tool registry: `get_retailer_ledger()`, `check_policy()`, `commit_txn()`, `escalate_hitl()`, plus governed draft/confirmation state tools.
  - Server-side permission, retailer-scope, confirmation-version, timeout, and duplicate-execution checks on every tool invocation, logged to Audit Events.
  - Persisted Agent Session & 11-state conversational state machine (`IDLE`, `LISTENING`, `PROCESSING`, `RETRIEVING_LEDGER`, `VALIDATING_POLICY`, `AWAITING_CONFIRMATION`, `AWAITING_MANAGER_APPROVAL`, `COMMITTING`, `COMPLETED`, `FAILED`, `NEEDS_CLARIFICATION`).
  - REST endpoints: `POST /api/v1/agent/sessions`, `GET /api/v1/agent/sessions/{id}`, `POST /api/v1/agent/sessions/{id}/events`, `POST /api/v1/agent/sessions/{id}/close`.
- **Why Seventh:** Guarantees the agent loop (`READ → CONFIRM → ACT`) is fully deterministic, auditable, and testable before adding live audio streaming.

### F08 — Gemini Live API Real-Time Voice Streaming & Multilingual Agent
- **Maps to:** Master Prompt Phase 5, Sections B.1, B.2, D.1, D.2, D.7, E.3.
- **Dependencies:** `F07`.
- **Scope:**
  - Verified server-side integration with **Gemini Live API** (`google-genai` SDK / Vertex AI Live API as configured), keeping all provider keys strictly server-side.
  - WebSocket Audio/Session Gateway (`/ws/v1/agent/sessions/{session_id}`) supporting bidirectional 16 kHz PCM audio streaming, real-time transcripts, session state broadcasts, and automatic tool-call roundtrips through the Governance Gateway.
  - Multilingual Hinglish & Tanglish system prompt engineering with strict structured extraction, ambiguity clarification behavior, mandatory spoken read-back, and error/reconnect recovery.
  - Live AI usage metering capture (audio input/output duration, token counts, retries, model identifier).
- **Why Eighth:** Connects real-time Gemini voice AI directly onto the battle-tested Governance Gateway and stateful backend.

### F09 — Noisy Field Audio Resilience, Real-Time Barge-In & Voice Evaluation Harness *(Evaluator Priority 2)*
- **Maps to:** Master Prompt Phase 6, Sections B.3, B.4, C (Priority 2), K.4.
- **Dependencies:** `F08`.
- **Scope:**
  - Full-duplex barge-in protocol: detecting incoming user speech during agent playback, immediately halting agent audio output, capturing correction utterances, incrementing transaction version, invalidating prior confirmation, revalidating policy, and issuing updated spoken read-back.
  - Noise-resilient VAD configuration, silence/interruption recovery, and low-confidence clarification handling.
  - Repeatable Voice Evaluation & Demo Harness covering Scenarios A (traffic/shop noise), B (mid-sentence number correction barge-in), C (mixed Hinglish/Tanglish combined cash + damaged return), and D (ambiguous speech clarification) using reproducible audio test fixtures, reporting measured extraction/correction accuracy and documented limitations.
- **Why Ninth:** Directly addresses Evaluator Feedback #2 with verifiable, repeatable noisy Hinglish barge-in proof.

### F10 — Per-Transaction Unit Economics Engine & Usage Metering *(Evaluator Priority 3)*
- **Maps to:** Master Prompt Phase 8, Sections C (Priority 3), F.9, G.
- **Dependencies:** `F04`, `F05`, `F06`, `F08`.
- **Scope:**
  - Automated per-transaction usage and cost persistence (`transaction_usage_costs`) capturing AI audio/token usage, infrastructure usage, and human HITL handling time.
  - Transparent calculation engine distinguishing `MEASURED` vs. `ESTIMATED` values with documented `pricing_source` and admin-configurable assumptions (manual processing time/cost, fixed monthly overhead, unit rates).
  - Analytics & Unit Economics REST APIs: `GET /api/v1/analytics/overview`, `GET /api/v1/analytics/transactions`, `GET /api/v1/analytics/agent-usage`, `GET /api/v1/analytics/unit-economics`, plus cost-assumption configuration endpoints.
- **Why Tenth:** Directly fulfills Evaluator Feedback #3 using real persisted usage records from live transactions and agent sessions.

### F11 — Frontend Core Shell, PWA, Auth & Field Representative Interface
- **Maps to:** Master Prompt Phase 4, Sections E.1, E.5, I.1, I.2, I.4, I.5, I.10.
- **Dependencies:** `F02`, `F03`, `F04`.
- **Scope:**
  - React + TypeScript + Vite PWA setup (`manifest.json`, service worker, mobile-responsive enterprise design system with loading/empty/error/success states).
  - Authentication Screen (login, session persistence, role-aware navigation).
  - Field Representative Dashboard (profile, assigned retailers, recent transactions, pending approvals, daily summary, quick launch to Voice Assistant).
  - Retailer Management & Lookup Screen (search, details, live ERP sandbox ledger, credit limits, account status, transaction history, visible ERP integration mode badge).
  - Transaction Review Screen (detailed breakdown, live ledger context, policy validation, confirmation status, ERP commit reference, pre-confirmation edits, post-commit immutability).
- **Why Eleventh:** Delivers the complete responsive PWA shell and non-voice field screens connected to real backend and ERP APIs.

### F12 — Voice Assistant Primary UI (Real-Time Audio, Transcript & Barge-In Controls)
- **Maps to:** Master Prompt Phases 4, 5, 6, Sections B.1–B.4, I.3.
- **Dependencies:** `F08`, `F09`, `F11`.
- **Scope:**
  - Browser Web Audio API `AudioWorklet` pipeline (16 kHz PCM mic capture + low-latency playback queue with instant barge-in cancellation).
  - Primary Voice Assistant Screen featuring prominent mic control, live listening/playback/noise indicators, explicit status badges for all 11 agent states, live conversation transcript, active retailer card, extracted transaction preview, policy check banner, spoken confirmation tracker, ERP completion receipt, and correction/cancellation controls.
  - Repeatable Demo Mode helper (optional noisy test-audio streamer alongside live microphone) to facilitate deterministic evaluator demonstrations without faking AI responses.
- **Why Twelfth:** Brings the flagship field-ready voice experience to life on top of verified real-time streaming and barge-in APIs.

### F13 — Manager (HITL), Administrator, Audit & Unit Economics Dashboards
- **Maps to:** Master Prompt Phases 4, 7, 8, Sections I.6, I.7, I.8, I.9, I.10.
- **Dependencies:** `F05`, `F06`, `F10`, `F11`.
- **Scope:**
  - **Manager Dashboard:** pending HITL exceptions, policy violations, supporting live ledger, Approve/Reject actions with mandatory comment validation.
  - **Administrator Dashboard:** user/role management, dynamic policy rule CRUD, cost-assumption settings, live ERP/Gemini/DB integration health monitor.
  - **Audit Dashboard:** filterable timeline of sessions, tool calls, transactions, approvals, ERP results, actor identities, and failures.
  - **Unit Economics Dashboard:** persisted KPIs, AI/infra/human cost breakdown charts, daily/monthly trends, volume-scaling calculator, manual vs. automated savings, and explicit **Measured vs. Estimated** labels.
- **Why Thirteenth:** Completes all 9 required enterprise UI screens with live persisted data.

### F14 — End-to-End Verification, Security Hardening, Traceability & Deployment Packaging
- **Maps to:** Master Prompt Phases 9 & 10, Sections K, L, N, P.
- **Dependencies:** `F01`–`F13`.
- **Scope:**
  - Full test execution & verification across Unit, Integration, Agent Workflow (all 12 scenarios), Voice/Noisy Barge-In, Security (all 8 attack/bypass tests), and End-to-End Acceptance Criteria.
  - Completed `docs/REQUIREMENT_TRACEABILITY_MATRIX.md` with test evidence.
  - Production Cloud Run Dockerfiles & deployment configs (backend, frontend, ERP sandbox), Firestore/BigQuery setup guide.
  - Finalized `README.md`, End-to-End Demonstration Guide, and Known Limitations / Production Dependencies documentation.
- **Why Last:** Ensures every requirement and acceptance criterion is objectively verified and reproducible from a clean environment before declaring completion.

---

## 4. Open Questions Requiring Clarification Before `F01`

Per Section O of `masterPrompt.md`, please confirm the following before we start `F01`:

1. **Gemini API Access Path:** Will you be providing a **Gemini Developer API key** (`GEMINI_API_KEY` via Google AI Studio) or **Google Cloud Vertex AI** credentials (`GOOGLE_CLOUD_PROJECT` + ADC/service account)? *(We can support both via configuration, prioritizing your active path.)*
2. **ERP / Ledger Sandbox:** Do you already have credentials/URL for an external ERP sandbox (e.g., ERPNext, Odoo, Zoho Books), or should we build our **independently deployable persistent ERP/Ledger Sandbox service** (separate FastAPI service + persistent double-entry database on its own port) behind the `ERPIntegrationAdapter`?
3. **Database & Analytics Persistence:** Since `gcloud` and `docker` are not currently installed in this local Windows environment, do you have an active GCP project with Firestore & BigQuery to connect directly, or should we implement a repository layer with **local persistent SQLite** for immediate local development/testing alongside **Cloud Firestore & BigQuery adapters** ready for Cloud Run deployment?
4. **Seed Policy & Cost Defaults:** Should we seed clearly labeled, admin-editable **demo default** policy rules (credit limits, return caps) and manual-processing cost assumptions so the system is immediately runnable and testable?

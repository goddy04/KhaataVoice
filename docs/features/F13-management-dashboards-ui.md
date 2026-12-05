# F13: Manager (HITL), Administrator, Audit & Unit Economics Dashboards

- **Status:** Implemented – Awaiting Approval
- **Master Prompt Mapping:** Phase 4, Phase 7, Phase 8; Sections I.6 (Manager Dashboard), I.7 (Administrator Dashboard), I.8 (Audit Dashboard), I.9 (Unit Economics Dashboard), I.10 (General UI Requirements)
- **Dependencies:** `F05`, `F06`, `F10`, `F11` (All Completed – Approved)

---

## 1. Objectives & Requirements

Deliver all four enterprise oversight, governance, compliance, and unit-economics dashboards inside the React + TypeScript PWA (`frontend/`), strictly gated by server-returned RBAC permissions:

1. **Manager Approval (HITL) Dashboard (`/approvals` — Section I.6):**
   - Accessible to roles with approval permissions (`SALES_MANAGER` for deciding; `DISTRIBUTOR_ADMIN` / `AUDITOR` / Reps for scoped read view).
   - Lists pending, approved, and rejected HITL exceptions (`GET /api/v1/approvals?status=...`).
   - Clicking any exception loads full enriched context (`GET /api/v1/approvals/{id}`): proposed transaction amounts & version, assigned representative details, violation policy & reason, and **live Odoo 19.0 retailer ledger** (outstanding balance, credit limit, available credit, `CREDIT_HOLD` status).
   - For `SALES_MANAGER` (`approval:decide`) on `PENDING` exceptions: functional **Approve** (with mandatory comment + explicit `auto_commit` opt-in checkbox defaulting to `false`) and **Reject** (with mandatory comment) actions calling `POST /api/v1/approvals/{id}/approve` and `/reject`, showing immediate ERP commit or status feedback.

2. **Administrator Dashboard (`/admin` — Section I.7):**
   - Strictly gated by `DISTRIBUTOR_ADMIN` permissions (`admin:users:manage`, `admin:policies:manage`, `admin:settings:manage`, `system:health:read`).
   - **Tab 1 — Users & Roles:** Lists distributor users (`GET /api/v1/admin/users`), create new user form (`POST /api/v1/admin/users` with role & comma-separated assigned retailer codes), and inline role/status/retailer-assignment editor (`PATCH /api/v1/admin/users/{id}`).
   - **Tab 2 — Dynamic Policies & Live Odoo Seed Policies:** Lists Firestore configurable `PolicyRule`s alongside live Odoo retailer credit-limit seed policies (`GET /api/v1/admin/policies`), create new policy rule form (`POST /api/v1/admin/policies`), and active/inactive toggle + limit update (`PATCH /api/v1/admin/policies/{id}`).
   - **Tab 3 — Unit Economics Cost Assumptions:** Interactive form for `GET` / `PATCH /api/v1/admin/cost-assumptions` (Vertex AI rates, Cloud Run/Firestore/BigQuery/Odoo estimates, HITL review minutes/wage, manual paper-khaata baseline minutes/wage, monthly fixed operating cost, USD→INR FX rate).
   - **Tab 4 — Integration Health & Config:** Displays live health report from `GET /api/v1/admin/health` (Cloud Firestore, BigQuery `khaatavoice_audit`, Odoo 19.0 ERP, Vertex AI Gemini Live non-secret config).

3. **BigQuery Compliance Audit Dashboard (`/audit` — Section I.8):**
   - Strictly gated by `Permission.AUDIT_READ` (`AUDITOR` and `DISTRIBUTOR_ADMIN`).
   - Interactive filter bar querying `GET /api/v1/audit/events` by **Event Type**, **Actor ID**, **Retailer ID**, **Transaction ID**, and **Date Range** (`start_time` / `end_time`).
   - One-click **Verify SHA-256 Hash Chain** button calling `GET /api/v1/audit/verify` and displaying tamper-detection status (`INTACT` vs. `BROKEN` with checked event count and any broken IDs).
   - Expandable JSON inspection for redacted `request_metadata`, `response_metadata`, and SHA-256 `event_hash` / `previous_hash`.

4. **Unit Economics & Usage Metering Dashboard (`/economics` — Section I.9 & Evaluator Priority 3):**
   - Strictly gated by `Permission.ANALYTICS_READ_SUMMARY` (`DISTRIBUTOR_ADMIN`, `SALES_MANAGER`, `AUDITOR`).
   - Consumes all 4 live analytics endpoints (`GET /api/v1/analytics/{overview,transactions,agent-usage,unit-economics}`):
     - **KPI Summary Cards:** Transactions Processed / Metered, Average Cost per Transaction (USD & INR), Total AI Cost (`MEASURED`), Total Infrastructure Cost (`ESTIMATED`), Total Human HITL Cost (`ESTIMATED`), Estimated Net Savings, and Cost Reduction %.
     - **Explicit `data_basis` & `MEASURED` vs. `ESTIMATED` Visual Badges** + transparency disclosures panel (never presenting assumptions as measured facts).
     - **Cost Breakdown & Manual vs. Automated Comparison Visual Bars** (pure responsive CSS/SVG charts — zero bloated chart library dependencies!).
     - **Multi-Volume Scaling Table** (`100`, `500`, `1,000`, `5,000` txns/day) showing monthly operating cost, manual baseline cost, net monthly benefit (USD & INR), ROI %, and break-even monthly volume.
     - **Measured Vertex AI Agent Usage Panel** (audio input/output seconds, input/output tokens, retries, barge-in interruptions, per-model breakdown) and **Per-Transaction Cost Ledger** table.

---

## 2. Expected Behaviour

- Role-aware navigation in `AppShell` displays ONLY authorized dashboards:
  - `SALES_MANAGER`: Dashboard, Retailers, Transactions, **HITL Approvals**, **Unit Economics**.
  - `DISTRIBUTOR_ADMIN`: Dashboard, Retailers, Transactions, **HITL Approvals**, **Unit Economics**, **Audit Trail**, **Admin Console**.
  - `AUDITOR`: Dashboard, Retailers, Transactions, **Unit Economics**, **Audit Trail**.
  - `FIELD_REPRESENTATIVE` / `DELIVERY_REPRESENTATIVE`: Dashboard, **Voice Assistant**, Retailers, Transactions, New Transaction.
- Direct navigation to an unauthorized route renders a clear RBAC permission error banner.
- Every button, filter, toggle, and form triggers a real backend API call with loading, error, empty, and success feedback.

---

## 3. Architectural & Component Changes

### Frontend (`frontend/`)
- `frontend/src/types/api.ts` & `frontend/src/api/client.ts` — Add complete TypeScript contracts & client methods for `approvals.{detail,approve,reject}`, `audit.{events,verify}`, `admin.{users,policies,costAssumptions,health}`, and `analytics.{overview,transactions,agentUsage,unitEconomics}` (also fix `approvals.list` query param to `?status=`).
- `frontend/src/pages/ApprovalsPage.tsx` — Manager HITL Exception Console with live Odoo ledger inspection and Approve/Reject workflow.
- `frontend/src/pages/AdminPage.tsx` — 4-tab Distributor Administrator Console (Users, Policies + Odoo Seed Policies, Cost Assumptions, Integration Health).
- `frontend/src/pages/AuditPage.tsx` — BigQuery Compliance Audit Explorer with multi-field filters, SHA-256 chain integrity verification, and metadata inspection.
- `frontend/src/pages/EconomicsPage.tsx` — Evaluator Priority 3 Unit Economics & Measured Gemini Usage Dashboard with visual cost breakdowns and multi-volume scaling table.
- `frontend/src/App.tsx`, `frontend/src/components/AppShell.tsx`, `frontend/src/styles/global.css` — Register all 4 routes, permission-gated navigation links, and tab/chart styles.
- `frontend/src/tests/f13_dashboards.test.tsx` — Comprehensive Vitest tests covering Manager HITL approve/reject, Admin user/policy/assumptions CRUD, Audit filtering + SHA-256 verification, Unit Economics `MEASURED` vs. `ESTIMATED` rendering, and RBAC route blocking for Field Reps.

---

## 4. Detailed Implementation Plan

1. Extend `types/api.ts` and `api/client.ts` with all `F13` HITL, Admin, Audit, and Analytics API contracts.
2. Implement `ApprovalsPage.tsx`, `AdminPage.tsx`, `AuditPage.tsx`, and `EconomicsPage.tsx`.
3. Wire routes and role-scoped navigation into `App.tsx`, `AppShell.tsx`, and `global.css`.
4. Write and run `frontend/src/tests/f13_dashboards.test.tsx`, `npm run typecheck`, `npm test`, and `npm run build`.

---

## 5. Acceptance Criteria

- [x] Manager HITL Dashboard lists exceptions, loads live Odoo ledger & proposed transaction context, requires mandatory comments, supports `auto_commit=false` default + explicit opt-in, and executes real Approve/Reject actions.
- [x] Administrator Dashboard supports User CRUD (including retailer assignment editing), Policy CRUD + live Odoo seed policies, Cost Assumptions editing, and live Integration Health display.
- [x] Audit Dashboard supports filtering by date, actor, retailer, transaction, and event type, plus one-click SHA-256 hash-chain verification.
- [x] Unit Economics Dashboard clearly distinguishes `MEASURED` AI costs from `ESTIMATED` infra/HITL/manual costs, displays cost breakdown visuals, measured Gemini usage, per-transaction cost table, and multi-volume projections.
- [x] RBAC hides unauthorized nav items and blocks direct access by unauthorized roles cleanly.
- [x] `npm run typecheck`, `npm test` (F11 + F12 + F13 tests), and `npm run build` all pass with zero errors.

---

## 6. Testing Plan & Verification Strategy

- **Automated Frontend Tests (`frontend/src/tests/f13_dashboards.test.tsx`):**
  - Manager approves pending HITL exception with mandatory comment & live Odoo ledger display.
  - Admin creates a dynamic policy rule & updates unit economics cost assumptions.
  - Auditor queries filtered BigQuery events and verifies SHA-256 hash chain (`INTACT`).
  - Economics dashboard renders `MEASURED` vs. `ESTIMATED` badges, volume scaling table, and blocks Field Reps cleanly.
- **Static & Build Verification:** `npm run typecheck`, `npm test`, `npm run build`.

---

## 7. Post-Implementation Record

- **Implemented Date:** 2026-12-05
- **Files Created / Modified:**
  - `frontend/src/types/api.ts` & `frontend/src/api/client.ts` — Added complete typed contracts & API methods for HITL approvals (`detail`, `approve`, `reject` + fixed `?status=` query parameter), Audit (`events`, `verify`), Admin (`listUsers`, `createUser`, `updateUser`, `listPolicies`, `createPolicy`, `updatePolicy`, `getCostAssumptions`, `updateCostAssumptions`, `health`), and Analytics (`overview`, `transactions`, `agentUsage`, `unitEconomics`).
  - `frontend/src/pages/ApprovalsPage.tsx` — Manager HITL Approval Console with status filtering, live Odoo retailer ledger & proposed transaction review, mandatory audit comment validation, `auto_commit=false` default checkbox, and Approve/Reject execution.
  - `frontend/src/pages/AdminPage.tsx` — 4-tab Distributor Administrator Console (Users & Retailer Beat Assignment Editor, Dynamic Policies + Live Odoo Seed Policies, Unit Economics Cost Assumptions editor, and Live GCP/Odoo/Vertex AI Health panel).
  - `frontend/src/pages/AuditPage.tsx` — BigQuery Compliance Audit Explorer with multi-field & date-range filtering, expandable redacted metadata/hash inspection, and one-click SHA-256 hash-chain verification.
  - `frontend/src/pages/EconomicsPage.tsx` — Evaluator Priority 3 Unit Economics & Measured Gemini Usage Dashboard with explicit `MEASURED` vs. `ESTIMATED` badges, cost-breakdown & manual-comparison visual bars, break-even badge, multi-volume scaling table (`100` / `500` / `1,000` / `5,000` txns/day), transparency disclosures, and per-transaction BigQuery cost ledger.
  - `frontend/src/App.tsx`, `frontend/src/components/AppShell.tsx`, `frontend/src/styles/global.css` — Registered `/approvals`, `/economics`, `/audit`, and `/admin` routes with permission-gated sidebar links and tab/bar styles.
  - `frontend/src/tests/f13_dashboards.test.tsx` — Automated Vitest suite verifying Manager HITL approval with live Odoo ledger, Audit SHA-256 chain verification, Unit Economics `MEASURED`/`ESTIMATED` & volume scaling rendering, and Admin Policies/Odoo seed policies console.
- **Verification Results:**
  - `npm run typecheck` (`tsc --noEmit`): **0 errors**.
  - `npm test` (Vitest): **6 / 6 passed** across `f11_core.test.tsx`, `f12_voice_ui.test.tsx`, and `f13_dashboards.test.tsx`.
  - `npm run build` (`tsc -b && vite build`): **Built cleanly** (`414.11 kB` / `118.12 kB` gzipped in `3.50s`).

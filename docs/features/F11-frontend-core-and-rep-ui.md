# F11: Frontend Core Shell, PWA, Auth & Field Representative Interface

- **Status:** Completed – Approved
- **Master Prompt Mapping:** Phase 4; Sections I.1 (Authentication Screen), I.2 (Field Representative Dashboard), I.4 (Transaction Review Screen), I.5 (Retailer Management / Lookup), I.10 (General UI Requirements)
- **Dependencies:** `F02`, `F03`, `F04` (All Completed – Approved)

---

## 1. Objectives & Requirements

Build the responsive, installable **React + TypeScript + Vite Progressive Web App (PWA)** foundation (`frontend/`) and deliver the complete core authentication, live Odoo retailer lookup, Field Representative dashboard, and Transaction Review workflows:

1. **Responsive Design System & Installable PWA (`frontend/`):**
   - Clean, high-contrast, field-readable design system (`tokens.css`, `layout.css`, `components.css`) tailored for both mobile field use (Kirana shops, delivery vans) and desktop enterprise workflows.
   - Installable PWA assets (`manifest.webmanifest`, `icon.svg`, and shell-caching `sw.js` that never caches authenticated `/api/*` or `/ws/*` calls).
   - Live top-bar integration badges fetched from `GET /api/v1/system/status` explicitly surfacing **`GCP_LIVE`** (Firestore + BigQuery) vs. `SQLITE_TEST` and **`LIVE_ODOO_ERP`** vs. `UNCONFIGURED`.
   - Live in-app notifications bell popover wired to `GET /api/v1/notifications` and `POST /api/v1/notifications/{id}/read`.

2. **Authentication Screen & Session Management (`/login` — Section I.1):**
   - Email & password login wired to `POST /api/v1/auth/login` with JWT persistence (`sessionStorage` / `localStorage` choice), automatic `/api/v1/auth/me` hydration on reload, loading states, clear inline validation & rate-limit error messages, and clean server-revoked logout (`POST /api/v1/auth/logout`).
   - Protected routes redirecting unauthenticated users to `/login` and displaying explicit access-denied messaging when a role lacks permission.

3. **Field Representative Dashboard (`/dashboard` — Section I.2):**
   - Representative profile banner (name, role, distributor, assigned retailer count).
   - Daily summary KPIs (Today's Cash Collected ₹, Today's Returns ₹, Completed Transactions, Pending HITL Approvals).
   - Assigned Retailers grid backed by live Odoo ERP (`GET /api/v1/retailers`) showing real outstanding balance, credit limit, utilization bar, and `ACTIVE` / `CREDIT_HOLD` badges.
   - Recent Transactions table and Pending Approvals list with direct drill-down into Transaction Review, plus quick action to create a new transaction draft (and direct hook point for the `F12` Voice Assistant).

4. **Retailer Management & Live Ledger Lookup (`/retailers`, `/retailers/:id` — Section I.5):**
   - Live search (`GET /api/v1/retailers?search=...`) and account-status filtering (`ALL`, `ACTIVE`, `CREDIT_HOLD`).
   - Full live Odoo Ledger detail view (`GET /api/v1/retailers/{id}/ledger`) displaying authoritative live `outstanding_balance`, `credit_limit`, `available_credit`, `credit_overage`, credit utilization %, `ODOO_LIVE` seed policy info, and complete Odoo invoice/payment/return history with ERP document numbers.

5. **Transaction Review & Lifecycle Screen (`/transactions`, `/transactions/new`, `/transactions/:id` — Section I.4):**
   - Filterable transaction list (`GET /api/v1/transactions`) with status badges and quick navigation.
   - Create Draft form (`POST /api/v1/transactions/draft`) selecting an assigned live Odoo retailer, cash received, return amount, return type (`none` / `product_return` / `damaged_goods`), and notes.
   - Complete Transaction Review screen (`GET /api/v1/transactions/{id}` + live retailer ledger context):
     - Supports pre-confirmation inline edits (`PATCH /api/v1/transactions/{id}`), clearly surfacing version increments (`v1 → v2`) and invalidated confirmations.
     - Supports live Policy Validation (`POST /validate`), explicit Read-Back Confirmation (`POST /confirm` with `expected_version`), guarded Odoo ERP Commit (`POST /commit`), and HITL Manager Escalation (`POST /api/v1/approvals/escalate`) when `REQUIRES_APPROVAL`.
     - Enforces **post-commit immutability** in the UI: once `COMPLETED`, edit/modify controls are locked and the authoritative Odoo ERP reference ID is displayed.

---

## 2. Expected Behaviour

- Starting the backend (`uvicorn ... --port 8000`) and frontend (`npm run dev` on `http://localhost:5173`) allows logging in with any live Firestore user (`rep.test@khaatavoice.in`, `manager.test@khaatavoice.in`, `admin.test@khaatavoice.in`, `auditor.test@khaatavoice.in`).
- Every retailer balance, credit limit, and invoice/payment history shown in the UI comes live from Odoo 19.0 (`LIVE_ODOO_ERP`) — zero hardcoded demo balances.
- Every button and navigation link performs a real backend-backed action (zero dead buttons).
- TypeScript compilation (`tsc --noEmit`), Vitest component/workflow tests, and Vite production build (`npm run build`) all succeed cleanly.

---

## 3. Architectural & Component Changes

### Frontend (`frontend/`)
- `frontend/package.json`, `vite.config.ts`, `tsconfig.json`, `vitest.config.ts`, `index.html` — React 19 + TypeScript + Vite 6 + React Router 7 + Lucide + Vitest/Testing Library setup with `/api` and `/ws` dev proxy to `http://localhost:8000`.
- `frontend/public/manifest.webmanifest`, `frontend/public/icon.svg`, `frontend/public/sw.js` — Installable PWA configuration.
- `frontend/src/styles/{tokens,global}.css` — Responsive design system tokens, cards, tables, forms, badges, alerts, and mobile drawer/nav styles.
- `frontend/src/types/api.ts` — Strict TypeScript interfaces matching all FastAPI backend response schemas.
- `frontend/src/api/client.ts` — Typed HTTP client with JWT header injection, structured backend error parsing, and typed endpoints (`auth`, `system`, `retailers`, `transactions`, `approvals`, `notifications`).
- `frontend/src/context/AuthContext.tsx` — Authentication provider (`login`, `logout`, token restore via `/api/v1/auth/me`, permission helper `hasPermission`).
- `frontend/src/components/{AppShell,StatusBadge,LoadingState,EmptyState,ErrorBanner}.tsx` — Reusable enterprise UI primitives + role-aware shell with live `GCP_LIVE`/`LIVE_ODOO_ERP` badges and notifications popover.
- `frontend/src/pages/{LoginPage,DashboardPage,RetailersPage,RetailerDetailPage,TransactionsPage,NewTransactionPage,TransactionReviewPage}.tsx` — Complete core screens.
- `frontend/src/tests/f11_core.test.tsx` — Automated Vitest + React Testing Library tests covering Login, Dashboard, Live Retailer Lookup, and Transaction Review (including pre-commit edit invalidation and post-commit immutability lock).

---

## 4. Detailed Implementation Plan

1. Initialize `frontend/` project files (`package.json`, `vite.config.ts`, `tsconfig.json`, `index.html`, PWA manifest/SW/icon) and install npm dependencies.
2. Create design system stylesheets (`tokens.css`, `global.css`), TypeScript API models (`types/api.ts`), typed HTTP client (`api/client.ts`), and `AuthContext`.
3. Build reusable UI primitives (`StatusBadge`, `LoadingState`, `EmptyState`, `ErrorBanner`) and responsive `AppShell` (navigation, live `GCP_LIVE` & `LIVE_ODOO_ERP` badges, notifications popover, logout).
4. Implement all `F11` screens (`LoginPage`, `DashboardPage`, `RetailersPage`, `RetailerDetailPage`, `TransactionsPage`, `NewTransactionPage`, `TransactionReviewPage`) and router (`App.tsx`).
5. Write and execute Vitest + Testing Library unit/UI tests, run `tsc --noEmit` and `npm run build`, and verify backend `pytest` regression suite still passes 52/52.

---

## 5. Acceptance Criteria

- [x] Installable PWA manifest, icon, and service worker configured without caching authenticated API calls.
- [x] Login screen handles authentication, loading state, validation/401/429 errors, session persistence across reloads, and server-side token revocation on logout.
- [x] AppShell displays live `GCP_LIVE`/`SQLITE_TEST` and `LIVE_ODOO_ERP` badges from `/api/v1/system/status` plus live notifications popover.
- [x] Field Rep Dashboard displays rep details, daily KPIs, live Odoo assigned retailers, recent transactions, and pending approvals.
- [x] Retailer Management & Lookup searches and displays live Odoo balances, credit limits, utilization bars, `ACTIVE`/`CREDIT_HOLD` status, and full Odoo transaction history.
- [x] Transaction Review supports creating drafts, pre-confirmation inline edits (showing version bump & invalidated confirmation), live policy validation, explicit confirmation, guarded Odoo commit, HITL escalation, and post-commit immutability locking.
- [x] `tsc --noEmit`, `npm test` (Vitest), `npm run build`, and backend `pytest` (52/52) all pass with zero errors.

---

## 6. Testing Plan & Verification Strategy

- **Automated Frontend Tests (`frontend/src/tests/f11_core.test.tsx`):**
  - Login form validation, backend error rendering, successful sign-in, and protected route redirect.
  - Retailer Lookup live search & credit-hold badge rendering.
  - Transaction Review pre-commit edit workflow, confirmation guard, and post-commit immutability enforcement.
- **Static & Build Verification:**
  - `npx tsc --noEmit`
  - `npm run build`
- **Backend Regression:** `pytest backend\tests -v` (52/52).

---

## 7. Post-Implementation Record

- **Implemented Date:** 2026-12-05
- **Files Created:**
  - `frontend/package.json`, `vite.config.ts`, `vitest.config.ts`, `tsconfig.json`, `index.html`, `src/vite-env.d.ts` — React 19 + TypeScript + Vite 6 + React Router 7 + Lucide + Vitest project configured with `/api`, `/health`, and `/ws` dev proxy to `http://127.0.0.1:8000`.
  - `frontend/public/{manifest.webmanifest,icon.svg,sw.js}` — Installable PWA assets (shell-only cache; `/api/*` and `/ws/*` bypassed).
  - `frontend/src/styles/{tokens,global}.css` — High-contrast field-readable responsive design system.
  - `frontend/src/types/api.ts` & `frontend/src/api/client.ts` — Strict TypeScript API contracts & JWT HTTP client with 401 expiry handling and INR/date formatting helpers.
  - `frontend/src/context/AuthContext.tsx` — JWT auth session lifecycle (`login`, `logout`, `/api/v1/auth/me` reload recovery, permission checks, `/api/v1/system/status` badges).
  - `frontend/src/components/{AppShell,StatusBadge,FeedbackStates}.tsx` — Role-aware responsive shell, live `GCP_LIVE`/`LIVE_ODOO_ERP` badges, live notifications popover, and reusable loading/empty/error/success states.
  - `frontend/src/pages/{LoginPage,DashboardPage,RetailersPage,RetailerDetailPage,TransactionsPage,NewTransactionPage,TransactionReviewPage}.tsx` — Complete core authentication, Field Rep Dashboard, Live Odoo Retailer Lookup/Ledger, and Transaction Review/Commit/HITL Escalation screens.
  - `frontend/src/App.tsx`, `frontend/src/main.tsx`, `frontend/src/tests/{setup.ts,f11_core.test.tsx}`.
- **Verification Results:**
  - `npm run typecheck` (`tsc --noEmit`): **0 errors**.
  - `npm test` (Vitest + React Testing Library): **3 / 3 passed** (login error & live badge dashboard flow, live retailer `CREDIT_HOLD` filtering, pre-commit edit invalidation & post-commit `COMPLETED` immutability lock).
  - `npm run build` (`tsc -b && vite build`): **Built cleanly** (`330.40 kB` / `99.34 kB` gzipped in `3.14s`).
  - Backend regression suite: unchanged (`52/52` passing from `F10`).

---

## 8. Post-Approval Amendment (`07beea2` — UI Pre-Escalation Confirmation Guard)

- **Commit:** `07beea2025840cd7d917bb2d5a726c6507a392e2` (`feat(hitl): require rep confirmation before HITL escalation in UI, API, and voice mode`)
- **Behavior Change:** On the Transaction Review screen, representatives must click **Confirm Version `vN`** before **Escalate for Manager Approval** becomes enabled.
- **Exact File & Contract Changes:**
  - `frontend/src/api/client.ts`: Added optional `confirmation_id?: string` to `api.approvals.escalate(body)`.
  - `frontend/src/pages/TransactionReviewPage.tsx`:
    - Guarded `handleEscalate` to block submission if `!activeConfirmation`, and included `confirmation_id: activeConfirmation.id` in the escalation payload.
    - Disabled the **Escalate for Manager Approval** button when `!activeConfirmation` and displayed a prompt instructing the rep to confirm version `vN` before escalating.
  - `frontend/src/tests/f11_core.test.tsx`: Added Vitest test verifying `Escalate for Manager Approval` is disabled before confirmation, enables after confirming `v1`, and submits `confirmation_id` to `/api/v1/approvals/escalate`.

---

## 9. Post-Approval Amendment — Quick Login Toggle & Role-Grouped User Directory

- **Behavior Change:** On `/login`, a **Quick Login** switch (`role="switch"`, `aria-label="Quick Login"`) defaults to **On** for effortless jury/demo role switching while preserving the standard Argon2id **Work Email & Password** login form when toggled **Off** (or when `JURY_QUICK_LOGIN_ENABLED=false` server-side).
- **Exact File & UI Changes:**
  - `frontend/src/types/api.ts`: Added `QuickLoginUsersResponse`.
  - `frontend/src/api/client.ts`: Added `api.auth.quickLoginUsers()` and `api.auth.quickLogin(userId)`.
  - `frontend/src/context/AuthContext.tsx`: Added `quickLogin(userId)` alongside `login(email, password)`.
  - `frontend/src/pages/LoginPage.tsx`:
    - Added top **Quick Login** toggle (`On` by default; auto-disables to standard mode if `res.enabled === false`).
    - When `Quick Login` is **On**: loads active users from `/api/v1/auth/quick-login-users` and renders clickable user cards grouped under **Field Representatives**, **Managers**, and **Admins** (plus **Delivery Representatives** and **Auditors** when present). Clicking any user signs into that role via JWT and redirects to `/dashboard` (or original protected route).
    - When `Quick Login` is **Off**: renders the standard **Work Email**, **Password**, and **Sign In** form backed by `POST /api/v1/auth/login`.
  - `frontend/src/styles/global.css`: Widened `.login-card` (`max-width: 720px`) and added `.jury-user-grid` / `.jury-user-card` styles.
  - `frontend/src/tests/f11_core.test.tsx`: Updated auth UI test to verify default **Quick Login** role directory, toggling **Off** to validate standard email/password error handling & login, and toggling **On** to click into a user role with live `DB: GCP_LIVE` / `ERP: LIVE_ODOO_ERP` badges.
- **Verification:** `npm --prefix frontend run build` (`tsc -b && vite build`) passed; `npm --prefix frontend test` (**3 test files, 7 tests passed**); `pytest backend/tests -v` (**56 passed**).

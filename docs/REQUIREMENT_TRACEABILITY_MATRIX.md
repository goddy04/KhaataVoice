# KhaataVoice — Requirement Traceability Matrix (RTM)

Required by `masterPrompt.md` Section N.7. Every core requirement, evaluator priority, and non-functional constraint is mapped to its implementing feature, component, automated test, and verification result.

| Req ID | Source Section | Requirement / Evaluator Feedback | Mapped Feature(s) | Implemented Component(s) | Status | Relevant Test(s) | Verification Result |
|---|---|---|---|---|---|---|---|
| `REQ-01` | B.1 | Real-time bidirectional voice interaction (mic capture, streaming, spoken response, transcript, states) | `F08`, `F12` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-02` | B.2 | Code-switched Hinglish/Tanglish speech understanding & schema-validated transaction extraction | `F04`, `F08`, `F09` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-03` | B.3 | Market noise resilience (VAD, streaming state, interruption recovery, ambiguity clarification) | `F09`, `F12` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-04` | B.4, C-P2 | Real-time barge-in & mid-sentence number correction with state update & revalidation *(Evaluator Priority 2)* | `F09`, `F12` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-05` | B.5, C-P1 | `get_retailer_ledger()` retrieving real data from live Odoo ERP *(Evaluator Priority 1)* | `F03`, `F07` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-06` | B.6 | `check_policy()` dynamic backend policy validation (live Odoo credit limits/seed policies + Firestore rules) | `F04`, `F07` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-07` | B.7 | Mandatory spoken read-back & backend version-bound confirmation enforcement (invalidated on edits) | `F04`, `F07`, `F08` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-08` | B.8, C-P1 | `commit_txn()` idempotent live Odoo ERP transaction execution (payment, return, damaged, combined) *(Evaluator Priority 1)* | `F03`, `F04`, `F07` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-09` | B.9 | `escalate_hitl()` exception routing, manager approval/rejection, scope checks & post-approval revalidation | `F06`, `F07`, `F13` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-10` | C-P3 | Per-transaction unit economics in BigQuery (`khaatavoice_audit`) with measured AI/usage + transparent estimates *(Evaluator Priority 3)* | `F10`, `F13` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-11` | D.2, D.3 | `google-genai` Vertex AI Live API integration (keyless ADC) via backend Governance Agent Gateway (no client-side secrets) | `F07`, `F08` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-12` | D.4, D.6, D.7 | Stateful Agentic Loop (`READ → CONFIRM → ACT`), 11 Firestore-persisted session states, and failure recovery | `F07`, `F08`, `F12` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-13` | E, F | Persistent schema for all 9 entities: Cloud Firestore operational DB + BigQuery (`khaatavoice_audit`) + Odoo ERP source-of-truth separation | `F01`, `F03`, `F05` | `backend/app/models/entities.py`, `firestore_repo.py`, `bigquery_repo.py`, `sqlite_repo.py` (`F01` approved; `F03`/`F05` pending) | Completed – Approved (`F01`) | `backend/tests/test_f01_foundation.py`, `backend/scripts/init_db.py` | 14/14 Passed + Live GCP Verified |
| `REQ-14` | G | Documented FastAPI REST + WebSocket APIs (Auth, Retailers, Sessions, Transactions, HITL, Admin, Analytics) | `F02`–`F10` | `backend/app/api/v1/auth.py`, `system.py` (`F02` approved; `F03`–`F10` pending) | Completed – Approved (`F02`) | `backend/tests/test_f02_auth_rbac.py` | 21/21 Passed |
| `REQ-15` | H | Authentication & 5-role server-side RBAC, rate limiting, CORS, secure logging, tool-bypass protection | `F02`, `F07`, `F14` | `backend/app/security/*`, `auth.py`, `logging.py` (`F02` approved; `F07`/`F14` pending) | Completed – Approved (`F02`) | `backend/tests/test_f02_auth_rbac.py` | 21/21 Passed |
| `REQ-16` | I.1–I.5, I.10 | React Web Audio PWA: Login, Rep Dashboard, Voice Assistant, Transaction Review, Retailer Lookup (live Odoo data) | `F11`, `F12` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-17` | I.6–I.10 | Enterprise Dashboards: Manager (HITL), Administrator, BigQuery Audit, and Unit Economics Dashboards | `F13` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-18` | F.8, I.8 | Tamper-resistant Audit Events in BigQuery (`khaatavoice_audit`) logging all sessions, tool calls, commits, approvals, and failures | `F05`, `F13` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-19` | K.1–K.6 | Complete automated test suite (Unit, Integration, Agent Workflow, Voice/Noise, Security, E2E) | `F01`–`F14` | *Pending* | Pending | *Pending* | Not Run |
| `REQ-20` | L, P | Clean-environment runnable packaging, non-secret `.env.example`, README, Cloud Run deployment (`khaatavoice-backend` SA) & demo guide | `F01`, `F14` | `.env.example`, `backend/requirements.txt`, `backend/pyproject.toml`, `backend/scripts/init_db.py` (`F14` pending) | Completed – Approved (`F01`) | `test_env_example_contains_required_non_secret_placeholders` | Passed |

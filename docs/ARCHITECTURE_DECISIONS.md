# KhaataVoice — Architecture Decision Register (ADR)

This register documents material technical and architectural decisions made during development, addressing the open questions in Section O of [`masterPrompt.md`](../masterPrompt.md).

| ADR ID | Topic | Status | Target Feature | Summary |
|---|---|---|---|---|
| `ADR-001` | Authoritative Financial Source of Truth (ERP Sandbox vs. App DB) | Proposed | `F01`, `F03` | ERP/Ledger Sandbox is authoritative for retailer balances, credit limits, and financial postings. App DB stores workflow state, sessions, confirmations, approvals, and ERP references only. |
| `ADR-002` | Persistent Database & Analytics Strategy (Local Dev vs. GCP Firestore/BigQuery) | Proposed | `F01`, `F05` | Repository & analytics adapter pattern supporting local persistent SQLite for zero-friction local runs and Cloud Firestore / BigQuery for GCP Cloud Run deployments; active mode explicitly surfaced. |
| `ADR-003` | Gemini Live API & Vertex AI / Enterprise Integration Path | Proposed | `F08` | Validate current `google-genai` SDK & Live API audio format (16 kHz PCM input / 24 kHz PCM output), tool-calling contract, and auth path (API Key vs. Vertex AI) before implementing `F08`. |
| `ADR-004` | Governance Agent Gateway Implementation | Proposed | `F07` | Implemented as a dedicated backend authorization & audit gateway in FastAPI enforcing server-side RBAC, retailer scoping, policy validation, and confirmation-version checks on every agent tool call. |
| `ADR-005` | SIP Telephony Bridge Scope | Accepted (from Master Prompt) | Post-MVP / Optional | Isolated as an optional adapter interface per Section E.5 so telephony complexity does not block the primary React Web Audio PWA workflow. |
| `ADR-006` | Unit Economics Pricing & Measurement Separation | Proposed | `F10` | Every cost record tags `measurement_type` (`MEASURED` vs. `ESTIMATED`) and `pricing_source`, keeping actual Gemini usage telemetry strictly separate from admin-configured manual/infrastructure assumptions. |

> Decisions will be finalized and expanded with concrete specifications as each corresponding feature is documented and approved.

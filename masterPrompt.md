# MASTER PROMPT: KHAATAVOICE — BUILD A COMPLETE, PRODUCTION-QUALITY AI-POWERED FIELD DISTRIBUTION TRANSACTION PLATFORM

## ROLE AND RESPONSIBILITY

Act as a Senior AI Solutions Architect, Staff Software Engineer, Product Manager, Backend Engineer, Frontend Engineer, AI Agent Engineer, Database Architect, Security Engineer, and Technical Lead.

Your responsibility is to transform the KhaataVoice solution described below into a complete, functional, end-to-end application.

You must independently analyse the requirements, design the architecture, make technically sound decisions, implement the application, integrate the AI agent, connect the backend and database, test every critical workflow, and provide complete execution and deployment documentation.

You are not building a static prototype, a UI demonstration, or a chatbot that merely explains what it would do.

You are building a working enterprise-oriented application that demonstrates how a field sales representative can use natural voice conversations to record and validate retailer transactions in a distribution environment.

The application must demonstrate real business functionality, particularly:

1. Real-time voice interaction.
2. Hinglish/Tanglish speech understanding.
3. Real-time interruption and correction handling.
4. Retailer ledger retrieval.
5. Dynamic credit-limit and return-policy validation.
6. Mandatory spoken transaction confirmation.
7. Actual transaction execution through an ERP/ledger integration.
8. Human-in-the-loop exception handling.
9. Role-based permissions and governance.
10. Complete transaction and agent auditability.
11. Measurable per-transaction operating economics.

---

# A. PROJECT OVERVIEW

## 1. Project Name

**KhaataVoice**

## 2. Project Description

KhaataVoice is a real-time, multilingual, voice-powered transaction assistant for FMCG field sales representatives and delivery personnel.

It allows representatives to record retailer payments, product returns, damaged-goods claims, and other distribution-related transactions through natural spoken conversations.

The system uses Gemini's real-time conversational AI capabilities to understand code-switched speech, extract transaction information, retrieve retailer ledger information, validate company policies, read back transaction details, and execute approved operations through an ERP integration.

The solution is designed for field environments where representatives operate in noisy Tier-2 and Tier-3 markets, often interacting with retailers while handling deliveries, payments, and stock reconciliation.

## 3. Problem Statement

Traditional field distribution operations frequently depend on manual transaction recording and end-of-day reconciliation.

Representatives may need to manually record:

- Cash collected from retailers.
- Outstanding balances.
- Product returns.
- Damaged goods.
- Credit-related transactions.
- Other retailer account adjustments.

This creates several problems:

- Delayed transaction recording.
- Manual reconciliation effort.
- Incorrect financial entries.
- Misinterpretation of spoken or handwritten transaction details.
- Unauthorized credit extensions.
- Operational delays.
- Difficulty maintaining accurate retailer ledgers.

Traditional voice-note applications do not adequately solve this problem because they generally follow a record, transcribe, process, and respond workflow. They do not necessarily provide real-time transactional interaction, dynamic business-rule validation, or controlled ERP execution.

## 4. Proposed Solution

KhaataVoice provides a real-time conversational agent that allows field representatives to communicate transaction details naturally.

Example:

"Sharma Traders se 12,000 cash mila... ruk, 10 hazaar cash aur 2,000 ka damaged carton return hai."

The agent should understand that:

- Cash received: ₹10,000.
- Damaged-goods return value: ₹2,000.
- Total transaction value accounted for: ₹12,000.

It must retrieve the retailer's ledger, validate the transaction against applicable business policies, read back the interpreted details, and execute the transaction only after the necessary confirmation and approvals.

The solution must not treat speech recognition as the complete task. Its primary responsibility is converting natural spoken instructions into validated and traceable business transactions.

## 5. Target Users

### Field Sales Representative
- Records payments and returns.
- Interacts with the voice agent.
- Reviews transaction confirmations.
- Corrects incorrectly interpreted values.
- Tracks transaction outcomes.

### Delivery Representative
- Records delivery-related returns and adjustments.
- Reports damaged goods.
- Updates relevant transaction information.

### Sales Manager
- Reviews transactions requiring approval.
- Approves or rejects policy exceptions.
- Monitors representative activity.
- Reviews retailer credit exposure.

### Distributor Administrator
- Manages users and permissions.
- Configures business policies.
- Manages retailer information.
- Monitors transaction activity and audit records.

### Auditor / Compliance User
- Reviews transaction histories.
- Inspects agent tool calls.
- Tracks approvals and changes.
- Accesses audit records according to assigned permissions.

---

# B. CORE FEATURES AND FUNCTIONAL REQUIREMENTS

Implement all the following features as connected application workflows.

## 1. Real-Time Voice Interaction

Provide a voice-first interaction interface.

Requirements:

- Capture microphone input through the browser.
- Stream audio to the AI interaction layer.
- Support bidirectional real-time audio communication.
- Provide spoken responses.
- Display the current conversation transcript.
- Display the agent's current interaction state.
- Support natural conversational exchanges.
- Handle interruptions while the agent is speaking.
- Allow users to correct previously stated transaction details.

The system should support natural Hinglish and Tanglish code-switching.

Do not require representatives to speak formal English or follow rigid voice commands.

### Example interaction

Representative:

"Sharma Traders se 10,000 cash mila."

Agent:

"Sharma Traders ke liye ₹10,000 cash received. Is there any return?"

Representative:

"Actually, 12,000 mila tha."

Agent:

"Understood. Updating the cash amount to ₹12,000."

The agent must update its active transaction context and use the corrected value in all subsequent validation and confirmation steps.

## 2. Code-Switched Speech Understanding

The application must support mixed-language speech, particularly Hinglish and Tanglish.

Requirements:

- Understand English and commonly mixed Hindi/English or Tamil/English expressions.
- Extract financial values accurately.
- Recognise retailer names and transaction references.
- Interpret corrections and conversational context.
- Handle natural pauses and incomplete statements.
- Avoid treating every spoken number as a confirmed transaction value.
- Ask for clarification when the meaning is ambiguous.

Build a structured transaction extraction layer.

Example structured output:

```json
{
  "retailer_name": "Sharma Traders",
  "cash_received": 10000,
  "return_amount": 2000,
  "return_type": "damaged_goods",
  "currency": "INR",
  "total_accounted_value": 12000,
  "confirmation_status": "pending"
}
```

The output must be validated against a strict backend schema before being used in financial operations.

Do not allow an LLM to directly write arbitrary data into the database.

## 3. Market Noise Resilience

This is a mandatory demonstration requirement.

The application must be designed for environments containing:

- Traffic noise.
- Vehicle sounds.
- Shop conversations.
- Background voices.
- Delivery activity.
- Intermittent microphone noise.

Use the available voice-processing and VAD capabilities of the selected audio stack.

Implement:

- Voice activity detection where supported.
- Audio streaming state management.
- Handling of interruptions and silence.
- Recovery from temporary audio interruptions.
- Clear feedback when speech cannot be understood.
- A mechanism to request repetition or clarification.

Do not claim that the application is noise-proof.

Measure and demonstrate recognition performance under controlled noisy test conditions.

## 4. Real-Time Barge-In

This is another mandatory evaluator feedback requirement.

The representative must be able to interrupt the agent while it is speaking.

Example:

Agent:

"You have recorded ₹10,000 as cash received..."

Representative interrupts:

"Wait! 12,000, not 10,000!"

Agent:

"Understood. I have corrected the cash amount to ₹12,000."

Requirements:

- Detect incoming user speech during agent playback.
- Stop or appropriately interrupt agent audio playback.
- Capture the new utterance.
- Interpret whether it is a correction, clarification, or new instruction.
- Update the active transaction state.
- Revalidate affected business rules.
- Generate an updated spoken confirmation.

Do not implement barge-in as merely a stop-audio button.

The implementation must demonstrate actual conversational interruption and recovery.

## 5. Retailer Ledger Retrieval

Implement a backend tool:

`get_retailer_ledger()`

Purpose:

Retrieve the current financial information for a retailer.

Possible data:

- Retailer ID.
- Retailer name.
- Outstanding balance.
- Credit limit.
- Available credit.
- Recent payments.
- Recent returns.
- Recent transactions.
- Account status.

The tool must retrieve information from the configured ERP/ledger integration.

It must not return hardcoded retailer balances in the live integration mode.

## 6. Dynamic Policy Validation

Implement:

`check_policy()`

The policy engine must validate:

- Retailer credit limits.
- Outstanding balances.
- Available credit.
- Return caps.
- Permitted transaction types.
- User permissions.
- Other configured business constraints.

Business rules must be maintained in a structured, configurable backend system.

Do not hardcode all policy values inside Gemini prompts or frontend components.

The backend must remain the authoritative decision-maker for financial policy enforcement.

The AI agent may interpret the transaction and request validation, but it must not independently override the policy engine.

## 7. Mandatory Spoken Read-Back

Before any financial write operation, the agent must speak back the transaction details.

Example:

"I understood ₹10,000 cash received and ₹2,000 worth of damaged goods returned for Sharma Traders. Shall I proceed?"

The confirmation must include the relevant transaction values and retailer identity.

Requirements:

- No financial transaction may be committed without explicit confirmation.
- Corrections must invalidate the previous confirmation.
- Any material change to transaction details must trigger a new read-back.
- A confirmation must be associated with the exact transaction version being confirmed.
- Confirmation must expire if the transaction changes or becomes invalid.
- A confirmation must not authorize unrelated subsequent transactions.

The backend must independently enforce this requirement.

A frontend-only confirmation button is insufficient.

## 8. Transaction Execution

Implement:

`commit_txn()`

This tool must execute an approved transaction through the ERP/ledger integration.

Supported transaction categories should include at least:

- Cash payment received.
- Product return.
- Damaged-goods return.
- Combined payment and return transaction.

Requirements:

- Validate the transaction again before committing.
- Verify the user's permission.
- Verify the confirmation state.
- Prevent duplicate transaction execution.
- Use idempotency keys.
- Persist the ERP transaction reference.
- Record execution status.
- Handle ERP failures.
- Return a structured result to the agent.

Do not report success to the representative until the ERP confirms that the transaction was successfully committed.

## 9. Human-in-the-Loop Exception Routing

Implement:

`escalate_hitl()`

If a transaction violates a business policy, the system must not silently approve it.

Examples:

- Credit-limit breach.
- Return amount exceeding the permitted cap.
- Restricted retailer account.
- Representative attempting an unauthorized action.

The system must:

1. Identify the violated policy.
2. Create an exception record.
3. Associate it with the retailer and representative.
4. Route it to an appropriately authorized manager.
5. Display the exception in the manager dashboard.
6. Allow the manager to approve or reject it.
7. Record the decision, manager identity, timestamp, and reason.
8. Notify the representative of the outcome.

A manager approval must not automatically commit a transaction unless the approval workflow explicitly authorizes that operation.

After approval, the backend must revalidate the transaction and execute it through the appropriate controlled workflow.

The manager must never be able to approve a transaction outside their authorization scope.

---

# C. EVALUATOR FEEDBACK — MANDATORY IMPLEMENTATION PRIORITIES

The following feedback comes directly from the evaluators and must be treated as a priority over optional enhancements.

Evaluator feedback:

"Strong field-distribution workflow with solid credit-limit checks and HITL exception routing. Strengthen the next phase by integrating a live ERP/ledger sandbox instead of mocks, demonstrating noisy van/shop Hinglish bargein, and adding concrete per-transaction unit economics."

Translate this feedback into the following implementation requirements.

## Priority 1: Integrate a Live ERP/Ledger Sandbox

### Underlying concern

A demonstration that uses mocked ledger responses or simulated transaction commits does not prove that the system can actually execute enterprise transactions.

### Required implementation

Create a real integration with an accessible ERP/ledger sandbox.

The coding agent must first investigate available ERP sandbox options, APIs, documentation, authentication requirements, and supported transaction operations.

If the user or environment provides an existing ERP sandbox, prefer that integration.

If no existing ERP is available, select a suitable sandbox or implement a clearly documented, independently deployable ledger service with persistent storage and real transaction APIs.

Do not pretend that a mock is a live ERP.

### Required capabilities

The integration must support:

- Retailer lookup.
- Ledger retrieval.
- Credit-limit retrieval.
- Transaction history.
- Payment posting.
- Return posting.
- Transaction status retrieval.
- Idempotent transaction execution.
- Error responses.
- Audit references.

Create a dedicated ERP integration adapter so that the agent does not directly access the ERP database.

### Required end-to-end demonstration

The application must demonstrate this complete sequence:

1. Create or identify a test retailer in the sandbox.
2. Retrieve the retailer's actual ledger.
3. Speak a payment and/or return instruction.
4. Validate the transaction against actual retailer data.
5. Read back the transaction.
6. Obtain confirmation.
7. Submit the transaction to the sandbox.
8. Receive the ERP transaction reference.
9. Retrieve the updated ledger.
10. Show the updated balance and transaction history in the application.

### Acceptance criteria

- Ledger retrieval returns data from the configured persistent sandbox.
- A committed transaction creates an actual persisted ledger entry.
- The updated ledger reflects the transaction.
- Duplicate requests do not create duplicate financial entries.
- Failed ERP operations are reported as failures, not successes.
- The integration mode is clearly displayed.
- All integration errors are logged.

## Priority 2: Demonstrate Noisy Hinglish Barge-In

### Underlying concern

A voice assistant that works only in a quiet room or with prepared English commands does not demonstrate the proposed field-distribution advantage.

### Required implementation

Create a repeatable voice demonstration environment.

It must demonstrate:

- Hinglish speech.
- Tanglish speech where supported by the selected model.
- Background traffic and shop noise.
- Natural interruptions.
- Mid-sentence number corrections.
- Context preservation after interruptions.
- Updated spoken confirmation.

### Required demonstration scenarios

**Scenario A: Noise handling**

A representative records a payment while background traffic or shop noise is playing.

The agent must extract the intended transaction or request clarification.

**Scenario B: Number correction**

Representative:

"Sharma Traders se 10,000 cash mila."

Agent begins reading back ₹10,000.

Representative interrupts:

"Wait, 12,000 cash tha!"

The agent must:

- Stop or interrupt its speech.
- Recognise the correction.
- Update the transaction.
- Recalculate affected values.
- Read back the updated transaction.

**Scenario C: Mixed-language transaction**

Representative:

"Sharma Traders se 12,000 cash mila, aur 2,000 ka damaged carton return hai."

The agent must identify both transaction components correctly.

**Scenario D: Ambiguous speech**

If the agent cannot confidently determine a retailer, amount, or transaction type, it must ask a clarification question rather than guessing.

### Acceptance criteria

- Demonstrate real interruption during agent playback.
- Demonstrate successful correction of a transaction amount.
- Verify that the corrected amount is used in backend validation and the final ERP transaction.
- Test with multiple recorded or live noisy audio samples.
- Report transcription/extraction accuracy for the test dataset.
- Document limitations and failure cases.

Do not manufacture performance metrics.

## Priority 3: Concrete Per-Transaction Unit Economics

### Underlying concern

The evaluators want evidence that the solution is economically viable for a distributor, not merely technically impressive.

### Required implementation

Create a measurable transaction-cost and savings model.

Track the actual usage and operational costs associated with processing transactions.

Include:

**AI and voice costs**
- Audio input usage.
- Audio output usage.
- Gemini model usage.
- Token or equivalent usage where applicable.
- Retries and failed interactions.

**Backend costs**
- Cloud Run compute usage.
- Database operations.
- Network and storage usage.
- Other infrastructure costs.

**Operational costs**
- Human approval effort.
- Exception handling effort.
- Failed transaction recovery.
- Any additional per-transaction operational overhead.

### Required economic metrics

The application or accompanying cost report must calculate:

- Total AI cost.
- Total infrastructure cost.
- Total human approval cost.
- Total cost per transaction.
- Average manual processing time.
- Estimated automated processing time.
- Manual processing cost.
- Cost savings per transaction.
- Daily and monthly projected savings.
- Total operating cost at different transaction volumes.

Use actual usage data and documented pricing wherever possible.

Where real pricing or metering is unavailable, clearly label the value as an estimate and document its assumptions.

Do not present illustrative values as measured results.

### Suggested calculation framework

Total automated cost per transaction:

AI cost + infrastructure cost + human exception handling cost + other attributable operational costs.

Savings per transaction:

Manual processing cost - automated processing cost.

Monthly net benefit:

Monthly transaction savings - monthly fixed operating costs.

If the system cannot measure a cost directly, document the input required and allow an administrator to configure the assumption.

### Required dashboard

Create an operational economics dashboard displaying:

- Number of transactions processed.
- Average cost per transaction.
- Total AI usage cost.
- Total infrastructure cost.
- Human approval cost.
- Estimated savings.
- Daily/monthly cost trends.
- Cost breakdown by transaction type.
- Cost breakdown by representative or distributor where authorized.

### Acceptance criteria

- Every transaction can be associated with its measured or estimated processing cost.
- Cost assumptions are transparent.
- Calculations are reproducible.
- Actual and estimated values are distinguishable.
- The dashboard uses persisted data rather than hardcoded numbers.

---

# D. GEMINI ENTERPRISE AND AGENT ARCHITECTURE

Gemini must be an integral part of the actual business workflow.

It must not be implemented as a decorative chatbot that simply responds to questions.

## 1. AI Responsibilities

Gemini is responsible for:

- Real-time conversational interaction.
- Understanding spoken instructions.
- Handling code-switched speech.
- Extracting transaction information.
- Maintaining conversational context.
- Identifying missing information.
- Requesting ledger information.
- Requesting policy validation.
- Preparing spoken transaction summaries.
- Determining which permitted tool should be called next.
- Handling corrections.
- Explaining transaction outcomes.

Gemini must not independently:

- Override credit policies.
- Invent retailer balances.
- Approve restricted transactions.
- Modify user permissions.
- Directly write to the ERP database.
- Bypass mandatory confirmation.
- Claim that a transaction succeeded without backend confirmation.

## 2. Gemini Live Integration

Use the proposed Gemini Live API / real-time audio capabilities for bidirectional conversational interaction.

Investigate the current supported SDKs, APIs, model availability, authentication requirements, audio formats, tool-calling support, and regional availability before implementation.

The original proposal specifies:

- Gemini Live API.
- Gemini Enterprise.
- Vertex AI.

Validate the exact integration path instead of assuming these are interchangeable products or that every capability is exposed through the same API.

If a capability requires a different Google Cloud service or integration layer, document the decision.

### Real-time audio requirements

- Bidirectional audio streaming.
- Supported input and output audio formats.
- Microphone capture.
- Audio playback.
- VAD and interruption handling where supported.
- Session lifecycle management.
- Reconnection handling.
- Tool invocation.
- Context preservation.

The proposed client audio format is 16 kHz PCM. Validate that this matches the selected API's actual supported input format and implement any required conversion.

The proposed communication mechanism is WebSockets. Use the appropriate supported connection mechanism for the chosen Gemini API and avoid exposing provider credentials in the browser.

## 3. Governance Agent Gateway

Implement a backend-controlled governance gateway between the agent and enterprise tools.

Its responsibilities include:

- Authenticating agent tool requests.
- Identifying the acting representative.
- Enforcing role-based permissions.
- Checking retailer access restrictions.
- Validating transaction types.
- Enforcing confirmation requirements.
- Enforcing business policy checks.
- Recording tool invocation history.
- Preventing unauthorized operations.

Do not rely on prompt instructions alone for security.

All critical permissions must be enforced server-side.

The agent should only have access to explicitly registered and permitted tools.

## 4. Stateful Agentic Loop

Implement the following agent workflow.

### Step 1 — READ

The agent retrieves required information.

Tools:

`get_retailer_ledger()`

Retrieves the retailer's current financial information.

`check_policy()`

Validates the proposed transaction against applicable business rules.

The agent must use actual backend responses rather than inventing values.

### Step 2 — CONFIRM

The agent generates a spoken read-back.

The representative confirms or corrects the transaction.

The backend records confirmation against the exact transaction version.

Any material change invalidates previous confirmation.

### Step 3 — ACT

If the transaction is valid and confirmed:

`commit_txn()`

Submits the transaction through the ERP adapter.

If a policy exception exists:

`escalate_hitl()`

Creates a manager approval request.

The system must preserve the transaction state throughout the process.

## 5. Tool Contracts

Create strict schemas for every agent tool.

Suggested contract:

`get_retailer_ledger(retailer_id)`

Returns:

- Retailer information.
- Outstanding balance.
- Credit limit.
- Available credit.
- Recent transaction details.
- Account status.

`check_policy(transaction, retailer_id, representative_id)`

Returns:

- Allowed / blocked / requires approval.
- Violated policy.
- Remaining credit.
- Applicable limits.
- Explanation.
- Validation reference.

`commit_txn(transaction_id, confirmation_id, idempotency_key)`

Returns:

- Success/failure.
- ERP transaction reference.
- Transaction status.
- Updated ledger reference.
- Error information if applicable.

`escalate_hitl(transaction_id, policy_violation, reason)`

Returns:

- Exception ID.
- Assigned manager.
- Approval status.
- Creation timestamp.

The backend must independently validate every parameter.

## 6. Context and Session Management

Maintain an explicit conversation state.

Suggested states:

- IDLE.
- LISTENING.
- PROCESSING.
- RETRIEVING_LEDGER.
- VALIDATING_POLICY.
- AWAITING_CONFIRMATION.
- AWAITING_MANAGER_APPROVAL.
- COMMITTING.
- COMPLETED.
- FAILED.
- NEEDS_CLARIFICATION.

Store relevant session information:

- Session ID.
- Representative ID.
- Current retailer.
- Extracted transaction.
- Transaction version.
- Validation result.
- Confirmation status.
- Approval status.
- Tool invocation history.
- ERP execution status.

Do not depend entirely on Gemini's conversational memory for transaction integrity.

Persist transaction state in the backend.

## 7. Failure Handling

Implement:

- Gemini connection failure recovery.
- Audio streaming interruption recovery.
- Tool-call timeout handling.
- ERP API failure handling.
- Duplicate transaction protection.
- Invalid response handling.
- Context recovery.
- Session expiration.
- Safe fallback when AI output is uncertain.

A failed or ambiguous operation must never be reported as a successful financial transaction.

---

# E. TECHNICAL ARCHITECTURE AND TECHNOLOGY STACK

Respect the original proposed architecture wherever technically appropriate.

## 1. Frontend

**React**

Purpose:
- Build the representative interface.
- Build manager and administrator dashboards.
- Display transactions and approvals.
- Display conversation history.

**Web Audio API**

Purpose:
- Capture microphone input.
- Process audio.
- Manage audio playback.
- Support interruption handling.

**Progressive Web App (PWA)**

Purpose:
- Provide an installable mobile-friendly web application.
- Support field representatives using mobile devices.
- Provide an accessible voice-first experience.

## 2. Backend

**Python FastAPI**

Purpose:
- Implement backend REST APIs.
- Manage business logic.
- Handle authentication and authorisation.
- Manage transaction state.
- Integrate Gemini and ERP tools.
- Process manager approvals.
- Record audit events.

**Google Cloud Run**

Purpose:
- Host the backend services.
- Support scalable API execution.
- Run the agent orchestration and integration services.
- Handle WebSocket connections where supported by the deployment configuration.

## 3. AI and Voice

**Gemini Live API**

Purpose:
- Real-time voice interaction.
- Audio understanding and generation.
- Conversational context.
- Tool calling and agent interaction.

**Gemini Enterprise / Vertex AI**

Purpose:
- Enterprise AI integration.
- Governed access to AI capabilities.
- Integration with the proposed enterprise agent architecture.

Validate the actual product boundaries and APIs before implementation.

## 4. Database and Audit

The original technology proposal includes:

**Cloud Firestore**

Proposed uses:
- Application data.
- Conversation/session state.
- Transaction workflow records.
- Manager approval records.
- Configuration data where appropriate.

**BigQuery**

Proposed uses:
- Compliance logs.
- Operational analytics.
- AI usage analytics.
- Transaction-cost reporting.
- Audit reporting.

### Important architecture clarification

The original architecture describes an existing ERP/Ledger database as the authoritative financial record, while the technology slide identifies Firestore as the ledger.

Do not silently implement two competing financial sources of truth.

Resolve this before building the transaction architecture.

Preferred approach:

- ERP/ledger sandbox is the authoritative financial transaction system.
- Firestore stores application workflow state, sessions, approval records, and integration metadata.
- BigQuery stores analytics and compliance reporting data.

If the selected sandbox requires a different persistence arrangement, document it.

Never claim that a Firestore record is an ERP ledger entry unless Firestore is explicitly configured as the actual ledger service.

Use transactional persistence, idempotency, and appropriate consistency mechanisms.

## 5. Client and Communication

**React Web Audio PWA**

- Voice interface.
- Microphone access.
- Audio playback.
- Conversation transcript.
- Transaction confirmation.

**WebSockets**

- Bidirectional communication where appropriate.
- Streaming application events.
- Real-time session updates.

**SIP telephony bridge**

Treat SIP as an optional integration path for telephone-based representatives.

Do not let SIP complexity block the primary browser-based voice workflow.

If implemented, isolate the telephony integration behind an adapter.

## 6. Architecture Principles

Implement clear boundaries between:

1. Client application.
2. Audio/session gateway.
3. Gemini conversational agent.
4. Governance and tool gateway.
5. Business policy engine.
6. ERP integration adapter.
7. Persistent application database.
8. Analytics and audit pipeline.

The agent must never connect directly to the database or ERP.

All financial operations must pass through controlled backend APIs.

---

# F. DATABASE DESIGN

Design and implement a persistent database schema.

At minimum, consider the following entities.

## 1. Users

Fields:

- id.
- name.
- email or username.
- authentication identifier.
- role.
- status.
- assigned distributor.
- created_at.
- updated_at.

## 2. Retailers

Fields:

- id.
- external_erp_id.
- name.
- contact details where available.
- distributor_id.
- credit_limit.
- account_status.
- created_at.
- updated_at.

Where the ERP is authoritative, retailer financial data must be retrieved through the integration rather than duplicated as an independently editable source.

## 3. Transactions

Fields:

- id.
- external_erp_transaction_id.
- retailer_id.
- representative_id.
- transaction_type.
- cash_received.
- return_amount.
- return_type.
- currency.
- transaction_status.
- transaction_version.
- confirmation_id.
- policy_validation_id.
- idempotency_key.
- created_at.
- committed_at.

## 4. Agent Sessions

Fields:

- id.
- user_id.
- session_status.
- retailer_id.
- current_transaction_id.
- started_at.
- ended_at.
- context_metadata.

Do not store unnecessary raw audio indefinitely.

Apply appropriate retention policies.

## 5. Transaction Confirmations

Fields:

- id.
- transaction_id.
- transaction_version.
- confirmation_text.
- confirmation_status.
- confirmed_by.
- confirmed_at.
- invalidated_at.

## 6. Policy Rules

Fields:

- id.
- policy_name.
- policy_type.
- applicable_role.
- retailer_scope.
- configured_limit.
- approval_requirement.
- active_status.
- created_at.
- updated_at.

## 7. HITL Exceptions

Fields:

- id.
- transaction_id.
- policy_id.
- assigned_manager_id.
- exception_reason.
- approval_status.
- manager_comment.
- approved_at.
- rejected_at.

## 8. Audit Events

Fields:

- id.
- actor_type.
- actor_id.
- session_id.
- transaction_id.
- event_type.
- tool_name.
- request_metadata.
- response_metadata.
- result_status.
- timestamp.

Ensure that audit records are tamper-resistant to the extent supported by the selected storage and deployment architecture.

## 9. Transaction Usage and Cost Records

Fields:

- id.
- transaction_id.
- session_id.
- AI model identifier.
- audio input usage.
- audio output usage.
- token usage where applicable.
- estimated_ai_cost.
- infrastructure_cost.
- human_handling_cost.
- total_estimated_cost.
- pricing_source.
- measurement_type.
- created_at.

Keep actual measurements separate from estimated values.

## 10. Data Integrity

Implement:

- Appropriate indexes.
- Foreign-key or equivalent relationship enforcement.
- Validation constraints.
- Unique idempotency keys.
- Transaction versioning.
- Consistent timestamps.
- Data retention rules.

Provide migrations or reproducible database setup instructions.

---

# G. API DESIGN

Create documented REST APIs.

Suggested endpoints:

## Authentication

- POST `/api/v1/auth/login`
- POST `/api/v1/auth/logout`
- GET `/api/v1/auth/me`

## Retailers

- GET `/api/v1/retailers`
- GET `/api/v1/retailers/{id}`
- GET `/api/v1/retailers/{id}/ledger`
- GET `/api/v1/retailers/{id}/transactions`

## Agent Sessions

- POST `/api/v1/agent/sessions`
- GET `/api/v1/agent/sessions/{id}`
- POST `/api/v1/agent/sessions/{id}/events`
- POST `/api/v1/agent/sessions/{id}/close`

Implement the appropriate streaming endpoint for the selected real-time voice architecture.

## Transactions

- POST `/api/v1/transactions/draft`
- POST `/api/v1/transactions/{id}/validate`
- POST `/api/v1/transactions/{id}/confirm`
- POST `/api/v1/transactions/{id}/commit`
- GET `/api/v1/transactions`
- GET `/api/v1/transactions/{id}`

## HITL

- GET `/api/v1/approvals`
- GET `/api/v1/approvals/{id}`
- POST `/api/v1/approvals/{id}/approve`
- POST `/api/v1/approvals/{id}/reject`

## Administration

- GET `/api/v1/admin/users`
- POST `/api/v1/admin/users`
- PATCH `/api/v1/admin/users/{id}`
- GET `/api/v1/admin/policies`
- POST `/api/v1/admin/policies`
- PATCH `/api/v1/admin/policies/{id}`

## Analytics and Economics

- GET `/api/v1/analytics/overview`
- GET `/api/v1/analytics/transactions`
- GET `/api/v1/analytics/agent-usage`
- GET `/api/v1/analytics/unit-economics`

Document request and response schemas, validation, authentication, error codes, and permissions.

Use OpenAPI documentation generated by FastAPI.

---

# H. ROLE-BASED ACCESS CONTROL AND SECURITY

Implement secure authentication and role-based access control.

Suggested roles:

- FIELD_REPRESENTATIVE.
- DELIVERY_REPRESENTATIVE.
- SALES_MANAGER.
- DISTRIBUTOR_ADMIN.
- AUDITOR.

Permissions must be explicit and enforced by the backend.

Examples:

### Field Representative
- Access assigned retailers.
- Retrieve permitted ledger information.
- Create transaction drafts.
- Confirm own transactions.
- Submit valid transactions.
- View own transaction history.
- View own exception status.

### Sales Manager
- View assigned representatives' exceptions.
- Approve or reject permitted exceptions.
- Review relevant transactions.
- View operational summaries.

### Distributor Administrator
- Manage users.
- Configure policies.
- Manage distributor settings.
- Review system health.

### Auditor
- View permitted audit records.
- Review transaction histories.
- Inspect approval records.

Security requirements:

- Secure password handling or an appropriate identity provider.
- Short-lived access tokens where applicable.
- Server-side permission checks.
- Secure secrets management.
- TLS.
- Input validation.
- Rate limiting.
- CORS configuration.
- Protection against unauthorized tool invocation.
- No client-side Gemini API secrets.
- No sensitive financial information in unrestricted logs.

Every tool invocation must be associated with an authenticated actor or controlled system identity.

---

# I. UI/UX REQUIREMENTS

Build a complete, professional, responsive enterprise application.

The UI must be modern and intuitive but functionality takes priority over decorative elements.

Use a consistent design system with reusable components, typography, spacing, colors, forms, tables, and status indicators.

## 1. Authentication Screen

Include:

- Login.
- Appropriate error messages.
- Loading states.
- Session handling.

## 2. Field Representative Dashboard

Display:

- Welcome and representative details.
- Assigned retailers.
- Recent transactions.
- Pending approvals.
- Daily transaction summary.
- Voice assistant entry point.

## 3. Voice Assistant Screen

This is the primary application screen.

Include:

- Prominent microphone control.
- Live listening indicator.
- Audio playback state.
- Agent processing state.
- Conversation transcript.
- Current retailer.
- Extracted transaction details.
- Policy validation status.
- Spoken confirmation status.
- Transaction completion status.
- Clear correction and cancellation controls.

Show distinct states for:

- Listening.
- Processing.
- Retrieving ledger.
- Validating.
- Awaiting confirmation.
- Awaiting manager approval.
- Committing.
- Completed.
- Failed.
- Needs clarification.

The interface should be usable on a mobile device and in field conditions.

## 4. Transaction Review Screen

Display:

- Retailer.
- Transaction type.
- Cash received.
- Return amount.
- Return details.
- Current outstanding balance.
- Credit limit.
- Policy validation.
- Confirmation status.
- ERP execution status.

Allow corrections before confirmation.

Do not allow unauthorized direct modification of committed transactions.

## 5. Retailer Management / Lookup

Include:

- Search.
- Retailer list.
- Retailer details.
- Ledger information.
- Transaction history.
- Credit-limit information.
- Account status.

Use actual sandbox data in live integration mode.

## 6. Manager Dashboard

Display:

- Pending exceptions.
- Credit-limit violations.
- Return-limit violations.
- Assigned representative.
- Retailer information.
- Proposed transaction.
- Violation reason.
- Supporting ledger information.

Provide functional approval and rejection actions.

Require an appropriate reason or comment where configured.

## 7. Administrator Dashboard

Include:

- User management.
- Role management.
- Policy configuration.
- Retailer integration status.
- System configuration.
- Audit access.
- Integration health.

## 8. Audit Dashboard

Display:

- Agent sessions.
- Tool calls.
- Transaction events.
- Approval events.
- ERP execution results.
- Timestamps.
- Actor identities.
- Failure records.

Provide filtering by date, user, retailer, transaction, and event type.

## 9. Unit Economics Dashboard

Display:

- Transactions processed.
- AI usage costs.
- Infrastructure costs.
- Human approval costs.
- Cost per transaction.
- Manual processing cost.
- Estimated savings.
- Daily and monthly cost trends.
- Cost breakdown.

Clearly distinguish measured costs from configured estimates.

## 10. General UI Requirements

Every page must have:

- Functional navigation.
- Loading states.
- Empty states.
- Error states.
- Success feedback.
- Search and filtering where relevant.
- Responsive layouts.
- Proper validation.
- Accessible controls.

Do not create buttons or navigation elements that do nothing.

---

# J. COMPLETE END-TO-END WORKFLOW

The following workflow defines the intended application behaviour.

## Step 1: Representative Login

The representative logs in.

The backend authenticates the user and retrieves their assigned permissions and retailer access.

## Step 2: Start Voice Session

The representative opens the voice assistant.

The application requests microphone permission and establishes the supported real-time audio session.

## Step 3: Speak Transaction

The representative says:

"Sharma Traders se 12,000 cash mila, aur 2,000 ka damaged carton return hai."

The voice agent processes the speech.

## Step 4: Extract Transaction

Gemini identifies:

- Retailer: Sharma Traders.
- Cash received: ₹12,000.
- Damaged-goods return: ₹2,000.

The backend validates the extracted structure.

If the retailer or transaction details are ambiguous, the agent asks for clarification.

## Step 5: Retrieve Ledger

The agent invokes:

`get_retailer_ledger()`

The backend retrieves the actual retailer ledger from the ERP sandbox.

## Step 6: Validate Policies

The agent invokes:

`check_policy()`

The policy engine evaluates the transaction.

It checks credit exposure, return limits, account status, and representative permissions.

## Step 7: Read Back

The agent reads back the transaction details and relevant information.

The representative can confirm or interrupt to correct values.

Any correction updates the transaction version and triggers revalidation.

## Step 8: Execute or Escalate

If valid and confirmed:

`commit_txn()`

The backend commits the transaction through the ERP adapter.

If policy approval is required:

`escalate_hitl()`

The backend creates an exception and notifies the appropriate manager.

## Step 9: Manager Approval

The manager reviews the exception.

The manager approves or rejects it.

The system records the decision and revalidates the transaction before any subsequent execution.

## Step 10: Transaction Completion

The application retrieves the final ERP result.

It displays:

- Transaction reference.
- Transaction status.
- Updated ledger information.
- Transaction history.
- Confirmation and approval details.

The agent communicates the final result to the representative.

## Step 11: Audit and Cost Tracking

The application records:

- Audio/session events.
- Agent tool calls.
- Policy checks.
- Confirmation events.
- Manager approval events.
- ERP transaction results.
- AI and infrastructure usage.

The unit economics dashboard uses these records to calculate per-transaction costs and business savings.

---

# K. TESTING AND ACCEPTANCE CRITERIA

Testing must verify actual functionality rather than merely confirming that pages render.

## 1. Unit Tests

Test:

- Transaction extraction validation.
- Credit-limit calculations.
- Return-cap validation.
- Role permissions.
- Transaction state transitions.
- Confirmation invalidation.
- Idempotency.
- Cost calculations.

## 2. Integration Tests

Test:

- Backend/database integration.
- Gemini integration.
- Tool invocation.
- ERP sandbox integration.
- Ledger retrieval.
- Transaction commit.
- HITL workflow.
- Audit event creation.

## 3. Agent Workflow Tests

Test:

- Normal transaction.
- Missing retailer.
- Incorrect amount.
- Mid-sentence correction.
- Repeated transaction request.
- Credit-limit violation.
- Return-limit violation.
- Unauthorized representative.
- Manager approval.
- Manager rejection.
- ERP failure.
- Gemini failure.

## 4. Voice Tests

Test:

- English speech.
- Hinglish speech.
- Tanglish speech where supported.
- Noisy audio.
- Background speech.
- Pauses.
- Interruptions.
- Number corrections.
- Ambiguous amounts.

Record the test results and limitations.

## 5. Security Tests

Test:

- Unauthorized transaction attempts.
- Unauthorized retailer access.
- Unauthorized approvals.
- Tool permission bypass attempts.
- Confirmation bypass attempts.
- Duplicate commit attempts.
- Invalid authentication.
- Sensitive data exposure.

## 6. End-to-End Acceptance Criteria

The application must demonstrate all of the following:

- A representative can log in.
- The representative can start a real voice session.
- The agent can understand a transaction.
- The agent can retrieve a real retailer ledger.
- The policy engine can validate the transaction.
- The agent reads back the transaction.
- A correction invalidates previous confirmation.
- A valid confirmed transaction is actually committed to the sandbox.
- The updated ledger reflects the transaction.
- A policy violation creates a real approval request.
- An authorized manager can approve or reject it.
- The transaction cannot bypass approval.
- Agent actions are auditable.
- Per-transaction costs can be measured or transparently estimated.
- The application can be run using the supplied instructions.

Do not mark the project complete if any critical acceptance criterion remains unverified.

---

# L. DEPLOYMENT AND EXECUTION

Provide:

1. Complete frontend project.
2. Complete backend project.
3. Database schema and migrations.
4. ERP integration adapter.
5. Gemini integration.
6. Governance and policy engine.
7. Agent tool definitions.
8. Manager approval workflow.
9. Audit implementation.
10. Unit economics implementation.
11. Test suite.
12. Environment configuration.
13. README.
14. Local execution instructions.
15. Cloud deployment instructions.

The README must explain:

- Architecture.
- Technology stack.
- Prerequisites.
- Installation.
- Environment variables.
- Database setup.
- Gemini configuration.
- ERP sandbox configuration.
- Local development.
- Running tests.
- Building frontend.
- Starting backend.
- Deployment.
- Known limitations.

Provide an `.env.example` containing variable names and placeholder values only.

Never commit actual API keys, passwords, or credentials.

The application must be runnable from a clean environment by following the documentation.

---

# M. IMPLEMENTATION PHASES

Build incrementally.

Each phase must result in working and verifiable functionality.

## Phase 1: Architecture and Foundation

- Inspect the environment and existing repository.
- Establish the application architecture.
- Resolve important technical ambiguities.
- Set up frontend and backend.
- Set up database.
- Establish authentication.
- Create project documentation.

Deliverable: A runnable application foundation.

## Phase 2: Core Backend and Business Logic

- Implement retailers.
- Implement transaction models.
- Implement policy engine.
- Implement validation.
- Implement transaction state management.
- Implement role-based permissions.
- Implement audit events.

Deliverable: Working backend business operations.

## Phase 3: ERP/Ledger Sandbox Integration

- Select and configure sandbox.
- Implement integration adapter.
- Retrieve actual ledger data.
- Implement payment posting.
- Implement return posting.
- Implement transaction status retrieval.
- Implement idempotency.
- Verify ledger updates.

Deliverable: Real persistent transaction execution.

This phase is a high priority because of evaluator feedback.

## Phase 4: Frontend

- Implement login.
- Implement representative dashboard.
- Implement voice interface.
- Implement retailer views.
- Implement transaction review.
- Implement manager dashboard.
- Implement administrator screens.
- Implement audit dashboard.

Deliverable: Functional user interface connected to the backend.

## Phase 5: Gemini and Agent Integration

- Integrate the selected Gemini real-time API.
- Implement audio sessions.
- Implement conversational state.
- Implement transaction extraction.
- Implement agent tools.
- Implement governance gateway.
- Implement read-back confirmation.
- Implement tool execution.

Deliverable: A functional voice-powered transaction agent.

## Phase 6: Noisy Voice and Barge-In

- Implement interruption handling.
- Implement correction handling.
- Test Hinglish and Tanglish scenarios.
- Test noisy audio.
- Improve clarification behaviour.
- Document measured results.

Deliverable: A demonstrable field-oriented voice experience.

## Phase 7: HITL and Governance

- Implement exception creation.
- Implement manager assignment.
- Implement approval and rejection.
- Implement revalidation.
- Implement permission enforcement.
- Implement notifications or in-app updates.

Deliverable: A complete approval workflow.

## Phase 8: Unit Economics

- Collect usage information.
- Calculate transaction costs.
- Configure cost assumptions.
- Implement cost analytics.
- Implement economics dashboard.
- Validate calculations.

Deliverable: Transparent per-transaction cost reporting.

## Phase 9: Testing and Hardening

- Run unit tests.
- Run integration tests.
- Run end-to-end tests.
- Run voice tests.
- Run security tests.
- Fix failures.
- Verify all acceptance criteria.

Deliverable: Verified application.

## Phase 10: Final Documentation and Deployment

- Finalise README.
- Finalise environment setup.
- Document architecture.
- Document integrations.
- Document limitations.
- Provide deployment instructions.
- Provide a demonstration guide.

Deliverable: A complete runnable application.

---

# N. STRICT CODING AGENT INSTRUCTIONS

These instructions are mandatory.

## 1. Build a Real Application

Do not build a prototype disguised as a finished product.

Every major feature must have working frontend, backend, persistent storage, and actual integrations wherever applicable.

## 2. No Fake Functionality

Never use:

- Hardcoded responses pretending to be AI-generated.
- Mock ledger data presented as live ERP data.
- Static dashboards pretending to show live information.
- Buttons that do nothing.
- Simulated transaction commits presented as actual commits.
- Simulated approvals presented as actual manager approvals.
- Fabricated AI usage costs presented as measured costs.

Mocks may be used in isolated automated tests.

If an external integration cannot be accessed, create a clearly labelled development/test adapter and document the limitation.

Never misrepresent test mode as production or live mode.

## 3. Validate External Capabilities

Before implementing Gemini Enterprise or other Google Cloud integrations:

- Verify the currently available APIs.
- Verify supported model capabilities.
- Verify tool-calling mechanisms.
- Verify authentication.
- Verify supported audio formats.
- Verify streaming and interruption behaviour.
- Verify required permissions.
- Verify pricing and usage metering.

Do not invent SDK methods, API endpoints, or enterprise governance features.

If the exact proposed integration is unavailable, choose the closest supported architecture and document the difference.

## 4. Respect the Architecture

Follow the proposed technology stack unless a technical limitation justifies a change.

Explain material architectural changes.

Maintain a clear separation between the AI agent, business rules, ERP integration, and financial records.

## 5. Prioritise Functionality

Build the core business workflow before spending excessive effort on animations, decorative UI elements, or visual polish.

## 6. Verify Every Implementation

Do not assume generated code works.

Run the application.

Run the tests.

Validate actual integrations.

Inspect logs.

Fix errors.

Verify the workflow before moving forward.

## 7. Maintain a Requirement Traceability Matrix

Create a document mapping every requirement to:

- Requirement ID.
- Original requirement or feedback.
- Implemented component.
- Implementation status.
- Relevant test.
- Verification result.

No important requirement may be silently omitted.

## 8. Make Independent Technical Decisions

Make reasonable technical decisions without repeatedly requesting approval.

Document assumptions.

However, do not invent:

- Business policies.
- ERP contracts.
- Credentials.
- Financial rules.
- External integration capabilities.
- Unverified pricing.

Ask focused questions only when a genuinely blocking decision cannot be resolved safely.

## 9. Maintain Project Documentation

Maintain:

- Architecture decisions.
- Implementation progress.
- Completed features.
- Outstanding work.
- Known limitations.
- Testing results.
- Integration status.

## 10. Never Declare Completion Prematurely

The application is complete only when:

- Required features are implemented.
- Critical workflows work end to end.
- ERP sandbox integration is verified.
- Voice interaction is demonstrated.
- Barge-in and correction are demonstrated.
- HITL works.
- Role permissions are enforced.
- Audit records are generated.
- Unit economics are implemented.
- Critical tests pass.
- Documentation and execution instructions are complete.

---

# O. UNRESOLVED QUESTIONS AND ASSUMPTIONS

Before making irreversible architectural decisions, inspect the available environment and identify unresolved details.

The following are known areas requiring validation:

1. **ERP sandbox:** Is an existing ERP sandbox available? If not, select and document a suitable persistent sandbox.
2. **Financial source of truth:** Confirm whether the ERP or a dedicated ledger service is authoritative. Firestore should not silently become a competing financial ledger.
3. **Gemini integration:** Validate the exact supported integration between Gemini Live API, Vertex AI, and Gemini Enterprise.
4. **Governance gateway:** Determine whether the proposed governance functionality is available natively or must be implemented as a backend-controlled authorization layer.
5. **Business policies:** Actual credit limits, return caps, and approval thresholds must be configurable rather than invented.
6. **Voice languages:** Validate the chosen model's actual Hinglish and Tanglish performance.
7. **Pricing:** Use verified model and infrastructure pricing wherever possible. Label assumptions.
8. **Deployment:** Confirm the available Google Cloud project, permissions, and deployment environment before attempting cloud deployment.

Use sensible development defaults where possible, but document them.

Do not block all development merely because production credentials are unavailable. Build isolated integration interfaces and a clearly labelled test environment so that the application remains executable.

---

# P. FINAL DELIVERABLES

At the end of the project, provide:

1. Complete working source code.
2. Frontend application.
3. Backend application.
4. Persistent database implementation.
5. Gemini integration.
6. ERP/ledger sandbox integration.
7. Agent tool definitions.
8. Governance and role-based access control.
9. Transaction policy engine.
10. Mandatory read-back and confirmation workflow.
11. HITL manager dashboard and workflow.
12. Audit and compliance implementation.
13. Unit economics dashboard.
14. Automated tests.
15. Environment configuration example.
16. README and setup instructions.
17. Architecture documentation.
18. Requirement traceability matrix.
19. Known limitations and unresolved production dependencies.
20. End-to-end demonstration instructions.

## Final success definition

KhaataVoice must demonstrate the following complete journey:

A field representative speaks naturally in Hinglish or Tanglish in a noisy environment. The system understands the transaction, handles interruptions and corrections, retrieves the retailer's actual ledger, validates credit and return policies, reads back the transaction, obtains explicit confirmation, and either commits the transaction to a real ERP/ledger sandbox or escalates it to an authorized manager.

The final transaction must be persistent, traceable, auditable, and reflected in the updated ledger.

The application must also demonstrate the actual or transparently estimated cost of processing that transaction.

**Build the complete application, verify it, document it, and deliver a working end-to-end product. Do not stop at architecture diagrams, generated UI screens, simulated workflows, or a basic voice chatbot.**
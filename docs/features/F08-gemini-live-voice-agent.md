# F08: Vertex AI Gemini Live Voice Streaming & Multilingual Agent

- **Status:** Implemented – Awaiting Approval
- **Master Prompt Mapping:** Phase 5; Sections B.1 (Real-Time Voice Interaction), B.2 (Code-Switched Speech Understanding), D.1 (AI Responsibilities), D.2 (Gemini Live Integration), D.7 (Failure Handling), E.3 (AI & Voice), G (Streaming Endpoint)
- **Dependencies:** `F07` (Completed – Approved)

---

## 1. Objectives & Requirements

Connect real-time bidirectional voice streaming via the official **`google-genai`** Python SDK directly onto the `F07` **Governance Agent Gateway**, keeping all Vertex AI / Gemini credentials strictly server-side:

1. **Verified Vertex AI Keyless ADC Integration (`gemini_client.py`):**
   - Defaults to `GEMINI_PROVIDER=vertexai` initializing `genai.Client(vertexai=True, project=GOOGLE_CLOUD_PROJECT, location=GOOGLE_CLOUD_LOCATION)` (`khaatavoice-prod` / `us-central1`) with **zero JSON key paths or credentials in repo/`.env`** (uses local `gcloud` ADC and Cloud Run `khaatavoice-backend` Service Account).
   - Retains `GEMINI_PROVIDER=ai_studio` (`GEMINI_API_KEY`) as an optional fallback.
   - Uses verified live model **`gemini-live-2.5-flash-native-audio`** (confirmed active in `khaatavoice-prod` `us-central1` with native 16 kHz PCM input, 24 kHz PCM output, input/output audio transcription, automatic VAD barge-in, tool calling, and measured `usage_metadata`).
2. **Multilingual Hinglish & Tanglish Field Agent Prompting (`prompts.py`):**
   - Injects authenticated representative identity and assigned retailer roster into the system instruction.
   - Enforces natural code-switched Hinglish/Tanglish/English speech understanding, ambiguity clarification (never guessing unclear numbers), mandatory spoken read-back before financial writes, immediate correction handling, and strict tool orchestration (`READ → CONFIRM → ACT`).
3. **Real-Time Gemini Live Bridge & Usage Metering (`live_bridge.py`):**
   - Manages the async bidirectional session (`client.aio.live.connect`) with continuous multi-turn receive loop (`while not stop_event.is_set(): async for msg in session.receive():`).
   - Intercepts every Gemini `tool_call` and executes it strictly through **`GovernanceAgentGateway.execute_tool_async(...)`** (never direct DB/ERP calls), returning governed `types.FunctionResponse` payloads back to Gemini.
   - Handles server-side `interrupted` signals (native barge-in), `session_resumption` handles for transient reconnect recovery, and bounded retry handling.
   - Captures real measured telemetry (`audio_input_seconds`, `audio_output_seconds`, `input_tokens`, `output_tokens`, `retry_count`, `interruption_count`, `tool_call_count`, `model_identifier`) and persists it into `session.context_metadata["usage_telemetry"]` for `F10` Unit Economics.
4. **Authenticated Bidirectional WebSocket Gateway (`voice_ws.py`):**
   - Endpoint: `WS /ws/v1/agent/sessions/{session_id}` (authenticates JWT via `?token=` query param or `Authorization: Bearer` header + persistent revocation check + session ownership verification).
   - Streams raw 16 kHz PCM binary audio (or base64 JSON `audio_chunk` / `text_turn`) upstream to Gemini Live and streams 24 kHz PCM `audio_out`, live `transcript`, `state_change`, `tool_call`, `interrupted`, `turn_complete` (with usage), and structured `error` frames downstream to the client.
   - Zero Gemini credentials ever touch the browser.

---

## 2. Live Vertex AI Pre-Implementation Verification Findings

Verified against `projects/khaatavoice-prod/locations/us-central1` via keyless ADC using `google-genai 1.75.0`:
- **Model:** `gemini-live-2.5-flash-native-audio` — active and responsive.
- **Audio Formats:** Input `audio/pcm;rate=16000` (16-bit mono PCM); output native 24 kHz PCM audio (`audio/pcm;rate=24000`).
- **Transcriptions:** Both `input_audio_transcription` and `output_audio_transcription` supported natively.
- **Tool Calling:** Emits `msg.tool_call.function_calls`, accepts `session.send_tool_response(function_responses=[types.FunctionResponse(id=..., name=..., response=...)])`, followed by a second turn speaking the grounded tool result (`262,634` audio bytes verified in live probe).
- **Usage Metering:** Returns real `usage_metadata` (`prompt_token_count`, `response_token_count`, `total_token_count`, and per-modality TEXT/AUDIO token counts).

---

## 3. Architectural & Component Changes

### Backend
- `.env.example` & `backend/app/core/config.py` — Add `GEMINI_LIVE_MODEL=gemini-live-2.5-flash-native-audio`, `GEMINI_VOICE_NAME=Aoede`, `AUDIO_INPUT_SAMPLE_RATE=16000`, `AUDIO_OUTPUT_SAMPLE_RATE=24000`, `GEMINI_LIVE_MAX_RECONNECTS=2`.
- `backend/app/agent/gemini_client.py` — Keyless ADC Vertex AI / optional AI Studio `genai.Client` factory + `LiveConnectConfig` builder.
- `backend/app/agent/prompts.py` — Hinglish/Tanglish/English field distribution system instruction builder grounded in representative's assigned retailers.
- `backend/app/agent/live_bridge.py` — `GeminiLiveBridge` & `SessionUsageTelemetry` orchestrating bidirectional streaming, Governance Gateway tool execution, interruption forwarding, reconnect recovery, and usage persistence.
- `backend/app/api/v1/voice_ws.py` — Authenticated WebSocket endpoint `WS /ws/v1/agent/sessions/{session_id}` + `GET /api/v1/agent/live/config` (non-secret audio format & model metadata for frontend PWA).
- `backend/app/main.py` — Mount `voice_ws_router` and support `gemini_bridge_factory_override` for isolated automated WebSocket testing.
- `backend/scripts/verify_gemini_live.py` — Safe read-only live verification CLI testing real Vertex AI Gemini Live (`gemini-live-2.5-flash-native-audio`) + `GovernanceAgentGateway` + live Odoo 19.0 ledger lookup in Hinglish.

### Frontend
- None in `F08` (Browser Web Audio `AudioWorklet` UI is scoped to `F12`).

### Database / Persistence
- Stores live transcripts, state transitions, tool calls, and `usage_telemetry` in Firestore `agent_sessions.context_metadata` (never storing raw audio) and emits hash-chained `AGENT_TOOL_CALL` / `VOICE_SESSION_*` events to BigQuery `khaatavoice_audit.audit_events`.

---

## 4. Detailed Implementation Plan

1. Add `gemini_live_model`, `gemini_voice_name`, audio sample rate, and reconnect config fields to `.env.example` and `backend/app/core/config.py`.
2. Implement `backend/app/agent/gemini_client.py` (keyless ADC Vertex AI default + optional AI Studio fallback + `build_live_connect_config()`).
3. Implement `backend/app/agent/prompts.py` (Hinglish/Tanglish/English system prompt with strict `READ → CONFIRM → ACT` discipline).
4. Implement `backend/app/agent/live_bridge.py` (`SessionUsageTelemetry`, `GeminiLiveBridge` with continuous receive loop, Governance Gateway tool execution, interruption handling, reconnect recovery, and telemetry persistence).
5. Implement `backend/app/api/v1/voice_ws.py` (`WS /ws/v1/agent/sessions/{session_id}`, `GET /api/v1/agent/live/config`) and mount in `backend/app/main.py`.
6. Create `backend/scripts/verify_gemini_live.py` for repeatable live Vertex AI + Odoo read-only verification.
7. Write comprehensive automated unit & WebSocket integration tests in `backend/tests/test_f08_gemini_live.py` AND run live verification against Vertex AI `khaatavoice-prod`.

---

## 5. Acceptance Criteria

- [x] `create_genai_client()` initializes Vertex AI with `vertexai=True`, `project=khaatavoice-prod`, `location=us-central1` via keyless ADC (zero hardcoded key paths) and supports optional `ai_studio` fallback.
- [x] `WS /ws/v1/agent/sessions/{session_id}` rejects unauthenticated, revoked-token, non-owner, or closed-session connections cleanly (`4401`/`4403`/`4409`).
- [x] Bidirectional WebSocket streams 16 kHz PCM audio / text turns upstream and forwards `audio_out` (24 kHz PCM), `transcript`, `state_change`, `interrupted`, `tool_call`, and `turn_complete` downstream.
- [x] Gemini `tool_call` events execute strictly through `GovernanceAgentGateway.execute_tool_async()` (blocking unregistered tools & unauthorized retailers server-side) and feed governed `FunctionResponse` back to Gemini.
- [x] Real audio duration and Gemini `usage_metadata` token counts persist into `session.context_metadata["usage_telemetry"]`.
- [x] Transient Gemini disconnect triggers structured error/reconnection recovery without reporting false financial success.
- [x] Live Vertex AI verification (`verify_gemini_live.py`) proves Hinglish query → real Gemini `get_retailer_ledger` tool call → live Odoo 19.0 balance → real spoken audio response & measured tokens.
- [x] All `F01`–`F08` automated tests pass with zero regressions (44/44).

---

## 6. Testing Plan & Verification Strategy

- **Unit & WebSocket Integration tests (`backend/tests/test_f08_gemini_live.py`):**
  - `create_genai_client` unit tests verifying keyless Vertex AI initialization, AI Studio fallback, and missing API key error.
  - `build_live_connect_config` & `build_system_instruction` verification (audio modalities, transcriptions, VAD `START_OF_ACTIVITY_INTERRUPTS`, all 6 governed tool declarations, Hinglish/Tanglish instructions).
  - Full `GeminiLiveBridge` end-to-end async test (with simulated Gemini Live session): binary 16 kHz PCM input + text turn → Gemini emits `get_retailer_ledger` tool call → Governance Gateway executes against Odoo adapter → `FunctionResponse` sent back → Gemini emits `audio_out` + `output_transcription` + `usage_metadata` + `interrupted` event → verifies persisted `usage_telemetry` & transcripts!
  - Governance security inside Live Bridge: Gemini hallucinating an unregistered tool (`override_credit_limit`) is blocked by Governance Gateway and receives structured `{ok: false, error_code: "TOOL_NOT_ALLOWED"}` response (never executes, audit logged!).
  - WebSocket endpoint auth/security tests via ASGI WebSocket scope: missing token (`4401`), revoked token (`4401`), Rep 2 connecting to Rep 1's session (`4403`), and `GET /api/v1/agent/live/config` returning non-secret config.
- **Live Vertex AI + Live Odoo Test (`backend/scripts/verify_gemini_live.py`):**
  - Executes a live Hinglish query against `gemini-live-2.5-flash-native-audio` on `khaatavoice-prod` (`us-central1`) routed through `GovernanceAgentGateway` to live Odoo 19.0 (`KV-RET-001` Kumar Stores) with zero ledger mutation.
- **Regression tests:** Re-run `F01`–`F07`.

---

## 7. Post-Implementation Record

### Files Created / Modified
- **Created:**
  - `backend/app/agent/prompts.py` — Grounded multilingual Hinglish/Tanglish/English field distribution system prompt enforcing `READ → CONFIRM → ACT`, ambiguity clarification, and barge-in correction rules.
  - `backend/app/agent/gemini_client.py` — Keyless ADC `google-genai` Vertex AI default client factory (`vertexai=True`, `khaatavoice-prod`, `us-central1`) + optional `ai_studio` fallback + `build_live_connect_config()` with native audio, input/output transcriptions, VAD `START_OF_ACTIVITY_INTERRUPTS`, session resumption, and all 6 governed tool declarations.
  - `backend/app/agent/live_bridge.py` — `SessionUsageTelemetry` and `GeminiLiveBridge` managing continuous multi-turn receive loop, Governance Gateway tool execution, server/client barge-in interruption signaling, bounded reconnect recovery, and persisted measured usage telemetry.
  - `backend/app/api/v1/voice_ws.py` — Authenticated `WS /ws/v1/agent/sessions/{session_id}` and non-secret `GET /api/v1/agent/live/config`.
  - `backend/scripts/verify_gemini_live.py` — Safe read-only live Vertex AI + Governance Gateway + Odoo 19.0 Hinglish verification CLI.
  - `backend/tests/test_f08_gemini_live.py` — 4 comprehensive test suites (keyless ADC client factory, multilingual LiveConnectConfig, end-to-end `GeminiLiveBridge` audio/tool/governance-block/reconnect/telemetry test, and WebSocket auth/ownership/config tests).
- **Modified:**
  - `.env.example` & `backend/app/core/config.py` (`GEMINI_LIVE_MODEL`, `GEMINI_VOICE_NAME`, audio sample rates, `GEMINI_LIVE_MAX_RECONNECTS`).
  - `backend/app/main.py` (mounted `voice_ws_router`, added `genai_client_override`).
  - `DEVELOPMENT_PROGRESS.md`, `docs/REQUIREMENT_TRACEABILITY_MATRIX.md`.

### Key Technical Decisions
- **Verified Live Model:** Live Vertex AI probe confirmed `gemini-live-2.5-flash-native-audio` is active in `projects/khaatavoice-prod/locations/us-central1` via keyless ADC with 16 kHz PCM input, 24 kHz PCM output, real-time input/output transcriptions, VAD barge-in, tool calling, and real `usage_metadata`.
- **Continuous Multi-Turn Receive Loop:** Verified empirically that Gemini Live emits a `turn_complete` after requesting a `tool_call` and then speaks the grounded tool response in the next turn; `_receiver_loop()` loops continuously across turns until disconnect.
- **Zero Client-Side Secrets:** Browser clients connect strictly to FastAPI `WS /ws/v1/agent/sessions/{session_id}` using their short-lived user JWT; Vertex AI ADC stays 100% server-side.

### Impact on Existing Features
- Zero breaking changes; all 40 prior `F01`–`F07` tests continue to pass cleanly.

### Automated & Live Verification Results
- **`pytest backend/tests -v`:** **44 passed, 0 failed** in `19.50s`.
- **Live Vertex AI + Live Odoo 19.0 (`backend/scripts/verify_gemini_live.py`):** Exit code `0`, `0` errors:
  - Model: `gemini-live-2.5-flash-native-audio` (`vertexai`, `ADC_KEYLESS`, `khaatavoice-prod`/`us-central1`).
  - Tool call executed via Governance Gateway: `get_retailer_ledger(retailer_id="KV-RET-001")` -> `ok: true`.
  - Spoken Hinglish response accurately reported live Odoo balance `₹6,500`, credit limit `₹50,000`, available credit `₹43,500` across `40` audio chunks (`8.752s`, `420,074` bytes) with `2,100` measured tokens (`1,797` input / `303` output).

### Known Limitations / Outstanding Issues
- Dedicated noisy van/shop Hinglish/Tanglish audio resilience tuning, explicit mid-sentence number-correction evaluation harness, and measured accuracy benchmark report are scoped to **`F09`** (Evaluator Priority 2).
- Browser Web Audio API `AudioWorklet` UI is scoped to **`F12`**.

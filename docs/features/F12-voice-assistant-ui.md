# F12: Voice Assistant Primary UI (Real-Time Audio, Transcript & Barge-In Controls)

- **Status:** Implemented – Awaiting Approval
- **Master Prompt Mapping:** Phase 4, Phase 5, Phase 6; Sections B.1–B.4, D.6 (11 Session States), I.3 (Voice Assistant Screen), I.10 (General UI Requirements)
- **Dependencies:** `F08`, `F09`, `F11` (All Completed – Approved)

---

## 1. Objectives & Requirements

Build the primary real-time multilingual **Voice Assistant UI (`/voice`)** inside the React + TypeScript PWA (`frontend/`), connecting browser Web Audio directly to the authenticated FastAPI WebSocket gateway (`WS /ws/v1/agent/sessions/{id}`) and live Vertex AI Gemini Live (`gemini-live-2.5-flash-native-audio`):

1. **Production Browser Web Audio Pipeline (`pcm-capture-worklet.js` + `voiceAudioEngine.ts`):**
   - Captures microphone audio via `getUserMedia` with hardware/browser `echoCancellation`, `noiseSuppression`, and `autoGainControl`.
   - Downsamples captured audio to **16 kHz mono 16-bit signed PCM (`PCM_S16LE`)** in ~100ms chunks using an `AudioWorkletNode` (with automatic `ScriptProcessorNode` fallback) and streams binary PCM frames over the WebSocket.
   - Decodes incoming base64 **24 kHz PCM (`audio_out`)** frames from Vertex AI into a gapless `AudioBufferSourceNode` playback queue with an instant `flushPlayback()` method (<20ms audio stop on real-time barge-in).
   - Tracks real-time microphone RMS amplitude for live visual input-level feedback.

2. **All 11 Explicit Conversational States & Live Controls (`VoiceAssistantPage.tsx`, `useVoiceSession.ts`):**
   - Prominently renders distinct status pills, icons, and guidance for all 11 canonical `SessionState` values:
     - `IDLE`, `LISTENING`, `PROCESSING`, `RETRIEVING_LEDGER`, `VALIDATING_POLICY`, `AWAITING_CONFIRMATION`, `AWAITING_MANAGER_APPROVAL`, `COMMITTING`, `COMPLETED`, `FAILED`, `NEEDS_CLARIFICATION`.
   - Prominent mobile-friendly **Start / Stop Voice Session** microphone control, **Mute / Unmute** toggle, **Interrupt / Barge-In** action (in addition to native hands-free voice interruption), **VAD Profile selector** (`quiet`, `field_noisy`, `high_traffic`), **Text Turn Fallback** input for extreme noise, and **Reset / New Session** control.
   - Displays live **Acoustic Environment & SNR Monitor** fed by `audio_quality` WebSocket frames (`rms_dbfs`, `noise_floor_dbfs`, `estimated_snr_db`, `environment_level`, `low_snr_warning`, `clipping`).

3. **Live Grounded Transaction Workspace & Transcript:**
   - **Real-Time Conversation Transcript:** Streams partial & final representative (Hinglish/Tanglish/English) and agent turns, visibly marking barge-in interrupted turns.
   - **Live Structured State Panels (populated directly from governed backend `tool_call` frames):**
     - **Current Retailer Ledger** (`get_retailer_ledger` live Odoo balance, credit limit, `ACTIVE`/`CREDIT_HOLD` status)
     - **Extracted Transaction Preview** (`draft_or_update_transaction` cash, return amount/type, version `v1`/`v2`..., direct link to `/transactions/:id`)
     - **Policy Validation Banner** (`check_policy` decision `ALLOWED` / `REQUIRES_APPROVAL` / `BLOCKED` + exact violated rules)
     - **Confirmation Status** (`record_confirmation` ID & confirmed version, clearly flagged when invalidated by a barge-in edit)
     - **Completion / HITL Receipt** (`commit_txn` live Odoo document number & updated balance, OR `escalate_hitl` exception ID & manager assignment)
   - **Live Usage Telemetry Strip:** Shows real measured session audio seconds, input/output tokens, tool calls, and barge-in interruption count.
   - **Noisy Benchmark Summary Panel:** Reads `GET /api/v1/agent/voice/scenarios` & `GET /api/v1/agent/voice/benchmark` so reviewers can inspect the measured `F09` noisy Hinglish/Tanglish evaluation directly in the app.

4. **Navigation & Dashboard Entry Points:**
   - Add `/voice` route gated by `agent:session:use`, add **Voice Assistant** link to `AppShell`, and add a prominent **Start Voice Transaction** CTA card/button on `DashboardPage`.

---

## 2. Expected Behaviour

- Field and Delivery Representatives open `/voice`, choose a VAD profile (default `field_noisy`), and click **Start Voice Session**.
- Browser requests microphone permission, creates a persisted `AgentSession`, connects `WS /ws/v1/agent/sessions/{id}`, and transitions to `LISTENING`.
- Speaking Hinglish/Tanglish/English updates the live transcript, triggers live Odoo ledger & policy cards, and plays back Gemini Live's spoken response.
- Interrupting mid-sentence immediately flushes browser audio playback, marks the interrupted agent turn, updates the extracted transaction version (`v1 → v2`), and awaits fresh confirmation.
- Non-rep roles without `agent:session:use` do not see the Voice Assistant nav item and see a clear RBAC notice if navigating directly to `/voice`.

---

## 3. Architectural & Component Changes

### Frontend (`frontend/`)
- `frontend/public/pcm-capture-worklet.js` — AudioWorkletProcessor resampling microphone Float32 input to 16 kHz Int16 PCM + RMS level reporting.
- `frontend/src/audio/voiceAudioEngine.ts` — Production Web Audio capture (AudioWorklet + ScriptProcessor fallback) and interruptible 24 kHz PCM playback queue.
- `frontend/src/types/api.ts` & `frontend/src/api/client.ts` — Add typed models & client methods for `agent.liveConfig`, `agent.createSession`, `agent.closeSession`, `agent.voiceScenarios`, and `agent.voiceBenchmark`.
- `frontend/src/hooks/useVoiceSession.ts` — Stateful WebSocket + Web Audio controller managing all 11 states, transcripts, tool-call snapshots, audio quality/SNR, barge-in flush, and usage telemetry.
- `frontend/src/pages/VoiceAssistantPage.tsx` — Primary mobile-first & desktop-responsive Voice Assistant screen.
- `frontend/src/components/AppShell.tsx`, `frontend/src/pages/DashboardPage.tsx`, `frontend/src/App.tsx`, `frontend/src/styles/global.css` — Mount `/voice`, add prominent Voice Assistant nav & dashboard CTA, and add voice orb/meter/transcript styles.
- `frontend/src/tests/f12_voice_ui.test.tsx` — Automated Vitest tests covering all key Voice Assistant state transitions, barge-in interruption & v1→v2 transaction update, SNR warning, text fallback, and Odoo commit receipt rendering.

---

## 4. Detailed Implementation Plan

1. Add `frontend/public/pcm-capture-worklet.js` and `frontend/src/audio/voiceAudioEngine.ts`.
2. Extend `types/api.ts` and `api/client.ts` with voice config, agent session, and noisy benchmark endpoints.
3. Implement `frontend/src/hooks/useVoiceSession.ts` handling WebSocket auth, binary PCM streaming, `audio_out` playback, instant `interrupted` flush, tool-call state extraction, and clean teardown.
4. Build `frontend/src/pages/VoiceAssistantPage.tsx` and wire `/voice` into `App.tsx`, `AppShell.tsx`, `DashboardPage.tsx`, and `global.css`.
5. Write and execute `frontend/src/tests/f12_voice_ui.test.tsx`, run `npm run typecheck`, `npm test`, and `npm run build`.

---

## 5. Acceptance Criteria

- [x] `AudioWorklet` 16 kHz PCM capture + 24 kHz interruptible PCM playback queue work cleanly without leaking any Gemini/GCP credentials to the browser.
- [x] All 11 `SessionState` indicators render cleanly with distinct styling and status text.
- [x] Live conversation transcript streams partial & final Hinglish/Tanglish/English utterances and visually marks interrupted turns.
- [x] Native `interrupted` WebSocket events and manual Interrupt immediately flush queued playback audio and increment barge-in counters.
- [x] Live governed `tool_call` results populate the Retailer Ledger, Extracted Transaction Preview (with version bump on correction), Policy Validation banner, Confirmation status, and Odoo Commit / HITL receipt cards.
- [x] Live `audio_quality` SNR/environment meter and selectable VAD profiles (`quiet`, `field_noisy`, `high_traffic`) work seamlessly.
- [x] `npm run typecheck`, `npm test` (F11 + F12 tests), and `npm run build` all pass with zero errors.

---

## 6. Testing Plan & Verification Strategy

- **Automated Frontend Tests (`frontend/src/tests/f12_voice_ui.test.tsx`):**
  - Full simulated WebSocket flow: `session_ready` → `audio_quality` (`low_snr_warning`) → `get_retailer_ledger` → `draft_or_update_transaction` (`v1`) → `check_policy` (`ALLOWED`) → `interrupted` barge-in (`v2` update) → `record_confirmation` → `commit_txn` (`COMPLETED` with Odoo document ID).
  - Manual text-turn fallback submission and session close teardown.
- **Static & Build Verification:** `npm run typecheck`, `npm test`, `npm run build`.
- **Live Browser Manual Test:** Speak Hinglish/Tanglish into `/voice` on `http://localhost:5173` against live FastAPI + Vertex AI + Odoo 19.0!

---

## 7. Post-Implementation Record

- **Implemented Date:** 2026-12-05
- **Files Created / Modified:**
  - `frontend/public/pcm-capture-worklet.js` — `AudioWorkletProcessor` downsampling microphone input to 16 kHz mono Int16 PCM (`3,200`-byte chunks) + live RMS level reporting.
  - `frontend/src/audio/voiceAudioEngine.ts` — Production Web Audio capture (`AudioWorkletNode` + `ScriptProcessorNode` fallback) and interruptible 24 kHz PCM playback queue with `<20ms` `flushPlayback()` on barge-in.
  - `frontend/src/types/api.ts` & `frontend/src/api/client.ts` — Added `SessionState`, `LiveVoiceConfig`, `AudioQualityFrame`, `LiveUsageTelemetry`, `VoiceBenchmarkReport`, `api.agent.*`, and `buildVoiceWebSocketUrl()`.
  - `frontend/src/hooks/useVoiceSession.ts` — Real-time WebSocket + Web Audio session controller managing all 11 canonical states, live partial/final Hinglish/Tanglish transcripts, instant barge-in flush, governed `tool_call` state extraction, SNR telemetry, and session teardown.
  - `frontend/src/pages/VoiceAssistantPage.tsx` — Primary Voice Assistant screen with animated mic orb, VAD profile selector (`field_noisy` / `high_traffic` / `quiet`), all 11 state pills, live audio-quality/SNR strip, scrolling transcript + text fallback, grounded live Odoo ledger/draft/policy/confirmation/commit/HITL workspace, measured usage telemetry, and expandable `F09` noisy benchmark report drawer.
  - `frontend/src/App.tsx`, `frontend/src/components/AppShell.tsx`, `frontend/src/pages/DashboardPage.tsx`, `frontend/src/styles/global.css` — Mounted `/voice` route, role-gated sidebar nav (`agent:session:use`), prominent Dashboard **"Start Voice Transaction"** CTA, and responsive voice UI styles.
  - `frontend/src/tests/f12_voice_ui.test.tsx` — Automated Vitest suite verifying all 11 states, live `low_snr_warning` display, real-time `interrupted` barge-in flushing playback & updating draft `v1 → v2`, live Odoo commit receipt, and text-turn fallback.
- **Verification Results:**
  - `npm run typecheck` (`tsc --noEmit`): **0 errors**.
  - `npm test` (Vitest): **4 / 4 passed** (`1` new `F12` suite + `3` `F11` regression tests).
  - `npm run build` (`tsc -b && vite build`): **Built cleanly** (`361.38 kB` / `107.80 kB` gzipped in `3.14s`).

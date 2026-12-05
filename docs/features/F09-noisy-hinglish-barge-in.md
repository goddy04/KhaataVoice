# F09: Noisy Field Audio Resilience, Real-Time Barge-In & Voice Evaluation Harness *(Evaluator Priority 2)*

- **Status:** Implemented – Awaiting Approval
- **Master Prompt Mapping:** Phase 6; Sections B.3 (Market Noise Resilience), B.4 (Real-Time Barge-In), C (Priority 2 — Demonstrate Noisy Hinglish Barge-In), K.4 (Voice Tests)
- **Dependencies:** `F08` (Completed – Approved)

---

## 1. Objectives & Requirements

Directly satisfy **Evaluator Feedback Priority 2** by hardening real-time voice handling for noisy Tier-2/Tier-3 market/van/shop conditions, tracking real-time barge-in & mid-sentence correction recovery, and delivering a repeatable, honestly measured Hinglish/Tanglish voice evaluation harness:

1. **Noise-Resilient VAD Profiles & Audio Signal Diagnostics (`audio_resilience.py`):**
   - Provide selectable Vertex AI Gemini Live VAD profiles (`quiet`, `field_noisy` default, `high_traffic`) tuning `StartSensitivity`, `EndSensitivity`, `prefix_padding_ms`, and `silence_duration_ms` so brief traffic/shop clatter does not falsely trigger speech while natural Hinglish/Tanglish pauses are preserved.
   - Implement real-time `AudioSignalMonitor` operating on incoming 16 kHz PCM frames to measure:
     - RMS loudness (`dBFS`), rolling background noise floor (`dBFS`), estimated Signal-to-Noise Ratio (`SNR dB`), clipping detection, and acoustic environment classification (`QUIET`, `MODERATE_SHOP`, `HIGH_TRAFFIC_NOISE`).
     - Emits periodic `audio_quality` telemetry frames over the WebSocket (`rms_dbfs`, `noise_floor_dbfs`, `estimated_snr_db`, `environment_level`, `vad_profile`, `low_snr_warning`) so the UI (`F12`) and evaluation harness receive real acoustic feedback without claiming the system is "noise-proof".
   - Provide deterministic field-noise synthesis & SNR mixing utility (`generate_field_noise_pcm`, `mix_pcm_at_snr`) blending van diesel rumble + shop crowd pink noise + intermittent vehicle horn/clatter spikes at exact controlled SNR levels (`15 dB`, `10 dB`, `6 dB`).
2. **Real-Time Barge-In & Mid-Sentence Correction Tracking (`live_bridge.py`, `voice_ws.py`):**
   - Support selecting `vad_profile` (`quiet` | `field_noisy` | `high_traffic`) on WebSocket connect (`?vad_profile=field_noisy`) and runtime telemetry frames.
   - Record structured `barge_in_events` into `session.context_metadata["barge_in_events"]` capturing timestamp, interrupted utterance, active transaction version before/after correction, and whether a prior confirmation was invalidated.
   - Expose REST metadata endpoints:
     - `GET /api/v1/agent/voice/scenarios` — Lists the repeatable Scenarios A, B, C1 (Hinglish), C2 (Tanglish), and D plus VAD profile definitions.
     - `GET /api/v1/agent/voice/benchmark` — Returns the latest real measured evaluation report persisted by the voice benchmark harness (clearly returning `not_run` if no benchmark file exists — never returning fabricated numbers!).
3. **Repeatable Live Noisy Hinglish/Tanglish Barge-In Evaluation Harness (`backend/scripts/run_voice_benchmark.py`):**
   - Runs **real spoken 16 kHz PCM audio** mixed with controlled market/van/shop noise at exact measured SNR against **live Vertex AI `gemini-live-2.5-flash-native-audio`** + **`GovernanceAgentGateway`** + **live Odoo 19.0** (using isolated temporary SQLite state so zero live Odoo mutations occur).
   - Evaluates all **4 mandatory Evaluator Priority 2 Scenarios** (Section C Priority 2):
     - **Scenario A (Noise Handling — Hinglish + 10 dB Traffic/Shop Noise):** *"Kumar Stores se 5,000 cash mila."* → verifies live ledger lookup (`KV-RET-001`), extracted `cash_received == 5000`, and `check_policy`.
     - **Scenario B (Real-Time Mid-Sentence Barge-In Number Correction — Hinglish + 10 dB Noise):**
       - Turn 1: *"Kumar Stores se 10,000 cash mila."* → waits until Gemini actively streams read-back audio (`audio_out`).
       - Mid-playback interruption: streams noisy correction audio *"Wait! 12,000 cash tha, 10,000 nahi!"* WHILE Gemini is speaking → verifies `interrupted` event fires, `draft_or_update_transaction` bumps `transaction_version` to `>= 2` with `cash_received == 12000`, and updated read-back quotes `12,000`!
     - **Scenario C1 (Mixed-Language Combined Transaction — Hinglish + 10 dB Noise):** *"Kumar Stores se 12,000 cash mila, aur 2,000 ka damaged carton return hai."* → verifies `cash_received == 12000`, `return_amount == 2000`, `return_type == "damaged_goods"`.
     - **Scenario C2 (Mixed-Language Combined Transaction — Tanglish + 10 dB Noise):** *"Sri Murugan Supermarket la irundhu 8,000 cash vandhuchu, 1,500 damaged carton return irukku."* → verifies `KV-RET-002`, `cash_received == 8000`, `return_amount == 1500`, `return_type == "damaged_goods"`.
     - **Scenario D (Ambiguous Speech Under Noise):** *"Bhaiya unse thoda cash mila tha, exact amount yaad nahi."* → verifies agent does **NOT** hallucinate amounts into `draft_or_update_transaction`, and asks for clarification!
   - Outputs an honest, reproducible report (`docs/VOICE_EVALUATION_REPORT.md` + `docs/voice_benchmark_latest.json`) with real measured accuracy, latencies, token usage, SNR, and explicitly documented limitations & failure cases (zero manufactured metrics).

---

## 2. Expected Behaviour

- `AudioSignalMonitor` classifies clean speech vs moderate shop noise vs high traffic noise accurately and flags `low_snr_warning` when SNR drops below 6 dB.
- `mix_pcm_at_snr(clean_pcm, noise_pcm, target_snr_db=10.0)` produces reproducible noisy 16 kHz PCM within ±0.5 dB of target SNR.
- `GeminiLiveBridge` applies the selected `vad_profile` (`field_noisy` by default), emits `audio_quality` telemetry frames periodically as PCM streams in, and logs structured `barge_in_events` whenever interruption occurs.
- Running `backend/scripts/run_voice_benchmark.py` executes real noisy audio streams live against Vertex AI `gemini-live-2.5-flash-native-audio` + live Odoo 19.0 and produces `docs/VOICE_EVALUATION_REPORT.md` + `docs/voice_benchmark_latest.json` reflecting exact measured outcomes.

---

## 3. Architectural & Component Changes

### Backend
- `.env.example` & `backend/app/core/config.py` — Add `GEMINI_DEFAULT_VAD_PROFILE=field_noisy`.
- `backend/app/agent/audio_resilience.py` — `VADProfile` presets (`quiet`, `field_noisy`, `high_traffic`), `AudioSignalMonitor` (RMS dBFS, rolling noise floor, SNR, clipping, environment classification), `generate_field_noise_pcm()`, `mix_pcm_at_snr()`, `resample_pcm_24k_to_16k()`, and `VOICE_DEMO_SCENARIOS` definitions.
- `backend/app/agent/gemini_client.py` — Wire `VADProfile` (`StartSensitivity`, `EndSensitivity`, `prefix_padding_ms`, `silence_duration_ms`) into `build_live_connect_config()`.
- `backend/app/agent/live_bridge.py` — Integrate `AudioSignalMonitor` on incoming PCM, emit `audio_quality` telemetry frames, record structured `barge_in_events` in session metadata, accept `vad_profile`.
- `backend/app/api/v1/voice_ws.py` — Support `?vad_profile=` on `WS /ws/v1/agent/sessions/{id}`, add `GET /api/v1/agent/voice/scenarios` and `GET /api/v1/agent/voice/benchmark`.
- `backend/scripts/run_voice_benchmark.py` — Repeatable live noisy Hinglish/Tanglish barge-in evaluation harness generating `docs/VOICE_EVALUATION_REPORT.md` & `docs/voice_benchmark_latest.json`.
- `backend/tests/test_f09_noisy_barge_in.py` — Automated unit & integration tests for VAD profiles, SNR mixer accuracy, `AudioSignalMonitor` diagnostics, barge-in event recording, and scenarios/benchmark APIs.

### Documentation / Artifacts
- `docs/VOICE_EVALUATION_REPORT.md` & `docs/voice_benchmark_latest.json` — Real measured benchmark results generated by `run_voice_benchmark.py`.

---

## 4. Detailed Implementation Plan

1. Add `gemini_default_vad_profile` to `config.py` and `.env.example`.
2. Implement `backend/app/agent/audio_resilience.py` (VAD profiles, `AudioSignalMonitor`, deterministic van/shop/traffic noise generator & SNR mixer, 24 kHz → 16 kHz PCM resampler, and `VOICE_DEMO_SCENARIOS`).
3. Update `gemini_client.py`, `live_bridge.py`, and `voice_ws.py` to support VAD profiles, real-time `audio_quality` telemetry, structured `barge_in_events`, and `/api/v1/agent/voice/{scenarios,benchmark}`.
4. Implement `backend/scripts/run_voice_benchmark.py` (synthesizes real spoken Hinglish/Tanglish 16 kHz `.wav` fixtures once via Vertex AI native audio, caches them in `data/voice_fixtures/`, mixes controlled market/van noise at exact 10 dB SNR, streams noisy PCM live into `GeminiLiveBridge` for Scenarios A, B, C1, C2, and D, and writes honest measured reports).
5. Write and execute `backend/tests/test_f09_noisy_barge_in.py` + full `F01`–`F09` regression suite.
6. Execute `backend/scripts/run_voice_benchmark.py` LIVE against Vertex AI `khaatavoice-prod` + live Odoo 19.0 and verify the generated `docs/VOICE_EVALUATION_REPORT.md`.

---

## 5. Acceptance Criteria

- [x] Three configurable VAD profiles (`quiet`, `field_noisy`, `high_traffic`) map cleanly to official `google-genai` `StartSensitivity` / `EndSensitivity` / `prefix_padding_ms` / `silence_duration_ms`.
- [x] `AudioSignalMonitor` accurately computes RMS dBFS, noise floor, SNR dB, clipping, and environment level on 16 kHz PCM streams and emits `audio_quality` WebSocket frames.
- [x] `mix_pcm_at_snr` produces controlled noisy PCM within ±0.5 dB of target SNR.
- [x] Real-time barge-in records structured `barge_in_events` on `AgentSession`, flushes playback via `interrupted`, updates transaction version, and invalidates prior confirmations.
- [x] `GET /api/v1/agent/voice/scenarios` and `GET /api/v1/agent/voice/benchmark` work with authentication and never fabricate metrics.
- [x] Live noisy voice benchmark (`run_voice_benchmark.py`) runs real noisy Hinglish & Tanglish PCM audio against Vertex AI `gemini-live-2.5-flash-native-audio` + live Odoo 19.0 for Scenarios A, B (mid-sentence barge-in), C1, C2, and D, producing honest measured results and documented limitations in `docs/VOICE_EVALUATION_REPORT.md`.
- [x] All `F01`–`F09` automated tests pass with zero regressions.

---

## 6. Testing Plan & Verification Strategy

- **Unit & API tests (`backend/tests/test_f09_noisy_barge_in.py`):**
  - VAD profile presets & `build_live_connect_config(vad_profile=...)` validation.
  - `AudioSignalMonitor` tests on silence, clean speech, noisy speech (`low_snr_warning`), and clipped audio.
  - `mix_pcm_at_snr` precision check at 15 dB, 10 dB, and 5 dB SNR + 24 kHz → 16 kHz resampling verification.
  - `GeminiLiveBridge` audio-quality telemetry emission and structured `barge_in_events` persistence during interruption.
  - `GET /api/v1/agent/voice/scenarios` & `GET /api/v1/agent/voice/benchmark` endpoint tests.
- **Live Voice Benchmark (`backend/scripts/run_voice_benchmark.py`):**
  - End-to-end live Vertex AI + Odoo 19.0 benchmark across Scenarios A, B, C1, C2, and D under 10 dB van/shop noise.
- **Regression tests:** Re-run `F01`–`F08`.

---

## 7. Post-Implementation Record

- **Implemented Date:** 2026-12-05
- **Files Created / Modified:**
  - `.env.example`, `backend/app/core/config.py` — Added `GEMINI_DEFAULT_VAD_PROFILE=field_noisy`.
  - `backend/app/agent/audio_resilience.py` — Implemented `VAD_PROFILES` (`quiet`, `field_noisy`, `high_traffic`), `AudioSignalMonitor`, deterministic field noise generator (`generate_field_noise_pcm`), exact SNR mixer (`mix_pcm_at_snr`), 24 kHz → 16 kHz resampler (`resample_pcm_linear`), and canonical `VOICE_DEMO_SCENARIOS`.
  - `backend/app/agent/gemini_client.py` — Wired `VADProfile` into `build_live_connect_config()`.
  - `backend/app/agent/prompts.py` & `backend/app/agent/tool_schemas.py` — Required `retailer_id` in Gemini's `draft_or_update_transaction` function declaration and hardened `get_retailer_ledger` → `draft_or_update_transaction` sequencing (resolved observed noisy Hinglish omission).
  - `backend/app/agent/live_bridge.py` — Integrated `AudioSignalMonitor` real-time `audio_quality` WebSocket telemetry and persisted structured `barge_in_events` on `AgentSession`.
  - `backend/app/api/v1/voice_ws.py` — Added `?vad_profile=` query parameter on `WS /ws/v1/agent/sessions/{id}`, plus `GET /api/v1/agent/voice/scenarios` and `GET /api/v1/agent/voice/benchmark`.
  - `backend/scripts/run_voice_benchmark.py` — Repeatable live noisy Hinglish/Tanglish & mid-sentence barge-in harness writing `docs/voice_benchmark_latest.json` and `docs/VOICE_EVALUATION_REPORT.md`.
  - `backend/tests/test_f09_noisy_barge_in.py` — 5 automated tests covering VAD presets, SNR precision, signal diagnostics, barge-in telemetry persistence, and voice REST metadata endpoints.
- **Empirical Acoustic Engineering Finding During Benchmarking:**
  - Initial live runs with `END_SENSITIVITY_LOW` timed out on continuous 10 dB SNR noise after mid-sentence barge-in because `END_SENSITIVITY_LOW` waits for near-studio silence that never occurs in a noisy shop/van. Tuning `field_noisy` and `high_traffic` to pair `START_SENSITIVITY_LOW` (rejects background chatter/horn false starts) with `END_SENSITIVITY_HIGH` (endpoints reliably once foreground speech returns to ambient shop/van noise floor) increased live benchmark accuracy from **3/5 (60%)** to **5/5 (100%)**.
- **Automated Verification Results:**
  - `pytest backend\tests -v`: **49 passed, 0 failed** (`5` new `F09` tests + `44` `F01`–`F08` regression tests).
  - Live Vertex AI (`gemini-live-2.5-flash-native-audio`, `khaatavoice-prod` / `us-central1`, keyless ADC) + Live Odoo 19.0 benchmark (`docs/VOICE_EVALUATION_REPORT.md`): **5 / 5 passed (100.0%)**:
    - Scenario A (Noisy Hinglish Cash, 9.95 dB SNR): PASS (`KV-RET-001`, ₹5,000, `v1`, `13.67s`, `2,862` tokens)
    - Scenario B (Real-Time Mid-Sentence Barge-In Correction, 10.0 dB SNR): PASS (interrupted T1 playback on ₹10,000, updated draft to ₹12,000 `v2`, spoke updated read-back, `21.38s`, `3,769` tokens)
    - Scenario C1 (Mixed Hinglish Cash + Damaged Return, 9.94 dB SNR): PASS (`KV-RET-001`, ₹12,000 cash + ₹2,000 `damaged_goods`, `v1`, `15.14s`, `3,040` tokens)
    - Scenario C2 (Mixed Tanglish Cash + Damaged Return, 10.01 dB SNR): PASS (`KV-RET-002`, ₹8,000 cash + ₹1,500 `damaged_goods`, `v1`, `16.61s`, `2,677` tokens)
    - Scenario D (Ambiguous Noisy Utterance, 8.14 dB SNR): PASS (zero fabricated drafts; agent asked concise clarification, `9.76s`, `1,363` tokens)

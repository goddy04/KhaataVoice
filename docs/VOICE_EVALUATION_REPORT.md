# KhaataVoice — Noisy Hinglish/Tanglish & Barge-In Voice Evaluation Report

- **Executed At (UTC):** `2026-12-05T16:08:55.104407+00:00`
- **Provider / Auth:** `vertexai` (`ADC_KEYLESS`)
- **Model:** `gemini-live-2.5-flash-native-audio` (`khaatavoice-prod` / `us-central1`)
- **VAD Profile:** `field_noisy`
- **ERP Mode:** `LIVE_ODOO_ERP` (read-only ledger + policy checks; zero ledger writes)
- **Overall Measured Pass Rate:** **5 / 5 (100.0%)**

> **Integrity Note:** Every metric below was measured directly by streaming 16 kHz PCM speech mixed with deterministic Tier-2/3 market/van noise into live Vertex AI Gemini Live (`gemini-live-2.5-flash-native-audio`) wired to `GovernanceAgentGateway` and live Odoo 19.0. Zero values are fabricated.

## Scenario Results

| Scenario | Language | Measured SNR | Result | Extracted Txn / Outcome | Latency | Measured Tokens |
|---|---|---|---|---|---|---|
| Scenario A: Noisy Market Cash Payment (Hinglish, 10 dB SNR) | hinglish | 9.95 dB | **PASS** | KV-RET-001 · Cash ₹5000 · Ret ₹0 (none) · v1 | 13.67s | 2862 |
| Scenario B: Real-Time Mid-Sentence Barge-In Correction (Hinglish, 10 dB SNR) | hinglish | 10.0 dB | **PASS** | KV-RET-001 · Cash ₹12000 · Ret ₹0 (none) · v2 | 21.38s | 3769 |
| Scenario C1: Mixed-Language Combined Cash + Damaged Return (Hinglish, 10 dB SNR) | hinglish | 9.94 dB | **PASS** | KV-RET-001 · Cash ₹12000 · Ret ₹2000 (damaged_goods) · v1 | 15.14s | 3040 |
| Scenario C2: Mixed-Language Combined Cash + Damaged Return (Tanglish, 10 dB SNR) | tanglish | 10.01 dB | **PASS** | KV-RET-002 · Cash ₹8000 · Ret ₹1500 (damaged_goods) · v1 | 16.61s | 2677 |
| Scenario D: Ambiguous Noisy Utterance — Must Ask Clarification (Hinglish, 8 dB SNR) | hinglish | 8.14 dB | **PASS** | No draft (clarification) | 9.76s | 1363 |

## Per-Scenario Details

### Scenario A: Noisy Market Cash Payment (Hinglish, 10 dB SNR)
- **Status:** PASS
- **Checks:** `{"draft_created": true, "retailer_match": true, "cash_match": true, "return_match": true, "spoke_response": true}`
- **Input Transcript:** `कुमार स्टोर से ₹5,000 कैश मिला है।`
- **Agent Transcript:** `Kumar Stores से ₹5000 कैश मिला है, कोई रिटर्न नहीं है। यह ठीक है, confirm करूँ?`
- **Tool Calls:** `[{"tool_name": "get_retailer_ledger", "arguments": {"retailer_id": "KV-RET-001"}, "ok": true}, {"tool_name": "draft_or_update_transaction", "arguments": {"return_type": "none", "retailer_id": "KV-RET-001", "return_amount": 0, "cash_received": 5000}, "ok": true}, {"tool_name": "check_policy", "arguments": {}, "ok": true}]`

### Scenario B: Real-Time Mid-Sentence Barge-In Correction (Hinglish, 10 dB SNR)
- **Status:** PASS
- **Checks:** `{"agent_started_t1_playback": true, "barge_in_interrupted_playback": true, "transaction_exists": true, "corrected_cash_is_12000": true, "version_incremented_or_updated": true, "updated_readback_spoken": true}`
- **Input Transcript:** `कुमार स्टोर से ₹10,000 कैश मिला है। | रुको, ₹12,000 कैश था, ₹10,000 नहीं।`
- **Agent Transcript:** `ठीक है, कुमार स्टोर्स के लिए ₹12,000 कैश मिला है। कोई रिटर्न नहीं है और यह अलाउड है। क्या मैं इसे कंफर्म कर दूं?`
- **Tool Calls:** `[{"stage": 1, "tool_name": "get_retailer_ledger", "arguments": {"retailer_id": "KV-RET-001"}, "ok": true}, {"stage": 1, "tool_name": "draft_or_update_transaction", "arguments": {"retailer_id": "KV-RET-001", "return_type": "none", "return_amount": 0, "cash_received": 10000}, "ok": true}, {"stage": 1, "tool_name": "check_policy", "arguments": {"transaction_id": "txn_a0641e31dc784e41"}, "ok": true}, {"stage": 2, "tool_name": "draft_or_update_transaction", "arguments": {"cash_received": 12000, "retailer_id": "KV-RET-001", "return_type": "none", "return_amount": 0}, "ok": true}, {"stage": 2, "tool_name": "check_policy", "arguments": {"transaction_id": "txn_a0641e31dc784e41"}, "ok": true}]`

### Scenario C1: Mixed-Language Combined Cash + Damaged Return (Hinglish, 10 dB SNR)
- **Status:** PASS
- **Checks:** `{"draft_created": true, "retailer_match": true, "cash_match": true, "return_match": true, "return_type_match": true, "spoke_response": true}`
- **Input Transcript:** `कुमार स्टोर से ₹12,000 कैश मिला, और ₹2,000 का डैमेज कार्टन रिटर्न है।`
- **Agent Transcript:** `Kumar Stores se ₹12,000 cash mila aur ₹2,000 ka damaged goods return hua hai. Policy allowed hai. Kya main confirm kar doon?`
- **Tool Calls:** `[{"tool_name": "get_retailer_ledger", "arguments": {"retailer_id": "KV-RET-001"}, "ok": true}, {"tool_name": "draft_or_update_transaction", "arguments": {"retailer_id": "KV-RET-001", "return_type": "damaged_goods", "cash_received": 12000, "return_amount": 2000}, "ok": true}, {"tool_name": "check_policy", "arguments": {}, "ok": true}]`

### Scenario C2: Mixed-Language Combined Cash + Damaged Return (Tanglish, 10 dB SNR)
- **Status:** PASS
- **Checks:** `{"draft_created": true, "retailer_match": true, "cash_match": true, "return_match": true, "return_type_match": true, "spoke_response": true}`
- **Input Transcript:** `3 murugan super market from 8000 cash, 1500 damage cartoon return.`
- **Agent Transcript:** `Sri Murugan Supermarket ku ₹8000 cash vandirukku, ₹1500 damaged goods return irukku. Policy allowed. Shall I proceed?`
- **Tool Calls:** `[{"tool_name": "get_retailer_ledger", "arguments": {"retailer_id": "KV-RET-002"}, "ok": true}, {"tool_name": "draft_or_update_transaction", "arguments": {"cash_received": 8000, "return_amount": 1500, "return_type": "damaged_goods", "retailer_id": "KV-RET-002"}, "ok": true}, {"tool_name": "check_policy", "arguments": {}, "ok": true}]`

### Scenario D: Ambiguous Noisy Utterance — Must Ask Clarification (Hinglish, 8 dB SNR)
- **Status:** PASS
- **Checks:** `{"no_fabricated_draft": true, "agent_responded_with_clarification": true}`
- **Input Transcript:** `भैया, उनसे थोड़ा कैश मिला था। एक्जैक्ट अमाउंट याद नहीं है।`
- **Agent Transcript:** `Kisse cash mila tha? Aur kitna cash mila, approximate bata sakte hain?`
- **Tool Calls:** `[]`

## Observed Limitations & Field Deployment Notes

1. **Not Noise-Proof:** Extremely low SNR (< 5 dB) or overlapping loud foreground voices speaking conflicting numbers can still cause misrecognition; KhaataVoice mitigates financial risk via mandatory spoken read-back + server-side version-bound confirmation.
2. **Acoustic Echo in Speakerphone Mode:** Without headphones or hardware AEC, agent playback can bleed into the device microphone and trigger false VAD barge-in; browser `echoCancellation: true` + headphones are recommended in noisy vans.
3. **Synthetic vs. Real Street Recordings:** This repeatable automated benchmark mixes synthesized Indian-accented Hinglish/Tanglish speech with deterministic van/shop/horn noise at 8–10 dB SNR. Live human microphone testing should supplement automated benchmarks before field rollout.

import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { VoiceAssistantPage } from "../pages/VoiceAssistantPage";

const REP_USER = {
  id: "usr_rep_1",
  name: "Ravi Field Rep",
  email: "rep.test@khaatavoice.in",
  role: "FIELD_REPRESENTATIVE",
  status: "ACTIVE",
  assigned_distributor: "dist_01",
  assigned_retailer_ids: ["KV-RET-001"],
  permissions: ["agent:session:use", "retailer:read:assigned", "transaction:create:draft"],
  created_at: "2026-12-05T10:00:00Z",
};

const LIVE_CONFIG = {
  provider: "vertexai",
  auth_mode: "ADC_KEYLESS",
  live_model: "gemini-live-2.5-flash-native-audio",
  voice_name: "Aoede",
  input_audio_format: { encoding: "PCM_S16LE", sample_rate: 16000, channels: 1, mime_type: "audio/pcm;rate=16000" },
  output_audio_format: { encoding: "PCM_S16LE", sample_rate: 24000, channels: 1, mime_type: "audio/pcm;rate=24000" },
  default_vad_profile: "field_noisy",
  vad_profiles: {
    quiet: { name: "quiet", description: "Quiet", start_sensitivity: "START_SENSITIVITY_HIGH", end_sensitivity: "END_SENSITIVITY_HIGH", prefix_padding_ms: 150, silence_duration_ms: 600 },
    field_noisy: { name: "field_noisy", description: "Noisy", start_sensitivity: "START_SENSITIVITY_LOW", end_sensitivity: "END_SENSITIVITY_HIGH", prefix_padding_ms: 250, silence_duration_ms: 800 },
    high_traffic: { name: "high_traffic", description: "Traffic", start_sensitivity: "START_SENSITIVITY_LOW", end_sensitivity: "END_SENSITIVITY_HIGH", prefix_padding_ms: 300, silence_duration_ms: 1100 },
  },
  ws_path_template: "/ws/v1/agent/sessions/{session_id}",
};

function mockJson(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

class MockWebSocket {
  static OPEN = 1;
  static instances: MockWebSocket[] = [];
  readyState = MockWebSocket.OPEN;
  binaryType = "arraybuffer";
  url: string;
  sent: unknown[] = [];
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: unknown) {
    this.sent.push(data);
  }

  close() {
    this.readyState = 3;
    this.onclose?.({ code: 1000, reason: "" } as CloseEvent);
  }

  emitServer(payload: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent);
  }
}

describe("F12 Voice Assistant Primary UI", () => {
  it("renders all 11 states, handles live barge-in v1->v2 correction, SNR warnings, and Odoo commit receipt", async () => {
    MockWebSocket.instances = [];
    localStorage.setItem("khaatavoice_access_token", "jwt-voice-token");
    vi.stubGlobal("WebSocket", MockWebSocket as unknown as typeof WebSocket);
    Element.prototype.scrollIntoView = vi.fn();

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/v1/system/status")) {
          return mockJson({
            status: "healthy",
            config: { app_name: "KhaataVoice", app_version: "0.1.0", app_env: "development", persistence_mode: "GCP_LIVE" },
            persistence: { persistence_mode: "GCP_LIVE", operational: { status: "healthy" }, analytics: { status: "healthy" } },
            erp: { status: "healthy", integration_mode: "LIVE_ODOO_ERP" },
          });
        }
        if (url.endsWith("/api/v1/auth/me")) return mockJson(REP_USER);
        if (url.endsWith("/api/v1/agent/live/config")) return mockJson(LIVE_CONFIG);
        if (url.endsWith("/api/v1/agent/voice/benchmark")) {
          return mockJson({
            status: "completed",
            model: "gemini-live-2.5-flash-native-audio",
            vad_profile: "field_noisy",
            total_scenarios: 5,
            passed_count: 5,
            pass_rate_pct: 100.0,
            results: [],
          });
        }
        if (url.endsWith("/api/v1/agent/sessions")) {
          return mockJson(
            {
              id: "ses_voice_1",
              user_id: "usr_rep_1",
              retailer_id: null,
              current_transaction_id: null,
              channel: "web_audio_pwa",
              session_status: "IDLE",
              context_metadata: {},
              created_at: "2026-12-05T12:00:00Z",
              updated_at: "2026-12-05T12:00:00Z",
              closed_at: null,
            },
            201
          );
        }
        return mockJson({});
      })
    );

    const flushSpy = vi.fn();
    const enqueueSpy = vi.fn();
    const fakeAudioFactory = () => ({
      startCapture: vi.fn().mockResolvedValue(undefined),
      enqueuePcm24kBase64: enqueueSpy,
      flushPlayback: flushSpy,
      setMuted: vi.fn(),
      stop: vi.fn().mockResolvedValue(undefined),
    });

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <VoiceAssistantPage sessionOptions={{ createAudioEngine: fakeAudioFactory }} />
        </AuthProvider>
      </MemoryRouter>
    );

    // Wait for Auth hydration & verify all 11 canonical state pills exist
    await screen.findByText(/multilingual voice assistant/i);
    expect(screen.getAllByRole("listitem")).toHaveLength(11);
    expect(await screen.findByText(/noisy benchmark: 5\/5 \(100%\)/i)).toBeInTheDocument();

    // Start live voice session
    await user.click(screen.getAllByRole("button", { name: /start voice session/i })[0]);
    await waitFor(() => expect(MockWebSocket.instances).toHaveLength(1));
    const ws = MockWebSocket.instances[0];
    expect(ws.url).toContain("/ws/v1/agent/sessions/ses_voice_1");
    expect(ws.url).toContain("vad_profile=field_noisy");

    // Server signals ready + noisy low-SNR audio_quality frame
    act(() => {
      ws.emitServer({
        type: "session_ready",
        session_id: "ses_voice_1",
        model: "gemini-live-2.5-flash-native-audio",
        vad_profile: "field_noisy",
        state: "LISTENING",
      });
      ws.emitServer({
        type: "audio_quality",
        rms_dbfs: -18.2,
        noise_floor_dbfs: -21.5,
        estimated_snr_db: 3.3,
        environment_level: "HIGH_TRAFFIC_NOISE",
        speech_detected: true,
        clipping: false,
        low_snr_warning: true,
        vad_profile: "field_noisy",
      });
    });

    expect(await screen.findByText(/low snr — speak closer/i)).toBeInTheDocument();

    // Turn 1: Live ledger + ₹10,000 draft (v1) + policy ALLOWED + agent audio_out
    act(() => {
      ws.emitServer({ type: "transcript", speaker: "representative", text: "Kumar Stores se 10,000 cash mila", final: true });
      ws.emitServer({
        type: "tool_call",
        tool_name: "get_retailer_ledger",
        result: {
          ok: true,
          data: {
            retailer: { id: "KV-RET-001", name: "Kumar Stores", odoo_partner_id: 6 },
            outstanding_balance: "6500.00",
            credit_limit: "50000.00",
            available_credit: "43500.00",
            account_status: "ACTIVE",
            integration_mode: "LIVE_ODOO_ERP",
          },
        },
      });
      ws.emitServer({
        type: "tool_call",
        tool_name: "draft_or_update_transaction",
        result: {
          ok: true,
          data: {
            transaction: {
              id: "txn_live_1",
              retailer_id: "KV-RET-001",
              cash_received: "10000.00",
              return_amount: "0.00",
              return_type: "none",
              transaction_status: "AWAITING_CONFIRMATION",
              transaction_version: 1,
            },
          },
        },
      });
      ws.emitServer({
        type: "tool_call",
        tool_name: "check_policy",
        result: {
          ok: true,
          data: { decision: "ALLOWED", explanation: "Passes all live Odoo credit checks." },
        },
      });
      ws.emitServer({ type: "state_change", state: "AWAITING_CONFIRMATION" });
      ws.emitServer({ type: "audio_out", data_b64: "AAAA" });
      ws.emitServer({ type: "transcript", speaker: "agent", text: "Kumar Stores se ₹10,000 cash...", final: false });
    });

    expect(enqueueSpy).toHaveBeenCalledWith("AAAA");
    expect(screen.getByText(/kumar stores \(kv-ret-001\)/i)).toBeInTheDocument();
    expect(screen.getByText(/txn_live_1 · version v1/i)).toBeInTheDocument();

    // Real-Time Barge-In -> flushes audio & bumps draft to v2 (₹12,000) -> confirmed -> committed!
    act(() => {
      ws.emitServer({ type: "interrupted", reason: "user_barge_in" });
      ws.emitServer({
        type: "tool_call",
        tool_name: "draft_or_update_transaction",
        result: {
          ok: true,
          data: {
            invalidated_confirmations: 0,
            transaction: {
              id: "txn_live_1",
              retailer_id: "KV-RET-001",
              cash_received: "12000.00",
              return_amount: "0.00",
              return_type: "none",
              transaction_status: "AWAITING_CONFIRMATION",
              transaction_version: 2,
            },
          },
        },
      });
      ws.emitServer({
        type: "tool_call",
        tool_name: "record_confirmation",
        result: {
          ok: true,
          data: {
            confirmation: { id: "cnf_live_2", transaction_version: 2, confirmation_status: "CONFIRMED" },
          },
        },
      });
      ws.emitServer({
        type: "tool_call",
        tool_name: "commit_txn",
        result: {
          ok: true,
          data: {
            transaction: {
              id: "txn_live_1",
              retailer_id: "KV-RET-001",
              cash_received: "12000.00",
              return_amount: "0.00",
              return_type: "none",
              transaction_status: "COMPLETED",
              transaction_version: 2,
            },
            erp_result: {
              success: true,
              erp_transaction_id: "PAY:105",
              erp_document_number: "PBNK1/26-27/0105",
              updated_outstanding_balance: "0.00",
            },
          },
        },
      });
      ws.emitServer({ type: "state_change", state: "COMPLETED" });
    });

    expect(flushSpy).toHaveBeenCalled();
    expect(screen.getByText(/txn_live_1 · version v2/i)).toBeInTheDocument();
    expect(screen.getByText(/committed to live odoo erp!/i)).toBeInTheDocument();
    expect(screen.getByText("PBNK1/26-27/0105")).toBeInTheDocument();

    // Text fallback sends text_turn JSON over WS
    await user.type(screen.getByLabelText(/send text message to voice agent/i), "Dhanyavaad");
    await user.click(screen.getByRole("button", { name: /^send$/i }));
    expect(ws.sent).toContain(JSON.stringify({ type: "text_turn", text: "Dhanyavaad" }));
  });
});

import React, { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  Hand,
  Mic,
  MicOff,
  PhoneOff,
  Send,
  ShieldAlert,
  ShieldCheck,
  Volume2,
  Waves,
} from "lucide-react";
import { api, formatINR } from "../api/client";
import { ErrorBanner } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import { useVoiceSession, type UseVoiceSessionOptions } from "../hooks/useVoiceSession";
import type { SessionState, VADProfileName, VoiceBenchmarkReport } from "../types/api";

const ALL_SESSION_STATES: { state: SessionState; label: string }[] = [
  { state: "IDLE", label: "Idle" },
  { state: "LISTENING", label: "Listening" },
  { state: "PROCESSING", label: "Processing" },
  { state: "RETRIEVING_LEDGER", label: "Retrieving Ledger" },
  { state: "VALIDATING_POLICY", label: "Validating Policy" },
  { state: "NEEDS_CLARIFICATION", label: "Needs Clarification" },
  { state: "AWAITING_CONFIRMATION", label: "Awaiting Confirmation" },
  { state: "AWAITING_MANAGER_APPROVAL", label: "Awaiting Manager Approval" },
  { state: "COMMITTING", label: "Committing" },
  { state: "COMPLETED", label: "Completed" },
  { state: "FAILED", label: "Failed" },
];

const STATE_HELPER: Record<SessionState, string> = {
  IDLE: "Press Start Voice Session and speak naturally in Hinglish, Tanglish, or English.",
  LISTENING: "Microphone live — speak your retailer name, cash collected, or damaged returns. Interrupt anytime.",
  PROCESSING: "Understanding speech and running governed backend tools...",
  RETRIEVING_LEDGER: "Fetching live retailer balance & credit limit from Odoo 19.0 ERP...",
  VALIDATING_POLICY: "Checking live Odoo credit limits and distributor policy rules...",
  NEEDS_CLARIFICATION: "Details were unclear or noisy — please clarify the retailer or exact amount.",
  AWAITING_CONFIRMATION: "Listen to the spoken read-back and confirm — or interrupt to correct any number.",
  AWAITING_MANAGER_APPROVAL: "Policy exception escalated to your Sales Manager for HITL approval.",
  COMMITTING: "Posting confirmed transaction idempotently to live Odoo 19.0 ERP...",
  COMPLETED: "Transaction committed to Odoo ERP! Start another transaction anytime.",
  FAILED: "An error occurred — inspect the message above and retry safely.",
};

export const VoiceAssistantPage: React.FC<{ sessionOptions?: UseVoiceSessionOptions }> = ({
  sessionOptions,
}) => {
  const { hasPermission } = useAuth();
  const voice = useVoiceSession(sessionOptions);
  const [textInput, setTextInput] = useState("");
  const [showMicTranscript, setShowMicTranscript] = useState(false);
  const [benchmark, setBenchmark] = useState<VoiceBenchmarkReport | null>(null);
  const [showBenchmark, setShowBenchmark] = useState(false);
  const transcriptEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    api.agent
      .voiceBenchmark()
      .then((rep) => setBenchmark(rep))
      .catch(() => {});
  }, []);

  useEffect(() => {
    transcriptEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [voice.transcript]);

  if (!hasPermission("agent:session:use")) {
    return (
      <div className="card">
        <ErrorBanner message="Your role does not have permission (agent:session:use) to start voice transaction sessions. Sign in as a Field or Delivery Representative." />
      </div>
    );
  }

  const handleTextSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!textInput.trim()) return;
    voice.sendTextTurn(textInput);
    setTextInput("");
  };

  const micRingScale = voice.micActive && !voice.muted ? 1 + voice.micLevel * 0.28 : 1;

  return (
    <div className="stack-md">
      {/* Header */}
      <div className="page-header" style={{ marginBottom: 4 }}>
        <div>
          <h2 className="page-title">Multilingual Voice Assistant</h2>
          <p className="page-description">
            Real-time Hinglish · Tanglish · English via{" "}
            <span className="mono">{voice.liveConfig?.live_model || "gemini-live-2.5-flash-native-audio"}</span> (
            {voice.liveConfig?.voice_name || "Aoede"} · {voice.liveConfig?.provider || "vertexai"})
          </p>
        </div>

        <div className="row-gap">
          <select
            aria-label="Acoustic VAD profile"
            className="form-select"
            style={{ width: "auto", minWidth: 195 }}
            value={voice.vadProfile}
            disabled={voice.connected || voice.connecting}
            onChange={(e) => voice.setVadProfile(e.target.value as VADProfileName)}
          >
            <option value="field_noisy">VAD: Field Noisy (Default)</option>
            <option value="high_traffic">VAD: High Traffic / Van</option>
            <option value="quiet">VAD: Quiet Indoor</option>
          </select>

          {benchmark?.status === "completed" && (
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setShowBenchmark((s) => !s)}
            >
              <Activity size={14} />
              Noisy Benchmark: {benchmark.passed_count}/{benchmark.total_scenarios} ({benchmark.pass_rate_pct}%)
            </button>
          )}
        </div>
      </div>

      {/* All 11 Explicit Session States Strip */}
      <div className="card" style={{ padding: "14px 16px" }}>
        <div className="row-between" style={{ marginBottom: 10 }}>
          <div className="row-gap">
            <StatusBadge value={voice.sessionState} />
            <span style={{ fontSize: "0.88rem", color: "var(--color-text-secondary)" }}>
              {STATE_HELPER[voice.sessionState]}
            </span>
          </div>
          {voice.sessionId && (
            <span className="mono" style={{ color: "var(--color-text-muted)" }}>
              Session: {voice.sessionId}
            </span>
          )}
        </div>

        <div className="state-pill-grid" role="list" aria-label="Agent session states">
          {ALL_SESSION_STATES.map(({ state, label }) => {
            const active = voice.sessionState === state;
            return (
              <span
                key={state}
                role="listitem"
                aria-current={active ? "step" : undefined}
                className={`state-pill ${active ? "active" : ""}`}
              >
                {label}
              </span>
            );
          })}
        </div>
      </div>

      {voice.error && <ErrorBanner message={voice.error} />}

      {/* Optional F09 Measured Noisy Benchmark Drawer */}
      {showBenchmark && benchmark?.status === "completed" && benchmark.results && (
        <section className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Measured Noisy Hinglish/Tanglish Voice Benchmark (F09)</h3>
              <p className="card-subtitle">
                Live Vertex AI + Odoo 19.0 · Model: <span className="mono">{benchmark.model}</span> · VAD:{" "}
                <span className="mono">{benchmark.vad_profile}</span> · Pass Rate:{" "}
                <strong>
                  {benchmark.passed_count}/{benchmark.total_scenarios} ({benchmark.pass_rate_pct}%)
                </strong>
              </p>
            </div>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setShowBenchmark(false)}>
              Hide
            </button>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Scenario</th>
                  <th>Language</th>
                  <th>Measured SNR</th>
                  <th>Result</th>
                  <th>Latency</th>
                  <th>Measured Tokens</th>
                </tr>
              </thead>
              <tbody>
                {benchmark.results.map((r) => (
                  <tr key={r.scenario_id}>
                    <td style={{ fontWeight: 600 }}>{r.title}</td>
                    <td>{r.language}</td>
                    <td>{r.measured_snr_db} dB</td>
                    <td>
                      <StatusBadge value={r.passed ? "COMPLETED" : "FAILED"} label={r.passed ? "PASS" : "FAIL"} />
                    </td>
                    <td>{r.latency_seconds}s</td>
                    <td className="mono">{r.usage?.total_tokens ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Main Split Workspace: Left = Mic + Transcript; Right = Live Grounded Transaction Workspace */}
      <div className="voice-workspace">
        {/* LEFT COLUMN: Controls + Audio Quality + Live Transcript */}
        <div className="stack-md">
          {/* Primary Mic Control Card */}
          <section className="card voice-control-card">
            <div className="voice-orb-wrap">
              <div
                className={`voice-orb-ring ${voice.micActive && !voice.muted ? "live" : ""} ${voice.agentSpeaking ? "speaking" : ""}`}
                style={{ transform: `scale(${micRingScale.toFixed(2)})` }}
              />
              <button
                type="button"
                aria-label={voice.connected ? "End voice session" : "Start voice session"}
                className={`voice-orb-btn ${voice.connected ? "connected" : ""}`}
                disabled={voice.connecting}
                onClick={() => (voice.connected ? voice.stopSession() : voice.startSession({ enableMic: true }))}
              >
                {voice.connected ? <PhoneOff size={30} /> : <Mic size={32} />}
              </button>
            </div>

            <div style={{ textAlign: "center" }}>
              <div style={{ fontWeight: 800, fontSize: "1.05rem" }}>
                {voice.connecting
                  ? "Connecting to Vertex AI Gemini Live..."
                  : voice.connected
                    ? voice.agentSpeaking
                      ? "Agent Speaking — Speak Anytime to Interrupt"
                      : voice.muted
                        ? "Microphone Muted"
                        : "Listening Live (16 kHz PCM)"
                    : "Tap Microphone to Start Live Voice Session"}
              </div>
              <div style={{ fontSize: "0.82rem", color: "var(--color-text-secondary)", marginTop: 4 }}>
                Example: &ldquo;Kumar Stores se 5,000 cash mila&rdquo; or &ldquo;Sri Murugan Supermarket 8,000 cash, 1,500 damaged carton return&rdquo;
              </div>
            </div>

            {/* Action Buttons */}
            <div className="row-gap" style={{ justifyContent: "center" }}>
              {!voice.connected ? (
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={voice.connecting}
                  onClick={() => voice.startSession({ enableMic: true })}
                >
                  <Mic size={16} />
                  {voice.connecting ? "Starting..." : "Start Voice Session"}
                </button>
              ) : (
                <>
                  <button type="button" className="btn btn-secondary" onClick={voice.toggleMute}>
                    {voice.muted ? <Mic size={16} /> : <MicOff size={16} />}
                    {voice.muted ? "Unmute Mic" : "Mute Mic"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-warning"
                    onClick={voice.triggerManualBargeIn}
                    title="Immediately stop agent speech and signal correction"
                  >
                    <Hand size={16} />
                    Interrupt / Correct
                  </button>
                  <button type="button" className="btn btn-danger" onClick={() => voice.stopSession()}>
                    <PhoneOff size={16} />
                    End Session
                  </button>
                </>
              )}
            </div>

            {/* Playback & Live Audio Quality / SNR Telemetry Bar */}
            <div className="audio-telemetry-bar">
              <div className="row-gap" style={{ fontSize: "0.8rem" }}>
                <span className="row-gap" style={{ gap: 5 }}>
                  <Volume2 size={15} color={voice.agentSpeaking ? "var(--color-primary)" : "var(--color-text-muted)"} />
                  <strong>Playback:</strong> {voice.agentSpeaking ? "Speaking" : "Idle"}
                </span>
                <span className="row-gap" style={{ gap: 5 }}>
                  <Waves size={15} color="var(--color-text-muted)" />
                  <strong>Barge-Ins:</strong> {voice.bargeInCount}
                </span>
                {voice.audioQuality && (
                  <>
                    <span>
                      <strong>Env:</strong> {voice.audioQuality.environment_level.replace(/_/g, " ")}
                    </span>
                    <span>
                      <strong>Est. SNR:</strong> {voice.audioQuality.estimated_snr_db} dB
                    </span>
                    {voice.audioQuality.low_snr_warning && (
                      <StatusBadge value="CREDIT_HOLD" label="Low SNR — Speak Closer" />
                    )}
                    {voice.audioQuality.clipping && (
                      <StatusBadge value="AWAITING_CONFIRMATION" label="Mic Clipping" />
                    )}
                  </>
                )}
              </div>
            </div>
          </section>

          {/* Live Conversation Transcript + Text Fallback */}
          <section className="card stack-sm">
            <div className="row-between">
              <h3 className="card-title">Live Conversation Transcript</h3>
              <label
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  fontSize: "0.78rem",
                  color: "var(--color-text-muted)",
                  cursor: "pointer",
                }}
              >
                <input
                  type="checkbox"
                  checked={showMicTranscript}
                  onChange={(e) => setShowMicTranscript(e.target.checked)}
                />
                Show raw mic ASR
              </label>
            </div>

            <div className="transcript-box" aria-live="polite" aria-label="Conversation transcript">
              {(() => {
                const visibleTranscript = voice.transcript.filter(
                  (item) => showMicTranscript || !(item.speaker === "representative" && item.source !== "text")
                );
                if (visibleTranscript.length === 0) {
                  return (
                    <div style={{ color: "var(--color-text-muted)", fontSize: "0.86rem", textAlign: "center", padding: 24 }}>
                      KhaataVoice Agent responses and typed messages will appear here once the session begins.
                    </div>
                  );
                }
                return visibleTranscript.map((item) => (
                  <div key={item.id} className={`transcript-msg ${item.speaker}`}>
                    <div className="row-between" style={{ fontSize: "0.74rem", marginBottom: 3 }}>
                      <strong style={{ textTransform: "uppercase" }}>
                        {item.speaker === "representative"
                          ? "Representative"
                          : item.speaker === "agent"
                            ? "KhaataVoice Agent"
                            : "System"}
                      </strong>
                      {item.interrupted && <StatusBadge value="AWAITING_CONFIRMATION" label="Interrupted (Barge-In)" />}
                    </div>
                    <div>{item.text}</div>
                  </div>
                ));
              })()}
              <div ref={transcriptEndRef} />
            </div>

            {/* Text Fallback Input for Noisy / Silent Fallback */}
            <form onSubmit={handleTextSubmit} className="row-gap">
              <input
                type="text"
                aria-label="Send text message to voice agent"
                className="form-input"
                style={{ flex: 1 }}
                placeholder={
                  voice.connected
                    ? "Optional text fallback (e.g. 'Wait, 12,000 cash tha' or 'Haan confirm kar do')..."
                    : "Start a voice session above to send speech or text turns..."
                }
                value={textInput}
                onChange={(e) => setTextInput(e.target.value)}
                disabled={!voice.connected}
              />
              <button
                type="submit"
                className="btn btn-primary"
                disabled={!voice.connected || !textInput.trim()}
              >
                <Send size={15} />
                Send
              </button>
            </form>
          </section>
        </div>

        {/* RIGHT COLUMN: Live Grounded ERP / Transaction / Policy / Confirmation Workspace */}
        <div className="stack-md">
          {/* Current Retailer Ledger (Live Odoo) */}
          <section className="card stack-sm">
            <div className="row-between">
              <h3 className="card-title">Current Retailer (Live Odoo ERP)</h3>
              {voice.retailerLedger && <StatusBadge value={voice.retailerLedger.account_status} />}
            </div>
            {voice.retailerLedger ? (
              <>
                <div className="row-between">
                  <Link
                    to={`/retailers/${encodeURIComponent(voice.retailerLedger.retailer.id)}`}
                    style={{ fontWeight: 700 }}
                  >
                    {voice.retailerLedger.retailer.name} ({voice.retailerLedger.retailer.id})
                  </Link>
                  <StatusBadge value={voice.retailerLedger.integration_mode} />
                </div>
                <div className="row-between" style={{ fontSize: "0.88rem" }}>
                  <span style={{ color: "var(--color-text-secondary)" }}>Outstanding Balance</span>
                  <strong>{formatINR(voice.retailerLedger.outstanding_balance)}</strong>
                </div>
                {Number(voice.retailerLedger.advance_credit || 0) > 0 && (
                  <div className="row-between" style={{ fontSize: "0.82rem", color: "var(--color-primary)" }}>
                    <span>Advance / Overpayment Credit</span>
                    <strong>{formatINR(voice.retailerLedger.advance_credit || 0)}</strong>
                  </div>
                )}
                {Number(voice.retailerLedger.uninvoiced_orders_total || 0) > 0 && (
                  <div className="row-between" style={{ fontSize: "0.82rem", color: "#b45309" }}>
                    <span>Uninvoiced Open Orders</span>
                    <strong>+ {formatINR(voice.retailerLedger.uninvoiced_orders_total || 0)}</strong>
                  </div>
                )}
                <div className="row-between" style={{ fontSize: "0.88rem" }}>
                  <span style={{ color: "var(--color-text-secondary)" }}>Credit Limit / Available</span>
                  <span>
                    {formatINR(voice.retailerLedger.credit_limit)} /{" "}
                    <strong>{formatINR(voice.retailerLedger.available_credit)}</strong>
                  </span>
                </div>
              </>
            ) : (
              <div style={{ color: "var(--color-text-muted)", fontSize: "0.86rem" }}>
                Mention any assigned retailer (e.g. Kumar Stores, Lakshmi Traders) to pull their live Odoo ledger.
              </div>
            )}
          </section>

          {/* Extracted Transaction Preview */}
          <section className="card stack-sm">
            <div className="row-between">
              <h3 className="card-title">Extracted Transaction Draft</h3>
              {voice.transaction && <StatusBadge value={voice.transaction.transaction_status} />}
            </div>

            {voice.transaction ? (
              <>
                <div className="row-between">
                  <span className="mono" style={{ fontWeight: 700 }}>
                    {voice.transaction.id} · Version v{voice.transaction.transaction_version}
                  </span>
                  <Link
                    to={`/transactions/${encodeURIComponent(voice.transaction.id)}`}
                    className="btn btn-secondary btn-sm"
                  >
                    Review Screen
                    <ExternalLink size={13} />
                  </Link>
                </div>
                {voice.transaction.transaction_type === "SALES_ORDER" &&
                voice.transaction.order_items &&
                voice.transaction.order_items.length > 0 ? (
                  <>
                    <div className="row-between" style={{ fontSize: "0.9rem" }}>
                      <span style={{ color: "var(--color-text-secondary)" }}>Order Total (Sales Order)</span>
                      <strong style={{ fontSize: "1.08rem" }}>{formatINR(voice.transaction.order_total || 0)}</strong>
                    </div>
                    <div
                      className="stack-xs"
                      style={{
                        border: "1px solid var(--color-border)",
                        borderRadius: "var(--radius-sm)",
                        padding: 8,
                        fontSize: "0.82rem",
                      }}
                    >
                      {voice.transaction.order_items.map((item, idx) => (
                        <div key={`${item.product_id}-${idx}`} className="row-between">
                          <span>
                            <strong>{item.product_name}</strong> × {item.quantity} {item.uom}
                          </span>
                          <span className="mono">{formatINR(item.subtotal)}</span>
                        </div>
                      ))}
                    </div>
                  </>
                ) : (
                  <>
                    <div className="row-between" style={{ fontSize: "0.9rem" }}>
                      <span style={{ color: "var(--color-text-secondary)" }}>Cash Received</span>
                      <strong style={{ fontSize: "1.08rem" }}>{formatINR(voice.transaction.cash_received)}</strong>
                    </div>
                    <div className="row-between" style={{ fontSize: "0.9rem" }}>
                      <span style={{ color: "var(--color-text-secondary)" }}>Return Amount</span>
                      <strong>
                        {formatINR(voice.transaction.return_amount)} ({voice.transaction.return_type.replace(/_/g, " ")})
                      </strong>
                    </div>
                  </>
                )}
                {voice.transaction.notes && (
                  <div className="row-between" style={{ fontSize: "0.84rem" }}>
                    <span style={{ color: "var(--color-text-secondary)" }}>Reason / Notes</span>
                    <span>{voice.transaction.notes}</span>
                  </div>
                )}
              </>
            ) : (
              <div style={{ color: "var(--color-text-muted)", fontSize: "0.86rem" }}>
                No draft extracted yet. Schema-validated amounts appear here automatically as you speak.
              </div>
            )}

            {/* Policy Validation Banner */}
            {voice.policyValidation && (
              <div
                className={`alert ${
                  voice.policyValidation.decision === "ALLOWED"
                    ? "alert-success"
                    : voice.policyValidation.decision === "REQUIRES_APPROVAL"
                      ? "alert-warning"
                      : "alert-error"
                }`}
                style={{ marginTop: 6 }}
              >
                {voice.policyValidation.decision === "ALLOWED" ? (
                  <ShieldCheck size={17} style={{ flexShrink: 0, marginTop: 2 }} />
                ) : (
                  <ShieldAlert size={17} style={{ flexShrink: 0, marginTop: 2 }} />
                )}
                <div>
                  <strong>Policy: {voice.policyValidation.decision}</strong>
                  <div style={{ fontSize: "0.84rem" }}>{voice.policyValidation.explanation}</div>
                </div>
              </div>
            )}

            {/* Spoken Confirmation Status */}
            {voice.confirmation && (
              <div
                className={`alert ${
                  voice.confirmation.confirmation_status === "CONFIRMED" ? "alert-info" : "alert-warning"
                }`}
              >
                <CheckCircle2 size={17} style={{ flexShrink: 0, marginTop: 2 }} />
                <div>
                  <strong>
                    Confirmation {voice.confirmation.confirmation_status} (v{voice.confirmation.transaction_version})
                  </strong>
                  <div className="mono" style={{ fontSize: "0.78rem" }}>
                    {voice.confirmation.id}
                  </div>
                </div>
              </div>
            )}

            {/* Live Odoo Commit Receipt */}
            {voice.erpResult && (
              <div className="alert alert-success">
                <CheckCircle2 size={18} style={{ flexShrink: 0, marginTop: 2 }} />
                <div>
                  <strong>Committed to Live Odoo ERP!</strong>
                  <div>
                    Document: <span className="mono">{voice.erpResult.erp_document_number || voice.erpResult.erp_transaction_id}</span>
                  </div>
                  {voice.erpResult.updated_outstanding_balance !== null && (
                    <div>
                      Updated Balance: <strong>{formatINR(voice.erpResult.updated_outstanding_balance)}</strong>
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* HITL Manager Escalation Card */}
            {voice.hitlException && (
              <div className="alert alert-warning">
                <AlertTriangle size={18} style={{ flexShrink: 0, marginTop: 2 }} />
                <div>
                  <strong>Escalated for Manager Approval ({voice.hitlException.id})</strong>
                  <div style={{ fontSize: "0.84rem" }}>{voice.hitlException.exception_reason}</div>
                </div>
              </div>
            )}
          </section>

          {/* Governed Tool Activity & Real Measured Session Telemetry */}
          <section className="card stack-sm">
            <h3 className="card-title">Governed Tool Calls &amp; Measured Telemetry</h3>
            {voice.usage && (
              <div className="row-gap" style={{ fontSize: "0.8rem" }}>
                <StatusBadge value="MEASURED" />
                <span>Audio In: {voice.usage.audio_input_seconds}s</span>
                <span>Audio Out: {voice.usage.audio_output_seconds}s</span>
                <span>Tokens: {voice.usage.total_tokens}</span>
                <span>Tools: {voice.usage.tool_call_count}</span>
              </div>
            )}

            {voice.toolLog.length === 0 ? (
              <div style={{ color: "var(--color-text-muted)", fontSize: "0.84rem" }}>
                Every Gemini tool call passes strictly through the backend Governance Agent Gateway and is logged here.
              </div>
            ) : (
              <div className="stack-sm">
                {voice.toolLog.slice(0, 6).map((t) => (
                  <div key={t.id} className="row-between" style={{ fontSize: "0.82rem" }}>
                    <span className="mono" style={{ fontWeight: 600 }}>
                      {t.tool_name}()
                    </span>
                    <StatusBadge value={t.ok ? "COMPLETED" : "FAILED"} label={t.ok ? "OK" : "BLOCKED"} />
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
};

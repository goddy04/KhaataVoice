import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, buildVoiceWebSocketUrl } from "../api/client";
import { VoiceAudioEngine } from "../audio/voiceAudioEngine";
import type {
  AudioQualityFrame,
  ERPLedgerSnapshot,
  ERPPostingResult,
  HITLException,
  LiveUsageTelemetry,
  LiveVoiceConfig,
  PolicyValidationResult,
  SessionState,
  TransactionConfirmation,
  TransactionRecord,
  VADProfileName,
} from "../types/api";

export interface TranscriptEntry {
  id: string;
  speaker: "representative" | "agent" | "system";
  source?: "mic" | "text";
  text: string;
  final: boolean;
  interrupted?: boolean;
  timestamp: string;
}

export interface ToolLogEntry {
  id: string;
  tool_name: string;
  ok: boolean;
  error_message?: string | null;
  timestamp: string;
}

export interface UseVoiceSessionOptions {
  createAudioEngine?: (callbacks: {
    onPcmChunk: (pcm16k: ArrayBuffer) => void;
    onMicLevel: (level: number) => void;
    onPlaybackChange: (playing: boolean) => void;
  }) => Pick<VoiceAudioEngine, "startCapture" | "enqueuePcm24kBase64" | "flushPlayback" | "setMuted" | "stop">;
}

export function useVoiceSession(options: UseVoiceSessionOptions = {}) {
  const [liveConfig, setLiveConfig] = useState<LiveVoiceConfig | null>(null);
  const [vadProfile, setVadProfile] = useState<VADProfileName>("field_noisy");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [micActive, setMicActive] = useState(false);
  const [muted, setMuted] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [agentSpeaking, setAgentSpeaking] = useState(false);

  const [sessionState, setSessionState] = useState<SessionState>("IDLE");
  const [transcript, setTranscript] = useState<TranscriptEntry[]>([]);
  const [toolLog, setToolLog] = useState<ToolLogEntry[]>([]);
  const [audioQuality, setAudioQuality] = useState<AudioQualityFrame | null>(null);
  const [usage, setUsage] = useState<LiveUsageTelemetry | null>(null);
  const [bargeInCount, setBargeInCount] = useState(0);
  const [error, setError] = useState<string | null>(null);

  // Live structured panels populated strictly from governed backend tool responses
  const [retailerLedger, setRetailerLedger] = useState<ERPLedgerSnapshot | null>(null);
  const [transaction, setTransaction] = useState<TransactionRecord | null>(null);
  const [policyValidation, setPolicyValidation] = useState<PolicyValidationResult | null>(null);
  const [confirmation, setConfirmation] = useState<TransactionConfirmation | null>(null);
  const [erpResult, setErpResult] = useState<ERPPostingResult | null>(null);
  const [hitlException, setHitlException] = useState<HITLException | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const audioRef = useRef<ReturnType<NonNullable<UseVoiceSessionOptions["createAudioEngine"]>> | null>(null);
  const sessionIdRef = useRef<string | null>(null);
  const createEngineRef = useRef(options.createAudioEngine);
  createEngineRef.current = options.createAudioEngine;

  useEffect(() => {
    let active = true;
    api.agent
      .liveConfig()
      .then((cfg) => {
        if (!active) return;
        setLiveConfig(cfg);
        setVadProfile(cfg.default_vad_profile || "field_noisy");
      })
      .catch(() => {
        // Non-fatal; default VAD profile remains field_noisy
      });
    return () => {
      active = false;
    };
  }, []);

  const appendSystemNote = useCallback((text: string) => {
    setTranscript((prev) => [
      ...prev,
      {
        id: `sys_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        speaker: "system",
        text,
        final: true,
        timestamp: new Date().toISOString(),
      },
    ]);
  }, []);

  const handleTranscriptFrame = useCallback(
    (speaker: "representative" | "agent", text: string, isFinal: boolean, source?: "mic" | "text") => {
      if (!text) return;
      const resolvedSource = source || (speaker === "representative" ? "mic" : undefined);
      setTranscript((prev) => {
        const idx = [...prev]
          .reverse()
          .findIndex((t) => t.speaker === speaker && t.source === resolvedSource && !t.final);
        if (idx !== -1) {
          const realIdx = prev.length - 1 - idx;
          const updated = [...prev];
          updated[realIdx] = {
            ...updated[realIdx],
            text: isFinal ? text : `${updated[realIdx].text}${text}`,
            final: isFinal,
          };
          return updated;
        }
        return [
          ...prev,
          {
            id: `tr_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
            speaker,
            source: resolvedSource,
            text,
            final: isFinal,
            timestamp: new Date().toISOString(),
          },
        ];
      });
    },
    []
  );

  const handleToolCallFrame = useCallback((frame: Record<string, unknown>) => {
    const toolName = String(frame.tool_name || "");
    const result = (frame.result || {}) as Record<string, unknown>;
    const ok = Boolean(result.ok);
    const data = (result.data || {}) as Record<string, unknown>;

    setToolLog((prev) => [
      {
        id: `tl_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        tool_name: toolName,
        ok,
        error_message: (result.error_message as string | null) ?? null,
        timestamp: new Date().toISOString(),
      },
      ...prev.slice(0, 19),
    ]);

    if (!ok) return;

    if (toolName === "get_retailer_ledger") {
      setRetailerLedger(data as unknown as ERPLedgerSnapshot);
    } else if (toolName === "list_my_transactions") {
      const resumed = data.resumed_transaction as TransactionRecord | undefined;
      const resumedConf = data.resumed_confirmation as TransactionConfirmation | undefined;
      if (resumed) setTransaction(resumed);
      if (resumedConf) setConfirmation(resumedConf);
    } else if (toolName === "draft_or_update_transaction") {
      const txn = data.transaction as TransactionRecord | undefined;
      if (txn) {
        setTransaction(txn);
        if (Number(data.invalidated_confirmations || 0) > 0) {
          setConfirmation((prev) => (prev ? { ...prev, confirmation_status: "INVALIDATED" } : null));
        }
      }
    } else if (toolName === "check_policy") {
      setPolicyValidation(data as unknown as PolicyValidationResult);
      const txn = data.transaction as TransactionRecord | undefined;
      if (txn) setTransaction(txn);
    } else if (toolName === "record_confirmation") {
      const conf = data.confirmation as TransactionConfirmation | undefined;
      const txn = data.transaction as TransactionRecord | undefined;
      if (conf) setConfirmation(conf);
      if (txn) setTransaction(txn);
    } else if (toolName === "commit_txn") {
      const txn = data.transaction as TransactionRecord | undefined;
      const erp = data.erp_result as ERPPostingResult | undefined;
      if (txn) setTransaction(txn);
      if (erp) setErpResult(erp);
    } else if (toolName === "escalate_hitl" || toolName === "request_committed_amendment") {
      setHitlException(data as unknown as HITLException);
    }
  }, []);

  const stopSession = useCallback(async () => {
    const activeSid = sessionIdRef.current;
    sessionIdRef.current = null;

    if (audioRef.current) {
      await audioRef.current.stop();
      audioRef.current = null;
    }
    if (wsRef.current) {
      try {
        wsRef.current.close();
      } catch {
        // Ignore
      }
      wsRef.current = null;
    }

    setConnected(false);
    setConnecting(false);
    setMicActive(false);
    setMuted(false);
    setMicLevel(0);
    setAgentSpeaking(false);

    if (activeSid) {
      api.agent.closeSession(activeSid, "USER_CLOSED").catch(() => {});
    }
  }, []);

  useEffect(() => {
    return () => {
      stopSession();
    };
  }, [stopSession]);

  const startSession = useCallback(
    async (opts?: { enableMic?: boolean; selectedVad?: VADProfileName }) => {
      const enableMic = opts?.enableMic ?? true;
      const chosenVad = opts?.selectedVad ?? vadProfile;

      await stopSession();
      setError(null);
      setConnecting(true);
      setSessionState("PROCESSING");
      setTranscript([]);
      setToolLog([]);
      setRetailerLedger(null);
      setTransaction(null);
      setPolicyValidation(null);
      setConfirmation(null);
      setErpResult(null);
      setHitlException(null);
      setAudioQuality(null);
      setUsage(null);
      setBargeInCount(0);

      try {
        const ses = await api.agent.createSession({ channel: "web_audio_pwa" });
        setSessionId(ses.id);
        sessionIdRef.current = ses.id;

        const wsUrl = buildVoiceWebSocketUrl(ses.id, chosenVad);
        const ws = new WebSocket(wsUrl);
        ws.binaryType = "arraybuffer";
        wsRef.current = ws;

        const engine = createEngineRef.current
          ? createEngineRef.current({
              onPcmChunk: (buf) => {
                if (ws.readyState === WebSocket.OPEN) {
                  ws.send(buf);
                }
              },
              onMicLevel: (lvl) => setMicLevel(lvl),
              onPlaybackChange: (playing) => setAgentSpeaking(playing),
            })
          : new VoiceAudioEngine({
              onPcmChunk: (buf) => {
                if (ws.readyState === WebSocket.OPEN) {
                  ws.send(buf);
                }
              },
              onMicLevel: (lvl) => setMicLevel(lvl),
              onPlaybackChange: (playing) => setAgentSpeaking(playing),
            });
        audioRef.current = engine;

        ws.onmessage = (event) => {
          if (typeof event.data !== "string") return;
          let frame: Record<string, unknown>;
          try {
            frame = JSON.parse(event.data);
          } catch {
            return;
          }

          const kind = String(frame.type || "");
          if (kind === "session_ready") {
            setConnected(true);
            setConnecting(false);
            setSessionState((frame.state as SessionState) || "LISTENING");
            appendSystemNote(
              `Connected to ${String(frame.model || "Gemini Live")} (${String(frame.vad_profile || chosenVad)} VAD). Speak naturally in Hinglish, Tanglish, or English.`
            );
            if (enableMic && audioRef.current) {
              audioRef.current
                .startCapture()
                .then(() => setMicActive(true))
                .catch((micErr) => {
                  setError(
                    micErr instanceof Error
                      ? `${micErr.message} You can still use the text input below.`
                      : "Microphone access denied. You can still use the text input below."
                  );
                });
            }
          } else if (kind === "audio_out") {
            const b64 = String(frame.data_b64 || "");
            if (b64) {
              audioRef.current?.enqueuePcm24kBase64(b64);
            }
          } else if (kind === "audio_quality") {
            setAudioQuality(frame as unknown as AudioQualityFrame);
          } else if (kind === "interrupted") {
            audioRef.current?.flushPlayback();
            setBargeInCount((c) => c + 1);
            setSessionState("LISTENING");
            setTranscript((prev) => {
              const updated = [...prev];
              const lastIdx = [...updated].reverse().findIndex((t) => t.speaker === "agent");
              if (lastIdx !== -1) {
                const realIdx = updated.length - 1 - lastIdx;
                updated[realIdx] = { ...updated[realIdx], final: true, interrupted: true };
              }
              return updated;
            });
            appendSystemNote("Barge-in detected — agent audio flushed immediately.");
          } else if (kind === "transcript") {
            const speaker = frame.speaker === "representative" ? "representative" : "agent";
            const source = frame.source === "text" ? "text" : frame.source === "mic" ? "mic" : undefined;
            handleTranscriptFrame(speaker, String(frame.text || ""), Boolean(frame.final), source);
          } else if (kind === "tool_call") {
            handleToolCallFrame(frame);
          } else if (kind === "state_change") {
            if (typeof frame.state === "string") {
              setSessionState(frame.state as SessionState);
            }
          } else if (kind === "turn_complete") {
            if (frame.usage && typeof frame.usage === "object") {
              setUsage(frame.usage as LiveUsageTelemetry);
            }
          } else if (kind === "error") {
            setError(String(frame.message || "Voice streaming error"));
            if (!frame.recoverable) {
              setSessionState("FAILED");
              setConnecting(false);
            }
          }
        };

        ws.onerror = () => {
          setError("Voice WebSocket connection encountered an error.");
          setConnecting(false);
        };

        ws.onclose = (ev) => {
          setConnected(false);
          setConnecting(false);
          setMicActive(false);
          audioRef.current?.flushPlayback();
          if (ev.code !== 1000 && ev.code !== 1005 && ev.reason) {
            setError(`Session closed (${ev.code}): ${ev.reason}`);
          }
        };
      } catch (err) {
        setConnecting(false);
        setSessionState("FAILED");
        setError(err instanceof ApiError ? err.message : "Unable to start voice session.");
      }
    },
    [appendSystemNote, handleToolCallFrame, handleTranscriptFrame, stopSession, vadProfile]
  );

  const toggleMute = useCallback(() => {
    setMuted((prev) => {
      const next = !prev;
      audioRef.current?.setMuted(next);
      return next;
    });
  }, []);

  const triggerManualBargeIn = useCallback(() => {
    audioRef.current?.flushPlayback();
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "barge_in" }));
    }
  }, []);

  const sendTextTurn = useCallback((text: string) => {
    const clean = text.trim();
    if (!clean || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    audioRef.current?.flushPlayback();
    wsRef.current.send(JSON.stringify({ type: "text_turn", text: clean }));
  }, []);

  return {
    liveConfig,
    vadProfile,
    setVadProfile,
    sessionId,
    connected,
    connecting,
    micActive,
    muted,
    micLevel,
    agentSpeaking,
    sessionState,
    transcript,
    toolLog,
    audioQuality,
    usage,
    bargeInCount,
    error,
    retailerLedger,
    transaction,
    policyValidation,
    confirmation,
    erpResult,
    hitlException,
    startSession,
    stopSession,
    toggleMute,
    triggerManualBargeIn,
    sendTextTurn,
  };
}

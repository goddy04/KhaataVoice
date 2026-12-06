"""Lightweight local browser microphone & speaker tester for F08 Gemini Live WebSocket.

Serves a minimal standalone Web Audio test page on http://localhost:5173 (already in
CORS_ORIGINS and treated as a secure context by Chrome/Edge for microphone access)
that connects directly to your running KhaataVoice FastAPI backend on http://127.0.0.1:8000.

Usage:
    # Terminal 1: Start KhaataVoice backend
    .venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000

    # Terminal 2: Start this F08 live mic tester
    .venv/Scripts/python.exe backend/scripts/live_mic_test.py

    # Browser: Open http://localhost:5173, log in, click "Start Mic Session", and speak!
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer

HTML_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>KhaataVoice F08 — Live Mic &amp; Speaker Tester</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; max-width: 820px; margin: 24px auto; padding: 0 16px; background: #0f172a; color: #e2e8f0; }
    .card { background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 16px; margin-bottom: 16px; }
    h1 { margin: 0 0 6px; font-size: 20px; }
    .sub { color: #94a3b8; font-size: 13px; margin-bottom: 16px; }
    label { display: block; font-size: 12px; color: #94a3b8; margin-top: 8px; }
    input { width: 100%; box-sizing: border-box; padding: 8px 10px; border-radius: 6px; border: 1px solid #475569; background: #0f172a; color: #f8fafc; margin-top: 4px; }
    .row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-top: 12px; }
    button { padding: 10px 16px; border: none; border-radius: 8px; font-weight: 600; cursor: pointer; }
    .primary { background: #2563eb; color: #fff; }
    .danger { background: #dc2626; color: #fff; }
    .secondary { background: #334155; color: #f8fafc; }
    button:disabled { opacity: 0.45; cursor: not-allowed; }
    .badge { display: inline-block; padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; background: #334155; }
    .badge.LISTENING { background: #16a34a; color: #fff; }
    .badge.PROCESSING, .badge.RETRIEVING_LEDGER, .badge.VALIDATING_POLICY { background: #d97706; color: #fff; }
    .badge.AWAITING_CONFIRMATION { background: #0284c7; color: #fff; }
    .badge.AWAITING_MANAGER_APPROVAL { background: #9333ea; color: #fff; }
    .badge.COMPLETED { background: #15803d; color: #fff; }
    .badge.FAILED { background: #dc2626; color: #fff; }
    pre, .log { background: #020617; border: 1px solid #334155; border-radius: 8px; padding: 12px; height: 220px; overflow-y: auto; font-size: 13px; white-space: pre-wrap; }
    .meter-wrap { height: 10px; background: #020617; border-radius: 999px; overflow: hidden; margin-top: 8px; }
    .meter { height: 100%; width: 0%; background: #22c55e; transition: width 60ms linear; }
  </style>
</head>
<body>
  <h1>KhaataVoice F08 — Live Microphone &amp; Speaker Tester</h1>
  <div class="sub">Direct Web Audio 16 kHz PCM &harr; FastAPI WebSocket &harr; Vertex AI <code>gemini-live-2.5-flash-native-audio</code> &harr; Governance Gateway &harr; Live Odoo 19.0</div>

  <div class="card">
    <div class="row" style="margin-top:0">
      <div style="flex:1; min-width:200px">
        <label>Backend URL</label>
        <input id="apiUrl" value="http://127.0.0.1:8000" />
      </div>
      <div style="flex:1; min-width:200px">
        <label>Rep Email</label>
        <input id="email" value="rep.test@khaatavoice.in" />
      </div>
      <div style="flex:1; min-width:180px">
        <label>Password</label>
        <input id="password" type="password" value="TestPassword#2026" />
      </div>
    </div>
    <div class="row">
      <button id="btnStart" class="primary" onclick="startVoice()">Start Live Mic Session</button>
      <button id="btnStop" class="danger" onclick="stopVoice()" disabled>Stop Session</button>
      <span id="stateBadge" class="badge">IDLE</span>
      <span id="metaInfo" style="font-size:12px; color:#94a3b8"></span>
    </div>
    <div class="meter-wrap"><div id="micMeter" class="meter"></div></div>
  </div>

  <div class="card">
    <strong>Live Transcript (Hinglish / Tanglish / English)</strong>
    <div id="transcript" class="log" style="margin-top:8px"></div>
  </div>

  <div class="card">
    <strong>Governed Tool Calls &amp; Telemetry</strong>
    <div id="toolsLog" class="log" style="height:170px; margin-top:8px"></div>
  </div>

<script>
let ws = null;
let audioCtx = null;
let micStream = null;
let processor = null;
let playbackCtx = null;
let nextPlayTime = 0;
let activeSources = [];
let sessionId = null;
let token = null;

const $ = (id) => document.getElementById(id);

function setState(state) {
  const el = $("stateBadge");
  el.textContent = state;
  el.className = "badge " + state;
}

function appendLine(containerId, text) {
  const box = $(containerId);
  const ts = new Date().toLocaleTimeString();
  box.textContent += `[${ts}] ${text}\\n`;
  box.scrollTop = box.scrollHeight;
}

function flushPlayback() {
  for (const src of activeSources) {
    try { src.stop(); } catch (_) {}
  }
  activeSources = [];
  if (playbackCtx) {
    nextPlayTime = playbackCtx.currentTime;
  }
}

function playPcm24kBase64(b64) {
  if (!playbackCtx) {
    playbackCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
    nextPlayTime = playbackCtx.currentTime;
  }
  if (playbackCtx.state === "suspended") {
    playbackCtx.resume();
  }
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const int16 = new Int16Array(bytes.buffer);
  const float32 = new Float32Array(int16.length);
  for (let i = 0; i < int16.length; i++) float32[i] = int16[i] / 32768.0;

  const buffer = playbackCtx.createBuffer(1, float32.length, 24000);
  buffer.getChannelData(0).set(float32);
  const src = playbackCtx.createBufferSource();
  src.buffer = buffer;
  src.connect(playbackCtx.destination);
  const startAt = Math.max(nextPlayTime, playbackCtx.currentTime + 0.02);
  src.start(startAt);
  nextPlayTime = startAt + buffer.duration;
  activeSources.push(src);
  src.onended = () => {
    activeSources = activeSources.filter((s) => s !== src);
  };
}

function downsampleTo16kInt16(float32Input, inputSampleRate) {
  const targetRate = 16000;
  if (inputSampleRate === targetRate) {
    const out = new Int16Array(float32Input.length);
    for (let i = 0; i < float32Input.length; i++) {
      const s = Math.max(-1, Math.min(1, float32Input[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }
  const ratio = inputSampleRate / targetRate;
  const newLen = Math.round(float32Input.length / ratio);
  const out = new Int16Array(newLen);
  let offsetResult = 0;
  let offsetBuffer = 0;
  while (offsetResult < newLen) {
    const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
    let accum = 0, count = 0;
    for (let i = offsetBuffer; i < nextOffsetBuffer && i < float32Input.length; i++) {
      accum += float32Input[i];
      count++;
    }
    const sample = count > 0 ? accum / count : 0;
    const s = Math.max(-1, Math.min(1, sample));
    out[offsetResult] = s < 0 ? s * 0x8000 : s * 0x7fff;
    offsetResult++;
    offsetBuffer = nextOffsetBuffer;
  }
  return out;
}

async function startVoice() {
  $("btnStart").disabled = true;
  $("transcript").textContent = "";
  $("toolsLog").textContent = "";
  const baseUrl = $("apiUrl").value.replace(/\\/+$/, "");

  try {
    // 1. Login
    const loginRes = await fetch(`${baseUrl}/api/v1/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: $("email").value.trim(), password: $("password").value }),
    });
    if (!loginRes.ok) throw new Error("Login failed: " + await loginRes.text());
    const loginData = await loginRes.json();
    token = loginData.access_token;

    // 2. Create AgentSession
    const sesRes = await fetch(`${baseUrl}/api/v1/agent/sessions`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ channel: "web_audio_mic_tester" }),
    });
    if (!sesRes.ok) throw new Error("Create session failed: " + await sesRes.text());
    const sesData = await sesRes.json();
    sessionId = sesData.id;
    appendLine("toolsLog", `Session created: ${sessionId}`);

    // 3. Request Microphone permission
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    playbackCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
    nextPlayTime = playbackCtx.currentTime;

    // 4. Open Authenticated WebSocket
    const wsUrl = baseUrl.replace(/^http/, "ws") + `/ws/v1/agent/sessions/${sessionId}?token=${encodeURIComponent(token)}`;
    ws = new WebSocket(wsUrl);
    ws.binaryType = "arraybuffer";

    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === "session_ready") {
        setState(msg.state || "LISTENING");
        $("metaInfo").textContent = `${msg.provider} | ${msg.model} | 16kHz in / 24kHz out`;
        appendLine("toolsLog", `READY: model=${msg.model}, provider=${msg.provider}`);
        startMicStreaming();
      } else if (msg.type === "state_change") {
        setState(msg.state);
      } else if (msg.type === "audio_out") {
        playPcm24kBase64(msg.data_b64);
      } else if (msg.type === "interrupted") {
        flushPlayback();
        appendLine("transcript", "[BARGE-IN] Agent interrupted — playback flushed!");
      } else if (msg.type === "transcript" && msg.final) {
        appendLine("transcript", `${msg.speaker.toUpperCase()}: ${msg.text}`);
      } else if (msg.type === "tool_call") {
        appendLine("toolsLog", `TOOL ${msg.tool_name}(${JSON.stringify(msg.arguments)}) -> ok=${msg.result.ok}, state=${msg.result.session_state}`);
      } else if (msg.type === "turn_complete") {
        const u = msg.usage || {};
        appendLine("toolsLog", `USAGE: in_audio=${u.audio_input_seconds}s, out_audio=${u.audio_output_seconds}s, tokens=${u.total_tokens}, tools=${u.tool_call_count}, interruptions=${u.interruption_count}`);
      } else if (msg.type === "error") {
        appendLine("toolsLog", `ERROR [${msg.code}]: ${msg.message}`);
      }
    };

    ws.onclose = (ev) => {
      appendLine("toolsLog", `WebSocket closed (code=${ev.code} ${ev.reason || ""})`);
      cleanupAudio();
      $("btnStart").disabled = false;
      $("btnStop").disabled = true;
    };

    $("btnStop").disabled = false;
  } catch (err) {
    appendLine("toolsLog", "START ERROR: " + err.message);
    cleanupAudio();
    $("btnStart").disabled = false;
  }
}

function startMicStreaming() {
  const source = audioCtx.createMediaStreamSource(micStream);
  processor = audioCtx.createScriptProcessor(4096, 1, 1);
  source.connect(processor);
  processor.connect(audioCtx.destination);

  processor.onaudioprocess = (e) => {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const input = e.inputBuffer.getChannelData(0);
    // Compute simple RMS level for mic meter
    let sum = 0;
    for (let i = 0; i < input.length; i++) sum += input[i] * input[i];
    const rms = Math.sqrt(sum / input.length);
    $("micMeter").style.width = Math.min(100, Math.round(rms * 400)) + "%";

    const pcm16 = downsampleTo16kInt16(input, audioCtx.sampleRate);
    ws.send(pcm16.buffer);
  };
}

function cleanupAudio() {
  flushPlayback();
  if (processor) { try { processor.disconnect(); } catch (_) {} processor = null; }
  if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
  if (audioCtx) { try { audioCtx.close(); } catch (_) {} audioCtx = null; }
  $("micMeter").style.width = "0%";
}

async function stopVoice() {
  $("btnStop").disabled = true;
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.close();
  }
  cleanupAudio();
  if (sessionId && token) {
    const baseUrl = $("apiUrl").value.replace(/\\/+$/, "");
    try {
      await fetch(`${baseUrl}/api/v1/agent/sessions/${sessionId}/close`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      });
    } catch (_) {}
  }
  setState("IDLE");
  $("btnStart").disabled = false;
}
</script>
</body>
</html>
"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(HTML_PAGE.encode("utf-8"))

    def log_message(self, format: str, *args) -> None:
        pass


def main() -> None:
    server = HTTPServer(("127.0.0.1", 5173), _Handler)
    print("KhaataVoice F08 Live Mic Tester running at http://localhost:5173")
    print("Make sure FastAPI backend is running on http://127.0.0.1:8000")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    main()

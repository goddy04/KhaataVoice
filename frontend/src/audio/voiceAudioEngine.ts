/**
 * Production Browser Web Audio Engine for KhaataVoice:
 * - Captures microphone audio via AudioWorklet (with ScriptProcessorNode fallback) as 16 kHz PCM_S16LE.
 * - Plays back streaming 24 kHz PCM_S16LE agent audio gaplessly with <20ms instant barge-in flush.
 */

export interface VoiceAudioCallbacks {
  onPcmChunk: (pcm16k: ArrayBuffer) => void;
  onMicLevel?: (level: number) => void;
  onPlaybackChange?: (playing: boolean) => void;
}

export class VoiceAudioEngine {
  private captureCtx: AudioContext | null = null;
  private playCtx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private workletNode: AudioWorkletNode | null = null;
  private fallbackNode: ScriptProcessorNode | null = null;
  private sourceNode: MediaStreamAudioSourceNode | null = null;
  private muted = false;
  private activeSources = new Set<AudioBufferSourceNode>();
  private nextPlayTime = 0;
  private callbacks: VoiceAudioCallbacks;

  constructor(callbacks: VoiceAudioCallbacks) {
    this.callbacks = callbacks;
  }

  setMuted(muted: boolean): void {
    this.muted = muted;
    if (muted) {
      this.callbacks.onMicLevel?.(0);
    }
  }

  async startCapture(): Promise<void> {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error("Microphone capture is unavailable in this browser context (requires HTTPS or localhost).");
    }

    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
      video: false,
    });

    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    this.captureCtx = new AudioCtx();
    if (this.captureCtx.state === "suspended") {
      await this.captureCtx.resume();
    }

    this.playCtx = new AudioCtx({ sampleRate: 24000 });
    if (this.playCtx.state === "suspended") {
      await this.playCtx.resume();
    }
    this.nextPlayTime = this.playCtx.currentTime;

    this.sourceNode = this.captureCtx.createMediaStreamSource(this.stream);

    // Prefer modern AudioWorkletNode; gracefully fall back to ScriptProcessorNode if unsupported
    if (this.captureCtx.audioWorklet && typeof AudioWorkletNode !== "undefined") {
      try {
        await this.captureCtx.audioWorklet.addModule("/pcm-capture-worklet.js");
        this.workletNode = new AudioWorkletNode(this.captureCtx, "pcm-16k-capture");
        this.workletNode.port.onmessage = (event: MessageEvent<{ pcm: ArrayBuffer; rms: number }>) => {
          if (this.muted) return;
          const { pcm, rms } = event.data;
          this.callbacks.onMicLevel?.(Math.min(1, rms * 4.5));
          this.callbacks.onPcmChunk(pcm);
        };
        this.sourceNode.connect(this.workletNode);
        this.workletNode.connect(this.captureCtx.destination);
        return;
      } catch {
        // Fall through to ScriptProcessorNode fallback
      }
    }

    const processor = this.captureCtx.createScriptProcessor(4096, 1, 1);
    const ratio = this.captureCtx.sampleRate / 16000;
    processor.onaudioprocess = (ev) => {
      if (this.muted) return;
      const input = ev.inputBuffer.getChannelData(0);
      const outLen = Math.max(1, Math.floor(input.length / ratio));
      const out = new Int16Array(outLen);
      let sumSq = 0;
      for (let i = 0; i < outLen; i++) {
        const s = Math.max(-1, Math.min(1, input[Math.floor(i * ratio)]));
        sumSq += s * s;
        out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      this.callbacks.onMicLevel?.(Math.min(1, Math.sqrt(sumSq / outLen) * 4.5));
      this.callbacks.onPcmChunk(out.buffer);
    };
    this.fallbackNode = processor;
    this.sourceNode.connect(processor);
    processor.connect(this.captureCtx.destination);
  }

  enqueuePcm24kBase64(b64: string): void {
    if (!b64) return;
    if (!this.playCtx) {
      const AudioCtx =
        window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      this.playCtx = new AudioCtx({ sampleRate: 24000 });
      this.nextPlayTime = this.playCtx.currentTime;
    }
    if (this.playCtx.state === "suspended") {
      this.playCtx.resume().catch(() => {});
    }

    const bin = atob(b64);
    const byteLen = bin.length - (bin.length % 2);
    if (byteLen < 2) return;
    const bytes = new Uint8Array(byteLen);
    for (let i = 0; i < byteLen; i++) {
      bytes[i] = bin.charCodeAt(i);
    }
    const view = new DataView(bytes.buffer);
    const sampleCount = byteLen / 2;
    const float32 = new Float32Array(sampleCount);
    for (let i = 0; i < sampleCount; i++) {
      float32[i] = view.getInt16(i * 2, true) / 32768.0;
    }

    const audioBuffer = this.playCtx.createBuffer(1, sampleCount, 24000);
    audioBuffer.copyToChannel(float32, 0);

    const src = this.playCtx.createBufferSource();
    src.buffer = audioBuffer;
    src.connect(this.playCtx.destination);

    const now = this.playCtx.currentTime;
    if (this.nextPlayTime < now + 0.02) {
      this.nextPlayTime = now + 0.02;
    }

    const wasEmpty = this.activeSources.size === 0;
    this.activeSources.add(src);
    if (wasEmpty) {
      this.callbacks.onPlaybackChange?.(true);
    }

    src.onended = () => {
      this.activeSources.delete(src);
      if (this.activeSources.size === 0) {
        this.callbacks.onPlaybackChange?.(false);
      }
    };

    src.start(this.nextPlayTime);
    this.nextPlayTime += audioBuffer.duration;
  }

  flushPlayback(): void {
    for (const src of this.activeSources) {
      try {
        src.onended = null;
        src.stop();
        src.disconnect();
      } catch {
        // Already stopped
      }
    }
    this.activeSources.clear();
    if (this.playCtx) {
      this.nextPlayTime = this.playCtx.currentTime;
    }
    this.callbacks.onPlaybackChange?.(false);
  }

  async stop(): Promise<void> {
    this.flushPlayback();
    this.callbacks.onMicLevel?.(0);

    if (this.workletNode) {
      this.workletNode.port.onmessage = null;
      this.workletNode.disconnect();
      this.workletNode = null;
    }
    if (this.fallbackNode) {
      this.fallbackNode.onaudioprocess = null;
      this.fallbackNode.disconnect();
      this.fallbackNode = null;
    }
    if (this.sourceNode) {
      this.sourceNode.disconnect();
      this.sourceNode = null;
    }
    if (this.stream) {
      for (const track of this.stream.getTracks()) {
        track.stop();
      }
      this.stream = null;
    }
    if (this.captureCtx) {
      await this.captureCtx.close().catch(() => {});
      this.captureCtx = null;
    }
    if (this.playCtx) {
      await this.playCtx.close().catch(() => {});
      this.playCtx = null;
    }
  }
}

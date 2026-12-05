/**
 * KhaataVoice 16 kHz Mono PCM_S16LE AudioWorkletProcessor.
 * Downsamples browser AudioContext Float32 frames to 16,000 Hz signed 16-bit PCM
 * in ~100ms chunks (1,600 samples = 3,200 bytes) for Vertex AI Gemini Live streaming.
 */
class Pcm16kCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._targetRate = 16000;
    this._chunkSamples = 1600; // 100ms @ 16 kHz
    this._buffer = new Int16Array(this._chunkSamples);
    this._offset = 0;
    this._phase = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0] || input[0].length === 0) {
      return true;
    }
    const channel = input[0];
    const ratio = sampleRate / this._targetRate;
    let sumSq = 0;

    while (this._phase < channel.length) {
      const idx = Math.floor(this._phase);
      const sample = Math.max(-1, Math.min(1, channel[idx]));
      sumSq += sample * sample;
      this._buffer[this._offset++] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
      this._phase += ratio;

      if (this._offset >= this._chunkSamples) {
        const out = this._buffer.slice(0);
        const rms = Math.sqrt(sumSq / Math.max(1, this._offset));
        this.port.postMessage({ pcm: out.buffer, rms }, [out.buffer]);
        this._offset = 0;
        sumSq = 0;
      }
    }
    this._phase -= channel.length;
    return true;
  }
}

registerProcessor("pcm-16k-capture", Pcm16kCaptureProcessor);

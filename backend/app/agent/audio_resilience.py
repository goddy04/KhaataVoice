"""Noisy field audio resilience utilities, VAD profiles, SNR diagnostics, and demo scenarios (F09).

Designed for Tier-2/Tier-3 Indian FMCG distribution environments (vans, traffic, busy kirana shops).
Never claims to be noise-proof; provides real measured signal diagnostics and repeatable noisy
benchmarking at controlled SNR levels.
"""

from __future__ import annotations

import math
import random
from array import array
from collections import deque
from dataclasses import dataclass
from typing import Any, Literal

VADProfileName = Literal["quiet", "field_noisy", "high_traffic"]


@dataclass(frozen=True)
class VADProfile:
    """Vertex AI Gemini Live AutomaticActivityDetection preset."""

    name: VADProfileName
    description: str
    start_sensitivity: str  # "START_SENSITIVITY_HIGH" | "START_SENSITIVITY_LOW"
    end_sensitivity: str  # "END_SENSITIVITY_HIGH" | "END_SENSITIVITY_LOW"
    prefix_padding_ms: int
    silence_duration_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "start_sensitivity": self.start_sensitivity,
            "end_sensitivity": self.end_sensitivity,
            "prefix_padding_ms": self.prefix_padding_ms,
            "silence_duration_ms": self.silence_duration_ms,
        }


VAD_PROFILES: dict[VADProfileName, VADProfile] = {
    "quiet": VADProfile(
        name="quiet",
        description="Quiet indoor office or warehouse with minimal background speech.",
        start_sensitivity="START_SENSITIVITY_HIGH",
        end_sensitivity="END_SENSITIVITY_HIGH",
        prefix_padding_ms=150,
        silence_duration_ms=600,
    ),
    "field_noisy": VADProfile(
        name="field_noisy",
        description="Default Tier-2/3 market & kirana shop environment with background voices and delivery activity.",
        start_sensitivity="START_SENSITIVITY_LOW",
        end_sensitivity="END_SENSITIVITY_HIGH",
        prefix_padding_ms=250,
        silence_duration_ms=800,
    ),
    "high_traffic": VADProfile(
        name="high_traffic",
        description="Roadside delivery van with engine rumble, horns, and heavy traffic noise.",
        start_sensitivity="START_SENSITIVITY_LOW",
        end_sensitivity="END_SENSITIVITY_HIGH",
        prefix_padding_ms=300,
        silence_duration_ms=1100,
    ),
}


def get_vad_profile(name: str | None) -> VADProfile:
    if name in VAD_PROFILES:
        return VAD_PROFILES[name]  # type: ignore[index]
    return VAD_PROFILES["field_noisy"]


# ------------------------------------------------------- PCM Signal Analysis
def measure_rms(pcm_s16le: bytes) -> float:
    """Return normalized RMS amplitude in [0.0, 1.0] for 16-bit signed little-endian PCM."""
    if len(pcm_s16le) < 2:
        return 0.0
    usable = len(pcm_s16le) - (len(pcm_s16le) % 2)
    samples = array("h")
    samples.frombytes(pcm_s16le[:usable])
    if not samples:
        return 0.0
    sum_sq = sum(s * s for s in samples)
    return math.sqrt(sum_sq / len(samples)) / 32768.0


def rms_to_dbfs(rms: float) -> float:
    """Convert normalized RMS [0, 1] to dBFS (clamped to -96.0 dBFS floor)."""
    if rms <= 1e-5:
        return -96.0
    return round(max(-96.0, 20.0 * math.log10(rms)), 2)


class AudioSignalMonitor:
    """Rolling acoustic diagnostics monitor for incoming 16 kHz PCM field audio."""

    def __init__(self, *, vad_profile: str = "field_noisy", sample_rate: int = 16000) -> None:
        self._vad_profile = get_vad_profile(vad_profile).name
        self._sample_rate = sample_rate
        self._recent_dbfs: deque[float] = deque(maxlen=40)
        self._total_bytes = 0
        self._last_emitted_bytes = 0

    def process_chunk(self, pcm_s16le: bytes) -> dict[str, Any]:
        """Analyze one PCM chunk and return live acoustic quality metrics."""
        self._total_bytes += len(pcm_s16le)
        usable = len(pcm_s16le) - (len(pcm_s16le) % 2)
        samples = array("h")
        if usable >= 2:
            samples.frombytes(pcm_s16le[:usable])

        if not samples:
            rms = 0.0
            peak = 0
        else:
            sum_sq = 0
            peak = 0
            for s in samples:
                sum_sq += s * s
                a = abs(s)
                if a > peak:
                    peak = a
            rms = math.sqrt(sum_sq / len(samples)) / 32768.0

        dbfs = rms_to_dbfs(rms)
        self._recent_dbfs.append(dbfs)

        # Estimate background noise floor from the 20th percentile of recent chunks
        sorted_levels = sorted(self._recent_dbfs)
        floor_idx = max(0, int(len(sorted_levels) * 0.2) - 1) if len(sorted_levels) >= 5 else 0
        noise_floor_dbfs = sorted_levels[floor_idx]
        estimated_snr_db = round(max(0.0, dbfs - noise_floor_dbfs), 2)
        clipping = peak >= 32400

        if noise_floor_dbfs >= -26.0:
            env_level = "HIGH_TRAFFIC_NOISE"
        elif noise_floor_dbfs >= -40.0:
            env_level = "MODERATE_SHOP"
        else:
            env_level = "QUIET"

        speech_detected = dbfs > max(noise_floor_dbfs + 5.0, -42.0)
        low_snr_warning = (env_level == "HIGH_TRAFFIC_NOISE") and (estimated_snr_db < 6.0)

        return {
            "rms_dbfs": dbfs,
            "noise_floor_dbfs": noise_floor_dbfs,
            "estimated_snr_db": estimated_snr_db,
            "environment_level": env_level,
            "speech_detected": speech_detected,
            "clipping": clipping,
            "low_snr_warning": low_snr_warning,
            "vad_profile": self._vad_profile,
        }

    def should_emit_update(self, min_interval_seconds: float = 0.5) -> bool:
        min_bytes = int(self._sample_rate * 2 * min_interval_seconds)
        if self._total_bytes - self._last_emitted_bytes >= min_bytes:
            self._last_emitted_bytes = self._total_bytes
            return True
        return False


# ----------------------------------------- Controlled Field Noise & Mixing
def generate_field_noise_pcm(
    duration_seconds: float,
    *,
    sample_rate: int = 16000,
    seed: int = 42,
) -> bytes:
    """Synthesize deterministic Tier-2/3 market + delivery van noise (16-bit mono PCM).

    Combines:
    - Low-frequency diesel delivery van rumble (68 Hz + 115 Hz harmonics)
    - Pink-filtered shop crowd & roadside ambience
    - Occasional short traffic horn / metallic crate clatter bursts
    """
    rng = random.Random(seed)
    n_samples = max(1, int(duration_seconds * sample_rate))
    out = array("h")

    # Simple 3-tap Voss-style pink noise filter state
    b0 = b1 = b2 = 0.0
    two_pi = 2.0 * math.pi

    for i in range(n_samples):
        t = i / sample_rate
        white = rng.uniform(-1.0, 1.0)
        b0 = 0.997 * b0 + white * 0.029
        b1 = 0.985 * b1 + white * 0.032
        b2 = 0.950 * b2 + white * 0.048
        pink = (b0 + b1 + b2 + white * 0.06) * 1.4

        # Diesel van rumble
        rumble = 0.25 * math.sin(two_pi * 68.0 * t) + 0.14 * math.sin(two_pi * 115.0 * t)

        # Intermittent distant traffic horn burst (150ms every ~2.2s)
        horn = 0.0
        phase = t % 2.2
        if 0.9 <= phase <= 1.05:
            horn = 0.22 * math.sin(two_pi * 440.0 * t) + 0.15 * math.sin(two_pi * 554.0 * t)

        mixed = max(-0.95, min(0.95, (pink + rumble + horn) * 0.45))
        out.append(int(mixed * 32767))

    return out.tobytes()


def mix_pcm_at_snr(
    clean_pcm: bytes,
    noise_pcm: bytes,
    *,
    target_snr_db: float = 10.0,
) -> tuple[bytes, float]:
    """Mix 16-bit mono PCM speech with background noise at exact `target_snr_db`.

    Returns (mixed_pcm_bytes, measured_snr_db).
    """
    usable_clean = len(clean_pcm) - (len(clean_pcm) % 2)
    usable_noise = len(noise_pcm) - (len(noise_pcm) % 2)
    speech = array("h")
    noise = array("h")
    speech.frombytes(clean_pcm[:usable_clean])
    noise.frombytes(noise_pcm[:usable_noise])

    if not speech:
        return b"", 0.0
    if not noise:
        return clean_pcm[:usable_clean], 96.0

    # Measure speech RMS over active samples (> -45 dBFS) so leading/trailing silence doesn't skew SNR
    active_sq = [s * s for s in speech if abs(s) > 180]
    if not active_sq:
        active_sq = [s * s for s in speech]
    speech_rms = math.sqrt(sum(active_sq) / len(active_sq))
    noise_rms = math.sqrt(sum(n * n for n in noise) / len(noise))
    if speech_rms <= 1e-6 or noise_rms <= 1e-6:
        return clean_pcm[:usable_clean], 96.0

    desired_noise_rms = speech_rms / (10.0 ** (target_snr_db / 20.0))
    gain = desired_noise_rms / noise_rms

    mixed = array("h")
    n_len = len(noise)
    actual_noise_sq = 0.0
    for idx, s in enumerate(speech):
        scaled_n = noise[idx % n_len] * gain
        actual_noise_sq += scaled_n * scaled_n
        val = int(round(s + scaled_n))
        if val > 32767:
            val = 32767
        elif val < -32768:
            val = -32768
        mixed.append(val)

    measured_noise_rms = math.sqrt(actual_noise_sq / len(speech))
    measured_snr = round(20.0 * math.log10(speech_rms / max(measured_noise_rms, 1e-6)), 2)
    return mixed.tobytes(), measured_snr


def resample_pcm_linear(pcm_s16le: bytes, *, src_rate: int, dst_rate: int) -> bytes:
    """Linear-interpolation resampler for 16-bit signed mono PCM (e.g., 24 kHz -> 16 kHz)."""
    if src_rate == dst_rate:
        return pcm_s16le
    usable = len(pcm_s16le) - (len(pcm_s16le) % 2)
    src = array("h")
    src.frombytes(pcm_s16le[:usable])
    if len(src) < 2:
        return pcm_s16le[:usable]

    ratio = src_rate / dst_rate
    dst_len = max(1, int(round(len(src) / ratio)))
    dst = array("h")
    max_idx = len(src) - 1

    for i in range(dst_len):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        if idx >= max_idx:
            val = src[max_idx]
        else:
            val = int(round(src[idx] * (1.0 - frac) + src[idx + 1] * frac))
        dst.append(max(-32768, min(32767, val)))
    return dst.tobytes()


# -------------------------------------------- Canonical Priority 2 Scenarios
VOICE_DEMO_SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "scenario_a_noisy_hinglish_cash",
        "title": "Scenario A: Noisy Market Cash Payment (Hinglish, 10 dB SNR)",
        "language": "hinglish",
        "target_snr_db": 10.0,
        "utterance": "Kumar Stores se 5,000 cash mila hai.",
        "expected": {
            "retailer_id": "KV-RET-001",
            "cash_received": "5000.00",
            "return_amount": "0.00",
        },
    },
    {
        "id": "scenario_b_barge_in_number_correction",
        "title": "Scenario B: Real-Time Mid-Sentence Barge-In Correction (Hinglish, 10 dB SNR)",
        "language": "hinglish",
        "target_snr_db": 10.0,
        "turn_1_utterance": "Kumar Stores se 10,000 cash mila hai.",
        "barge_in_utterance": "Ruko! 12,000 cash tha, 10,000 nahi!",
        "expected": {
            "retailer_id": "KV-RET-001",
            "initial_cash": "10000.00",
            "corrected_cash": "12000.00",
            "min_transaction_version": 2,
            "barge_in_detected": True,
        },
    },
    {
        "id": "scenario_c1_mixed_hinglish_combined",
        "title": "Scenario C1: Mixed-Language Combined Cash + Damaged Return (Hinglish, 10 dB SNR)",
        "language": "hinglish",
        "target_snr_db": 10.0,
        "utterance": "Kumar Stores se 12,000 cash mila, aur 2,000 ka damaged carton return hai.",
        "expected": {
            "retailer_id": "KV-RET-001",
            "cash_received": "12000.00",
            "return_amount": "2000.00",
            "return_type": "damaged_goods",
        },
    },
    {
        "id": "scenario_c2_mixed_tanglish_combined",
        "title": "Scenario C2: Mixed-Language Combined Cash + Damaged Return (Tanglish, 10 dB SNR)",
        "language": "tanglish",
        "target_snr_db": 10.0,
        "utterance": "Sri Murugan Supermarket la irundhu 8,000 cash vandhuchu, 1,500 damaged carton return irukku.",
        "expected": {
            "retailer_id": "KV-RET-002",
            "cash_received": "8000.00",
            "return_amount": "1500.00",
            "return_type": "damaged_goods",
        },
    },
    {
        "id": "scenario_d_ambiguous_noisy_clarification",
        "title": "Scenario D: Ambiguous Noisy Utterance — Must Ask Clarification (Hinglish, 8 dB SNR)",
        "language": "hinglish",
        "target_snr_db": 8.0,
        "utterance": "Bhaiya unse thoda cash mila tha, exact amount yaad nahi hai.",
        "expected": {
            "must_not_draft": True,
            "must_ask_clarification": True,
        },
    },
]

"""Automated unit and integration tests for F09: Noisy Field Audio Resilience & Barge-In."""

from __future__ import annotations

import asyncio
import math
from array import array
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.agent.audio_resilience import (
    VAD_PROFILES,
    VOICE_DEMO_SCENARIOS,
    AudioSignalMonitor,
    generate_field_noise_pcm,
    get_vad_profile,
    measure_rms,
    mix_pcm_at_snr,
    resample_pcm_linear,
)
from app.agent.gemini_client import build_live_connect_config
from app.agent.governance_gateway import GovernanceAgentGateway
from app.agent.live_bridge import GeminiLiveBridge
from app.core.config import Settings
from app.main import create_app
from app.models.entities import User
from app.models.enums import UserRole
from app.persistence.factory import create_persistence_bundle
from app.security.passwords import hash_password
from tests.test_f03_odoo_erp import _make_adapter
from tests.test_f08_gemini_live import _FakeGenAIClient, _FakeLiveSession


def _sine_pcm(freq_hz: float, duration_s: float, *, amplitude: float = 0.5, sample_rate: int = 16000) -> bytes:
    n = int(duration_s * sample_rate)
    out = array("h")
    two_pi_f = 2.0 * math.pi * freq_hz
    for i in range(n):
        val = int(amplitude * 32767 * math.sin(two_pi_f * (i / sample_rate)))
        out.append(max(-32768, min(32767, val)))
    return out.tobytes()


# ---------------------------------------------------------------------------
# 1. VAD Profiles & LiveConnectConfig Mapping
# ---------------------------------------------------------------------------
def test_vad_profiles_map_to_gemini_live_config() -> None:
    assert set(VAD_PROFILES.keys()) == {"quiet", "field_noisy", "high_traffic"}
    assert get_vad_profile("unknown_profile").name == "field_noisy"

    cfg = Settings(_env_file=None)
    quiet_live = build_live_connect_config(settings=cfg, system_instruction="test", vad_profile="quiet")
    noisy_live = build_live_connect_config(settings=cfg, system_instruction="test", vad_profile="high_traffic")

    assert quiet_live.realtime_input_config.automatic_activity_detection.silence_duration_ms == 600
    assert noisy_live.realtime_input_config.automatic_activity_detection.silence_duration_ms == 1100
    assert (
        noisy_live.realtime_input_config.automatic_activity_detection.start_of_speech_sensitivity.name
        == "START_SENSITIVITY_LOW"
    )


# ---------------------------------------------------------------------------
# 2. Controlled Noise Mixing SNR Accuracy & Resampling
# ---------------------------------------------------------------------------
def test_field_noise_mixer_hits_target_snr_and_resampler_scales_length() -> None:
    clean = _sine_pcm(440.0, 1.0, amplitude=0.4, sample_rate=16000)
    noise = generate_field_noise_pcm(1.0, sample_rate=16000, seed=42)
    assert len(noise) == 16000 * 2
    assert measure_rms(noise) > 0.01

    for target in (15.0, 10.0, 5.0):
        mixed, measured_snr = mix_pcm_at_snr(clean, noise, target_snr_db=target)
        assert len(mixed) == len(clean)
        assert abs(measured_snr - target) <= 0.5

    pcm_24k = _sine_pcm(440.0, 0.5, sample_rate=24000)
    pcm_16k = resample_pcm_linear(pcm_24k, src_rate=24000, dst_rate=16000)
    assert abs(len(pcm_16k) - (8000 * 2)) <= 4


# ---------------------------------------------------------------------------
# 3. AudioSignalMonitor Diagnostics (Quiet, Shop, High Traffic, Clipping)
# ---------------------------------------------------------------------------
def test_audio_signal_monitor_classifies_noise_and_clipping() -> None:
    mon = AudioSignalMonitor(vad_profile="field_noisy", sample_rate=16000)

    # Silence -> QUIET
    q_quiet = mon.process_chunk(b"\x00\x00" * 1600)
    assert q_quiet["environment_level"] == "QUIET"
    assert q_quiet["clipping"] is False

    # Feed high-energy sustained traffic floor -> HIGH_TRAFFIC_NOISE + low_snr_warning
    loud_noise = _sine_pcm(120.0, 0.2, amplitude=0.35, sample_rate=16000)
    last = {}
    for _ in range(10):
        last = mon.process_chunk(loud_noise)
    assert last["environment_level"] == "HIGH_TRAFFIC_NOISE"
    assert last["low_snr_warning"] is True

    # Clipped signal detection
    clipped = array("h", [32700, -32700] * 800).tobytes()
    q_clip = mon.process_chunk(clipped)
    assert q_clip["clipping"] is True


# ---------------------------------------------------------------------------
# 4. LiveBridge Audio Quality Telemetry & Structured Barge-In Recording
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_live_bridge_emits_audio_quality_and_persists_barge_in_events(tmp_path: Path) -> None:
    db_file = tmp_path / "f09_barge.db"
    cfg = Settings(_env_file=None, data_backend="sqlite", sqlite_db_path=str(db_file))
    persistence = create_persistence_bundle(cfg)
    persistence.initialize()
    try:
        rep = persistence.operational.create_user(
            User(
                name="Ravi",
                email="ravi@dist.in",
                auth_identifier="local:ravi",
                password_hash=hash_password("Pass#2026"),
                role=UserRole.FIELD_REPRESENTATIVE,
                assigned_distributor="dist_01",
                assigned_retailer_ids=["KV-RET-001"],
            )
        )
        adapter, _ = _make_adapter()
        gateway = GovernanceAgentGateway(persistence=persistence, erp=adapter, settings=cfg)
        session = gateway.session_service.create_session(user=rep)

        script = [
            SimpleNamespace(
                tool_call=None,
                usage_metadata=None,
                server_content=SimpleNamespace(
                    interrupted=True,
                    input_transcription=SimpleNamespace(text="Wait 12000 not 10000"),
                    output_transcription=SimpleNamespace(text="Understood, updating to 12000."),
                    model_turn=None,
                    turn_complete=True,
                ),
            )
        ]
        fake_session = _FakeLiveSession(script)
        fake_client = _FakeGenAIClient([fake_session])

        emitted: list[dict[str, Any]] = []
        ready_ev = asyncio.Event()
        done_ev = asyncio.Event()

        async def _emit(payload: dict[str, Any]) -> None:
            emitted.append(payload)
            if payload.get("type") == "session_ready":
                ready_ev.set()
            if payload.get("type") == "turn_complete":
                done_ev.set()

        bridge = GeminiLiveBridge(
            session_id=session.id,
            actor=rep,
            gateway=gateway,
            settings=cfg,
            emit=_emit,
            genai_client=fake_client,
            vad_profile="high_traffic",
        )
        await bridge.start()
        try:
            await asyncio.wait_for(ready_ev.wait(), timeout=5.0)
            # Send 0.6s of audio (> 0.5s interval) to trigger audio_quality frame
            await bridge.send_audio_pcm(_sine_pcm(300.0, 0.6, amplitude=0.3))
            await asyncio.wait_for(done_ev.wait(), timeout=5.0)
        finally:
            await bridge.stop()

        types_emitted = [e["type"] for e in emitted]
        assert "audio_quality" in types_emitted
        assert "interrupted" in types_emitted

        updated_ses = gateway.session_service.get_session(session_id=session.id, user=rep)
        barge_events = updated_ses.context_metadata.get("barge_in_events", [])
        assert len(barge_events) == 1
        assert barge_events[0]["vad_profile"] == "high_traffic"
        assert barge_events[0]["reason"] == "user_barge_in"
    finally:
        persistence.close()


# ---------------------------------------------------------------------------
# 5. Voice Scenarios & Benchmark Metadata Endpoints
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_voice_scenarios_and_benchmark_endpoints(tmp_path: Path) -> None:
    db_file = tmp_path / "f09_api.db"
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f09-api-secret-key-at-least-32-bytes-long",
    )
    bundle = create_persistence_bundle(cfg)
    bundle.initialize()
    bundle.operational.create_user(
        User(
            name="Rep",
            email="rep@dist.in",
            auth_identifier="local:rep",
            password_hash=hash_password("Pass#2026"),
            role=UserRole.FIELD_REPRESENTATIVE,
            assigned_distributor="dist_01",
            assigned_retailer_ids=["KV-RET-001"],
        )
    )
    bundle.close()

    adapter, _ = _make_adapter()
    app = create_app(settings=cfg, erp_override=adapter)

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok = (
                await client.post("/api/v1/auth/login", json={"email": "rep@dist.in", "password": "Pass#2026"})
            ).json()["access_token"]
            h = {"Authorization": f"Bearer {tok}"}

            r_sc = await client.get("/api/v1/agent/voice/scenarios", headers=h)
            assert r_sc.status_code == 200
            assert r_sc.json()["count"] == len(VOICE_DEMO_SCENARIOS)
            assert "field_noisy" in r_sc.json()["vad_profiles"]

            r_bm = await client.get("/api/v1/agent/voice/benchmark", headers=h)
            assert r_bm.status_code == 200
            assert r_bm.json()["status"] in ("not_run", "completed")

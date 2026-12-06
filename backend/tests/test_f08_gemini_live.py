"""Automated unit and WebSocket tests for F08: Vertex AI Gemini Live Voice Streaming."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from starlette.testclient import TestClient

from app.agent.gemini_client import build_live_connect_config, create_genai_client
from app.agent.governance_gateway import GovernanceAgentGateway
from app.agent.live_bridge import GeminiLiveBridge
from app.agent.prompts import build_system_instruction
from app.core.config import Settings
from app.core.exceptions import ConfigurationError
from app.main import create_app
from app.models.entities import User
from app.models.enums import UserRole
from app.persistence.factory import create_persistence_bundle
from app.security.passwords import hash_password
from tests.test_f03_odoo_erp import _make_adapter


class _FakeLiveSession:
    """Simulated google-genai AsyncSession for deterministic offline F08 testing."""

    def __init__(self, script_messages: list[Any]) -> None:
        self._messages = list(script_messages)
        self.sent_audio: list[bytes] = []
        self.sent_tool_responses: list[Any] = []
        self.sent_client_contents: list[Any] = []
        self._input_received = asyncio.Event()

    async def send_realtime_input(self, **kwargs: Any) -> None:
        audio = kwargs.get("audio")
        if audio is not None and getattr(audio, "data", None):
            self.sent_audio.append(audio.data)
            self._input_received.set()

    async def send_client_content(self, **kwargs: Any) -> None:
        self.sent_client_contents.append(kwargs)
        self._input_received.set()

    async def send_tool_response(self, *, function_responses: Any) -> None:
        self.sent_tool_responses.extend(list(function_responses))

    async def receive(self):
        # Wait briefly for at least one input turn before replaying scripted server turns
        try:
            await asyncio.wait_for(self._input_received.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            return
        while self._messages:
            yield self._messages.pop(0)


class _FakeGenAIClient:
    """Fake google-genai client supporting scripted sessions and transient connect failure."""

    def __init__(self, sessions: list[Any]) -> None:
        self._sessions = list(sessions)
        self.connect_calls: list[dict[str, Any]] = []
        self.aio = SimpleNamespace(live=SimpleNamespace(connect=self._connect))

    @asynccontextmanager
    async def _connect(self, *, model: str, config: Any):
        self.connect_calls.append({"model": model, "config": config})
        nxt = self._sessions.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        yield nxt


def _seed_user(db_path: Path, *, email: str, role: UserRole, retailers: list[str] | None = None) -> User:
    cfg = Settings(_env_file=None, data_backend="sqlite", sqlite_db_path=str(db_path))
    bundle = create_persistence_bundle(cfg)
    bundle.initialize()
    try:
        return bundle.operational.create_user(
            User(
                name=f"User {email}",
                email=email,
                auth_identifier=f"local:{email}",
                password_hash=hash_password("VoicePass#2026"),
                role=role,
                assigned_distributor="dist_01",
                assigned_retailer_ids=retailers or [],
            )
        )
    finally:
        bundle.close()


# ---------------------------------------------------------------------------
# 1. Keyless ADC Vertex AI Client Factory & LiveConnectConfig Tests
# ---------------------------------------------------------------------------
def test_create_genai_client_defaults_to_vertexai_keyless_adc() -> None:
    cfg = Settings(_env_file=None)
    with patch("app.agent.gemini_client.genai.Client") as mock_cls:
        create_genai_client(cfg, for_text=False)
        mock_cls.assert_called_once_with(
            vertexai=True,
            project="khaatavoice-prod",
            location="us-central1",
        )

    # Text calls use google_cloud_text_location ("global")
    with patch("app.agent.gemini_client.genai.Client") as mock_cls:
        create_genai_client(cfg, for_text=True)
        mock_cls.assert_called_once_with(
            vertexai=True,
            project="khaatavoice-prod",
            location="global",
        )

    # Optional ai_studio fallback
    ai_cfg = Settings(_env_file=None, gemini_provider="ai_studio", gemini_api_key="test-key")
    with patch("app.agent.gemini_client.genai.Client") as mock_cls:
        create_genai_client(ai_cfg)
        mock_cls.assert_called_once_with(api_key="test-key")

    # Missing key in ai_studio raises ConfigurationError
    bad_cfg = Settings(_env_file=None, gemini_provider="ai_studio", gemini_api_key=None)
    with pytest.raises(ConfigurationError):
        create_genai_client(bad_cfg)


def test_live_config_and_multilingual_prompt_include_vad_bargein_and_9_tools() -> None:
    cfg = Settings(_env_file=None)
    rep = User(
        name="Ravi Kumar",
        email="ravi@dist.in",
        auth_identifier="local:ravi",
        role=UserRole.FIELD_REPRESENTATIVE,
        assigned_distributor="dist_01",
        assigned_retailer_ids=["KV-RET-001"],
    )
    adapter, _ = _make_adapter()
    prompt = build_system_instruction(user=rep, assigned_retailers=adapter.list_retailers())
    assert "Hinglish" in prompt and "Tanglish" in prompt
    assert "Kumar Stores" in prompt
    assert "READ -> CONFIRM -> ACT" in prompt
    assert "request_committed_amendment" in prompt
    assert "search_products" in prompt
    assert "list_my_transactions" in prompt

    live_cfg = build_live_connect_config(settings=cfg, system_instruction=prompt)
    assert len(live_cfg.tools[0].function_declarations) == 9
    assert live_cfg.input_audio_transcription is not None
    assert live_cfg.output_audio_transcription is not None
    assert live_cfg.realtime_input_config.automatic_activity_detection.disabled is False


# ---------------------------------------------------------------------------
# 2. GeminiLiveBridge End-to-End Streaming, Governed Tooling & Telemetry
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_gemini_live_bridge_streams_audio_governs_tools_and_records_telemetry(tmp_path: Path) -> None:
    db_file = tmp_path / "f08_bridge.db"
    rep = _seed_user(db_file, email="rep@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    adapter, _ = _make_adapter()
    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        gemini_live_max_reconnects=1,
    )
    persistence = create_persistence_bundle(cfg)
    persistence.initialize()

    try:
        gateway = GovernanceAgentGateway(persistence=persistence, erp=adapter, settings=cfg)
        session = gateway.session_service.create_session(user=rep)

        # Scripted live server turns:
        # 1) Valid governed tool call: get_retailer_ledger("KV-RET-001")
        # 2) Unauthorized hallucinated tool call: override_credit_limit -> MUST be blocked by Governance Gateway!
        # 3) Server-side barge-in interruption + audio_out + output_transcription + usage_metadata + turn_complete
        script = [
            SimpleNamespace(
                tool_call=SimpleNamespace(
                    function_calls=[
                        SimpleNamespace(id="fc_1", name="get_retailer_ledger", args={"retailer_id": "KV-RET-001"})
                    ]
                ),
                server_content=None,
                usage_metadata=None,
            ),
            SimpleNamespace(
                tool_call=SimpleNamespace(
                    function_calls=[
                        SimpleNamespace(id="fc_2", name="override_credit_limit", args={"credit_limit": 999999})
                    ]
                ),
                server_content=None,
                usage_metadata=None,
            ),
            SimpleNamespace(
                tool_call=None,
                usage_metadata=SimpleNamespace(
                    prompt_token_count=120,
                    response_token_count=45,
                    total_token_count=165,
                ),
                server_content=SimpleNamespace(
                    interrupted=True,
                    input_transcription=SimpleNamespace(text="Kumar Stores ka balance batao"),
                    output_transcription=SimpleNamespace(text="Kumar Stores ka balance ₹18,500 hai."),
                    model_turn=SimpleNamespace(
                        parts=[
                            SimpleNamespace(
                                inline_data=SimpleNamespace(
                                    data=b"\x00\x01" * 2400,  # 4800 bytes = 0.1s at 24 kHz 16-bit PCM
                                    mime_type="audio/pcm;rate=24000",
                                )
                            )
                        ]
                    ),
                    turn_complete=True,
                ),
            ),
        ]

        # Test reconnect recovery: first connect fails transiently, second succeeds!
        fake_session = _FakeLiveSession(script)
        fake_client = _FakeGenAIClient([RuntimeError("transient network drop"), fake_session])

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
        )
        await bridge.start()
        try:
            await asyncio.wait_for(ready_ev.wait(), timeout=5.0)
            # Stream 3200 bytes (0.1s of 16 kHz 16-bit PCM) + Hinglish text turn
            await bridge.send_audio_pcm(b"\x01\x02" * 1600)
            await bridge.send_text_turn("Kumar Stores ka balance batao")
            await asyncio.wait_for(done_ev.wait(), timeout=5.0)
        finally:
            await bridge.stop()

        # Verify reconnect recovery worked
        assert len(fake_client.connect_calls) == 2
        assert bridge.telemetry.retry_count == 1

        # Verify governed tool responses sent back to Gemini
        assert len(fake_session.sent_tool_responses) == 2
        resp_ledger = fake_session.sent_tool_responses[0]
        assert resp_ledger.name == "get_retailer_ledger"
        assert resp_ledger.response["ok"] is True
        assert resp_ledger.response["data"]["outstanding_balance"] == "18500.00"

        resp_blocked = fake_session.sent_tool_responses[1]
        assert resp_blocked.name == "override_credit_limit"
        assert resp_blocked.response["ok"] is False
        assert resp_blocked.response["error_code"] == "TOOL_NOT_ALLOWED"

        # Verify downstream frames emitted
        types_emitted = [e["type"] for e in emitted]
        assert "error" in types_emitted  # transient reconnect warning
        assert "session_ready" in types_emitted
        assert "tool_call" in types_emitted
        assert "interrupted" in types_emitted
        assert "audio_out" in types_emitted
        assert "turn_complete" in types_emitted

        # Verify real measured telemetry persisted onto AgentSession
        updated_session = gateway.session_service.get_session(session_id=session.id, user=rep)
        usage = updated_session.context_metadata["usage_telemetry"]
        assert usage["audio_input_seconds"] == 0.1
        assert usage["audio_output_seconds"] == 0.1
        assert usage["input_tokens"] == 120
        assert usage["output_tokens"] == 45
        assert usage["tool_call_count"] == 2
        assert usage["interruption_count"] == 1
        assert usage["measurement_type"] == "MEASURED"

        # Verify deterministic voice note-prompt guard blocks skipping/cheating until agent asks & turn completes
        blocked1 = bridge._check_voice_note_guard(
            "draft_or_update_transaction", {"retailer_id": "KV-RET-001", "cash_received": 1000}
        )
        assert blocked1 is not None and blocked1["error_code"] == "NOTE_NOT_COLLECTED"

        # Immediately passing note_declined=True without completing a spoken question turn is STILL blocked
        blocked2 = bridge._check_voice_note_guard(
            "draft_or_update_transaction",
            {"retailer_id": "KV-RET-001", "cash_received": 1000, "note_declined": True},
        )
        assert blocked2 is not None and blocked2["error_code"] == "NOTE_NOT_COLLECTED"

        # Once agent finishes asking (turns_completed increments), explicit decline or spoken note succeeds
        bridge._telemetry.turns_completed += 1
        assert (
            bridge._check_voice_note_guard(
                "draft_or_update_transaction",
                {"retailer_id": "KV-RET-001", "cash_received": 1000, "note_declined": True},
            )
            is None
        )
        assert (
            bridge._check_voice_note_guard(
                "draft_or_update_transaction",
                {"retailer_id": "KV-RET-001", "cash_received": 1000, "notes": "Deliver by 5 PM"},
            )
            is None
        )
    finally:
        persistence.close()


# ---------------------------------------------------------------------------
# 3. WebSocket Authentication, Ownership & Live Config Endpoint Tests
# ---------------------------------------------------------------------------
def test_voice_websocket_auth_and_live_config_endpoint(tmp_path: Path) -> None:
    db_file = tmp_path / "f08_ws.db"
    _seed_user(db_file, email="rep1@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])
    _seed_user(db_file, email="rep2@dist.in", role=UserRole.FIELD_REPRESENTATIVE, retailers=["KV-RET-001"])

    adapter, _ = _make_adapter()
    fake_session = _FakeLiveSession([])
    fake_client = _FakeGenAIClient([fake_session])

    cfg = Settings(
        _env_file=None,
        data_backend="sqlite",
        sqlite_db_path=str(db_file),
        jwt_secret_key="f08-ws-secret-key-at-least-32-bytes-long",
        gemini_api_key="must-never-leak-to-client",
    )
    app = create_app(settings=cfg, erp_override=adapter, genai_client_override=fake_client)

    with TestClient(app) as client:
        rep1_tok = client.post(
            "/api/v1/auth/login", json={"email": "rep1@dist.in", "password": "VoicePass#2026"}
        ).json()["access_token"]
        rep2_tok = client.post(
            "/api/v1/auth/login", json={"email": "rep2@dist.in", "password": "VoicePass#2026"}
        ).json()["access_token"]

        # GET /api/v1/agent/live/config -> non-secret audio & Vertex AI metadata
        r_cfg = client.get("/api/v1/agent/live/config", headers={"Authorization": f"Bearer {rep1_tok}"})
        assert r_cfg.status_code == 200
        assert r_cfg.json()["provider"] == "vertexai"
        assert r_cfg.json()["auth_mode"] == "ADC_KEYLESS"
        assert r_cfg.json()["input_audio_format"]["sample_rate"] == 16000
        assert r_cfg.json()["output_audio_format"]["sample_rate"] == 24000
        assert "must-never-leak-to-client" not in r_cfg.text

        ses_id = client.post(
            "/api/v1/agent/sessions",
            headers={"Authorization": f"Bearer {rep1_tok}"},
            json={},
        ).json()["id"]

        # 1. Missing token -> WS rejected (4401)
        with pytest.raises(Exception):
            with client.websocket_connect(f"/ws/v1/agent/sessions/{ses_id}") as ws:
                ws.receive_json()

        # 2. Rep2 attempting to attach to Rep1's session -> WS rejected (4403)
        with pytest.raises(Exception):
            with client.websocket_connect(f"/ws/v1/agent/sessions/{ses_id}?token={rep2_tok}") as ws:
                ws.receive_json()

        # 3. Valid Rep1 connects -> receives session_ready & ping/pong works!
        with client.websocket_connect(f"/ws/v1/agent/sessions/{ses_id}?token={rep1_tok}") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "session_ready"
            assert ready["session_id"] == ses_id
            assert ready["input_sample_rate"] == 16000

            ws.send_json({"type": "ping"})
            pong = ws.receive_json()
            assert pong["type"] == "pong"

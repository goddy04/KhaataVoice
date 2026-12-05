"""Authenticated Bidirectional WebSocket Audio/Session Gateway (Section D.2 & G).

Endpoints:
- GET /api/v1/agent/live/config                 (Non-secret audio & model metadata)
- WS  /ws/v1/agent/sessions/{session_id}        (Bidirectional 16 kHz PCM <-> Gemini Live)

No Gemini or GCP credentials are ever sent to the client.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect

from app.agent.audio_resilience import VAD_PROFILES, VOICE_DEMO_SCENARIOS
from app.agent.governance_gateway import GovernanceAgentGateway
from app.agent.live_bridge import GeminiLiveBridge
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    EntityNotFoundError,
    InvalidStateTransitionError,
)
from app.models.entities import User
from app.models.enums import UserStatus
from app.security.dependencies import get_current_user
from app.security.jwt_tokens import decode_access_token
from app.security.rbac import Permission, has_permission

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Voice Streaming Gateway"])


@router.get("/api/v1/agent/live/config", summary="Get non-secret real-time voice streaming configuration")
def get_live_voice_config(
    request: Request,
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    settings = request.app.state.settings
    return {
        "provider": settings.gemini_provider,
        "auth_mode": "ADC_KEYLESS" if settings.gemini_provider == "vertexai" else "API_KEY",
        "live_model": settings.gemini_live_model,
        "voice_name": settings.gemini_voice_name,
        "input_audio_format": {
            "encoding": "PCM_S16LE",
            "sample_rate": settings.audio_input_sample_rate,
            "channels": 1,
            "mime_type": f"audio/pcm;rate={settings.audio_input_sample_rate}",
        },
        "output_audio_format": {
            "encoding": "PCM_S16LE",
            "sample_rate": settings.audio_output_sample_rate,
            "channels": 1,
            "mime_type": f"audio/pcm;rate={settings.audio_output_sample_rate}",
        },
        "default_vad_profile": settings.gemini_default_vad_profile,
        "vad_profiles": {k: v.to_dict() for k, v in VAD_PROFILES.items()},
        "ws_path_template": "/ws/v1/agent/sessions/{session_id}",
    }


@router.get("/api/v1/agent/voice/scenarios", summary="List repeatable noisy Hinglish/Tanglish demo scenarios")
def list_voice_demo_scenarios(_user: User = Depends(get_current_user)) -> dict[str, Any]:
    return {
        "count": len(VOICE_DEMO_SCENARIOS),
        "vad_profiles": {k: v.to_dict() for k, v in VAD_PROFILES.items()},
        "scenarios": VOICE_DEMO_SCENARIOS,
    }


@router.get("/api/v1/agent/voice/benchmark", summary="Return latest measured noisy voice benchmark report")
def get_voice_benchmark_report(_user: User = Depends(get_current_user)) -> dict[str, Any]:
    report_path = Path(__file__).resolve().parents[4] / "docs" / "voice_benchmark_latest.json"
    if not report_path.exists():
        return {
            "status": "not_run",
            "message": "No voice benchmark report found yet. Execute backend/scripts/run_voice_benchmark.py.",
        }
    return json.loads(report_path.read_text(encoding="utf-8"))


def _extract_ws_token(websocket: WebSocket) -> str | None:
    token = websocket.query_params.get("token")
    if token:
        return token.strip()
    auth_header = websocket.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return None


async def _authenticate_ws(websocket: WebSocket, session_id: str) -> tuple[User, GovernanceAgentGateway]:
    app = websocket.app
    settings = app.state.settings
    persistence = getattr(app.state, "persistence", None)
    erp = getattr(app.state, "erp", None)
    if persistence is None or erp is None:
        raise InvalidStateTransitionError("Backend persistence or ERP adapter unavailable")

    token = _extract_ws_token(websocket)
    if not token:
        raise AuthenticationError("Missing Bearer token")

    payload = decode_access_token(token, settings)
    if persistence.operational.is_token_revoked(payload.jti):
        raise AuthenticationError("Access token has been revoked")

    user = persistence.operational.get_user(payload.sub)
    if user is None:
        raise AuthenticationError("Authenticated user no longer exists")
    if user.status != UserStatus.ACTIVE:
        raise AuthorizationError(f"User account is {user.status.value.lower()}")
    if not has_permission(user, Permission.AGENT_SESSION_USE):
        raise AuthorizationError("Role is not authorized for voice sessions")

    gateway = GovernanceAgentGateway(
        persistence=persistence,
        erp=erp,
        settings=settings,
        audit_service=getattr(app.state, "audit_service", None),
    )
    # Verify session exists, is owned by user, and is open/unexpired
    gateway.session_service.require_active_owned_session(session_id=session_id, user=user)
    return user, gateway


@router.websocket("/ws/v1/agent/sessions/{session_id}")
async def voice_session_ws(websocket: WebSocket, session_id: str) -> None:
    """Bidirectional WebSocket bridging 16 kHz PCM browser audio <-> Vertex AI Gemini Live."""
    try:
        user, gateway = await _authenticate_ws(websocket, session_id)
    except AuthenticationError as exc:
        await websocket.close(code=4401, reason=exc.message[:120])
        return
    except AuthorizationError as exc:
        await websocket.close(code=4403, reason=exc.message[:120])
        return
    except EntityNotFoundError as exc:
        await websocket.close(code=4404, reason=exc.message[:120])
        return
    except InvalidStateTransitionError as exc:
        await websocket.close(code=4409, reason=exc.message[:120])
        return
    except Exception as exc:
        logger.error("Unexpected WebSocket auth error: %s", exc)
        await websocket.close(code=1011, reason="Server initialization error")
        return

    await websocket.accept()

    send_lock = asyncio.Lock()

    async def emit_json(payload: dict[str, Any]) -> None:
        async with send_lock:
            try:
                await websocket.send_json(payload)
            except Exception:
                pass

    vad_profile = websocket.query_params.get("vad_profile") or websocket.app.state.settings.gemini_default_vad_profile
    bridge = GeminiLiveBridge(
        session_id=session_id,
        actor=user,
        gateway=gateway,
        settings=websocket.app.state.settings,
        emit=emit_json,
        genai_client=getattr(websocket.app.state, "genai_client_override", None),
        vad_profile=vad_profile,
    )

    try:
        await bridge.start()
        while True:
            message = await websocket.receive()
            msg_type = message.get("type")
            if msg_type == "websocket.disconnect":
                break

            raw_bytes = message.get("bytes")
            if raw_bytes:
                await bridge.send_audio_pcm(raw_bytes)
                continue

            raw_text = message.get("text")
            if not raw_text:
                continue

            try:
                frame = json.loads(raw_text)
            except json.JSONDecodeError:
                await emit_json(
                    {"type": "error", "code": "INVALID_JSON", "message": "Malformed JSON frame", "recoverable": True}
                )
                continue

            kind = frame.get("type")
            if kind == "ping":
                await emit_json({"type": "pong"})
            elif kind == "audio_chunk":
                b64 = frame.get("data_b64")
                if b64:
                    try:
                        await bridge.send_audio_pcm(base64.b64decode(b64))
                    except Exception:
                        await emit_json(
                            {"type": "error", "code": "INVALID_AUDIO_B64", "message": "Invalid base64 audio", "recoverable": True}
                        )
            elif kind == "audio_stream_end":
                await bridge.send_audio_stream_end()
            elif kind == "text_turn":
                text_val = str(frame.get("text") or "").strip()
                if text_val:
                    await bridge.send_text_turn(text_val)
            elif kind == "barge_in":
                await bridge.signal_barge_in()
            else:
                await emit_json(
                    {
                        "type": "error",
                        "code": "UNKNOWN_FRAME_TYPE",
                        "message": f"Unsupported frame type '{kind}'",
                        "recoverable": True,
                    }
                )
    except WebSocketDisconnect:
        logger.info("Voice WebSocket disconnected cleanly for session %s", session_id)
    except Exception as exc:
        logger.warning("Voice WebSocket error for session %s: %s", session_id, exc)
    finally:
        await bridge.stop()

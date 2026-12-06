"""Safe read-only live Vertex AI Gemini Live + Governance Gateway + Odoo 19.0 verification CLI.

Sends a Hinglish query ("Kumar Stores ka outstanding balance aur credit limit check karo")
to live `gemini-live-2.5-flash-native-audio` (Vertex AI keyless ADC), intercepts Gemini's
live `get_retailer_ledger` tool call through `GovernanceAgentGateway` against your live
Odoo 19.0 ERP, and prints the spoken transcript, audio output bytes, and measured token usage.

Zero mutations are performed on Odoo ERP.

Usage:
    python backend/scripts/verify_gemini_live.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agent.governance_gateway import GovernanceAgentGateway
from app.agent.live_bridge import GeminiLiveBridge
from app.core.config import get_settings
from app.erp.factory import create_erp_adapter
from app.models.entities import User
from app.models.enums import UserRole
from app.persistence.factory import create_persistence_bundle


async def run_live_check() -> int:
    settings = get_settings()
    erp = create_erp_adapter(settings)
    if erp is None:
        print(json.dumps({"error": "Odoo ERP not configured in .env"}, indent=2))
        return 1

    # Use isolated temporary SQLite session store so verification leaves Firestore clean
    with tempfile.TemporaryDirectory() as tmpdir:
        test_settings = settings.model_copy(
            update={"data_backend": "sqlite", "sqlite_db_path": str(Path(tmpdir) / "live_verify.db")}
        )
        persistence = create_persistence_bundle(test_settings)
        persistence.initialize()
        try:
            rep = persistence.operational.create_user(
                User(
                    name="Ravi Field Rep",
                    email="verify.rep@khaatavoice.in",
                    auth_identifier="verify:rep",
                    role=UserRole.FIELD_REPRESENTATIVE,
                    assigned_distributor="dist_01",
                    assigned_retailer_ids=["KV-RET-001", "KV-RET-003"],
                )
            )
            gateway = GovernanceAgentGateway(
                persistence=persistence,
                erp=erp,
                settings=test_settings,
            )
            session = gateway.session_service.create_session(user=rep, channel="cli_live_verify")

            events: list[dict] = []
            ready_event = asyncio.Event()
            done_event = asyncio.Event()
            audio_chunks = 0
            agent_transcripts: list[str] = []
            tool_calls: list[dict] = []

            async def on_emit(payload: dict) -> None:
                nonlocal audio_chunks
                ev_type = payload.get("type")
                if ev_type == "session_ready":
                    ready_event.set()
                elif ev_type == "audio_out":
                    audio_chunks += 1
                elif ev_type == "tool_call":
                    tool_calls.append(
                        {
                            "tool_name": payload.get("tool_name"),
                            "arguments": payload.get("arguments"),
                            "ok": payload.get("result", {}).get("ok"),
                        }
                    )
                elif ev_type == "transcript" and payload.get("speaker") == "agent" and payload.get("final"):
                    agent_transcripts.append(payload.get("text", ""))
                elif ev_type == "turn_complete":
                    if audio_chunks > 0 or agent_transcripts:
                        done_event.set()
                elif ev_type == "error":
                    events.append(payload)
                    if not payload.get("recoverable"):
                        done_event.set()

            bridge = GeminiLiveBridge(
                session_id=session.id,
                actor=rep,
                gateway=gateway,
                settings=test_settings,
                emit=on_emit,
            )
            await bridge.start()
            try:
                await asyncio.wait_for(ready_event.wait(), timeout=20.0)
                await bridge.send_text_turn(
                    "Kumar Stores (KV-RET-001) ka current outstanding balance aur credit limit check karo."
                )
                await asyncio.wait_for(done_event.wait(), timeout=30.0)
            finally:
                await bridge.stop()

            summary = {
                "provider": test_settings.gemini_provider,
                "project": test_settings.google_cloud_project,
                "location": test_settings.google_cloud_location,
                "model": test_settings.gemini_live_model,
                "auth_mode": "ADC_KEYLESS" if test_settings.gemini_provider == "vertexai" else "API_KEY",
                "tool_calls_executed": tool_calls,
                "agent_spoken_transcript": " ".join(agent_transcripts).strip(),
                "audio_output_chunks": audio_chunks,
                "usage_telemetry": bridge.telemetry.to_dict(),
                "errors": events,
            }
            print(json.dumps(summary, indent=2))
            return 0 if (tool_calls and audio_chunks > 0 and not events) else 1
        finally:
            persistence.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_live_check()))

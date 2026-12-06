"""Real-time bidirectional Gemini Live API bridge wired strictly onto GovernanceAgentGateway.

Handles:
- 16 kHz PCM upstream audio streaming & 24 kHz PCM downstream audio streaming
- Real-time input/output audio transcription persisted into AgentSession
- Governed tool calling via `GovernanceAgentGateway.execute_tool_async()`
- Native server-side barge-in interruption forwarding (`interrupted` event)
- Bounded reconnection using `session_resumption` handles
- Measured per-session AI/audio usage telemetry persistence for F10 Unit Economics
"""

from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from google.genai import types

from app.agent.audio_resilience import AudioSignalMonitor, get_vad_profile
from app.agent.gemini_client import build_live_connect_config, create_genai_client
from app.agent.governance_gateway import GovernanceAgentGateway
from app.agent.prompts import build_system_instruction
from app.core.config import Settings
from app.models.entities import User, utc_now
from app.models.enums import SessionState

logger = logging.getLogger(__name__)

EmitCallback = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class SessionUsageTelemetry:
    """Measured real-time AI and audio usage metrics captured during a Gemini Live session."""

    model_identifier: str
    input_sample_rate: int = 16000
    output_sample_rate: int = 24000
    audio_input_bytes: int = 0
    audio_output_bytes: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    retry_count: int = 0
    interruption_count: int = 0
    tool_call_count: int = 0
    turns_completed: int = 0
    measurement_type: str = "MEASURED"
    updated_at: str = field(default_factory=lambda: utc_now().isoformat())

    @property
    def audio_input_seconds(self) -> float:
        # 16-bit mono PCM = 2 bytes per sample
        return round(self.audio_input_bytes / (self.input_sample_rate * 2), 3)

    @property
    def audio_output_seconds(self) -> float:
        return round(self.audio_output_bytes / (self.output_sample_rate * 2), 3)

    def record_usage_metadata(self, usage_meta: Any) -> None:
        if usage_meta is None:
            return
        prompt_tok = getattr(usage_meta, "prompt_token_count", None) or 0
        resp_tok = getattr(usage_meta, "response_token_count", None) or 0
        total_tok = getattr(usage_meta, "total_token_count", None) or (prompt_tok + resp_tok)
        # Vertex Live reports cumulative or per-turn usage; accumulate conservatively when newer turn
        self.input_tokens = max(self.input_tokens, int(prompt_tok))
        self.output_tokens += int(resp_tok)
        self.total_tokens = max(self.total_tokens, self.input_tokens + self.output_tokens, int(total_tok))
        self.updated_at = utc_now().isoformat()

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_identifier": self.model_identifier,
            "audio_input_seconds": self.audio_input_seconds,
            "audio_output_seconds": self.audio_output_seconds,
            "audio_input_bytes": self.audio_input_bytes,
            "audio_output_bytes": self.audio_output_bytes,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "retry_count": self.retry_count,
            "interruption_count": self.interruption_count,
            "tool_call_count": self.tool_call_count,
            "turns_completed": self.turns_completed,
            "measurement_type": self.measurement_type,
            "updated_at": self.updated_at,
        }


class GeminiLiveBridge:
    """Bridges client WebSocket frames <-> Vertex AI Gemini Live <-> GovernanceAgentGateway."""

    def __init__(
        self,
        *,
        session_id: str,
        actor: User,
        gateway: GovernanceAgentGateway,
        settings: Settings,
        emit: EmitCallback,
        genai_client: Any | None = None,
        vad_profile: str | None = None,
    ) -> None:
        self._session_id = session_id
        self._actor = actor
        self._gateway = gateway
        self._settings = settings
        self._emit = emit
        self._client = genai_client or create_genai_client(settings, for_text=False)
        self._vad_profile = get_vad_profile(vad_profile or settings.gemini_default_vad_profile)
        self._signal_monitor = AudioSignalMonitor(
            vad_profile=self._vad_profile.name,
            sample_rate=settings.audio_input_sample_rate,
        )
        self._last_audio_quality: dict[str, Any] | None = None
        self._telemetry = SessionUsageTelemetry(
            model_identifier=settings.gemini_live_model,
            input_sample_rate=settings.audio_input_sample_rate,
            output_sample_rate=settings.audio_output_sample_rate,
        )
        self._input_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._stop_event = asyncio.Event()
        self._resumption_handle: str | None = None
        self._run_task: asyncio.Task[None] | None = None
        self._pending_input_transcript: list[str] = []
        self._pending_output_transcript: list[str] = []
        self._user_utterance_counter: int = 0
        self._in_user_speech_turn: bool = False
        self._note_prompt_turn_seq: int | None = None
        self._note_prompt_agent_turns: int | None = None
        self._enforce_note_prompt: bool = True

    @property
    def telemetry(self) -> SessionUsageTelemetry:
        return self._telemetry

    def _build_grounded_prompt(self) -> str:
        assigned = []
        recent_txns = []
        try:
            all_retailers = self._gateway._erp.list_retailers(limit=100)
            allowed_ids = set(self._actor.assigned_retailer_ids)
            assigned = [
                r
                for r in all_retailers
                if (not allowed_ids) or (r.id in allowed_ids) or (r.external_erp_id in allowed_ids)
            ]
        except Exception as exc:
            logger.warning("Could not prefetch assigned retailers for system prompt: %s", exc)
        try:
            recent_txns = self._gateway._persistence.operational.list_transactions(
                representative_id=self._actor.id, limit=12
            )
        except Exception as exc:
            logger.warning("Could not prefetch recent transactions for system prompt: %s", exc)
        return build_system_instruction(
            user=self._actor,
            assigned_retailers=assigned,
            recent_transactions=recent_txns,
        )

    def _persist_telemetry(self) -> None:
        try:
            session = self._gateway.session_service.get_session(
                session_id=self._session_id, user=self._actor
            )
            self._gateway.session_service.transition_state(
                session=session,
                new_state=session.session_status,
                metadata_updates={"usage_telemetry": self._telemetry.to_dict()},
            )
        except Exception as exc:
            logger.warning("Non-fatal error persisting live usage telemetry: %s", exc)

    def _flush_transcript(self, speaker: str, buffer: list[str], *, interrupted: bool = False) -> str:
        text = "".join(buffer).strip()
        buffer.clear()
        if text:
            try:
                session = self._gateway.session_service.get_session(
                    session_id=self._session_id, user=self._actor
                )
                self._gateway.session_service.append_transcript(
                    session=session,
                    speaker=speaker,
                    text=text,
                    interrupted=interrupted,
                )
            except Exception as exc:
                logger.warning("Non-fatal error persisting transcript turn: %s", exc)
        return text

    async def start(self) -> None:
        self._run_task = asyncio.create_task(self._session_loop(), name=f"gemini-live-{self._session_id}")

    async def stop(self) -> None:
        self._stop_event.set()
        await self._input_queue.put({"type": "_stop"})
        if self._run_task is not None:
            try:
                await asyncio.wait_for(self._run_task, timeout=5.0)
            except asyncio.TimeoutError:
                self._run_task.cancel()
        self._persist_telemetry()

    def _record_barge_in_event(self, *, reason: str, interrupted_text: str) -> dict[str, Any]:
        event_record: dict[str, Any] = {
            "timestamp": utc_now().isoformat(),
            "reason": reason,
            "interrupted_agent_text": interrupted_text,
            "vad_profile": self._vad_profile.name,
            "audio_quality": self._last_audio_quality,
            "transaction_version_at_interrupt": None,
        }
        try:
            ses = self._gateway.session_service.get_session(
                session_id=self._session_id, user=self._actor
            )
            event_record["transaction_version_at_interrupt"] = ses.context_metadata.get(
                "transaction_version"
            )
            events = list(ses.context_metadata.get("barge_in_events") or [])
            events.append(event_record)
            self._gateway.session_service.transition_state(
                session=ses,
                new_state=SessionState.LISTENING,
                metadata_updates={"barge_in_events": events[-30:]},
            )
        except Exception as exc:
            logger.warning("Non-fatal error recording barge_in_event: %s", exc)
        return event_record

    async def send_audio_pcm(self, pcm_bytes: bytes) -> None:
        if not pcm_bytes or self._stop_event.is_set():
            return
        self._telemetry.audio_input_bytes += len(pcm_bytes)
        quality = self._signal_monitor.process_chunk(pcm_bytes)
        self._last_audio_quality = quality
        if self._signal_monitor.should_emit_update(min_interval_seconds=0.5):
            await self._emit({"type": "audio_quality", **quality})
        await self._input_queue.put({"type": "audio_pcm", "data": pcm_bytes})

    async def send_audio_stream_end(self) -> None:
        if self._stop_event.is_set():
            return
        await self._input_queue.put({"type": "audio_stream_end"})

    async def send_text_turn(self, text: str) -> None:
        if not text.strip() or self._stop_event.is_set():
            return
        await self._input_queue.put({"type": "text_turn", "text": text.strip()})

    async def signal_barge_in(self) -> None:
        self._telemetry.interruption_count += 1
        interrupted_text = self._flush_transcript(
            "agent", self._pending_output_transcript, interrupted=True
        )
        record = self._record_barge_in_event(
            reason="client_barge_in", interrupted_text=interrupted_text
        )
        await self._emit({"type": "interrupted", "reason": "client_barge_in", "barge_in": record})
        await self._emit({"type": "state_change", "state": SessionState.LISTENING.value})

    async def _sender_loop(self, live_session: Any) -> None:
        mime = f"audio/pcm;rate={self._settings.audio_input_sample_rate}"
        while not self._stop_event.is_set():
            item = await self._input_queue.get()
            kind = item.get("type")
            if kind == "_stop":
                return
            if kind == "audio_pcm":
                await live_session.send_realtime_input(
                    audio=types.Blob(data=item["data"], mime_type=mime)
                )
            elif kind == "audio_stream_end":
                await live_session.send_realtime_input(audio_stream_end=True)
            elif kind == "text_turn":
                text = item["text"]
                self._user_utterance_counter += 1
                self._in_user_speech_turn = False
                # Record representative text turn in session transcript
                try:
                    ses = self._gateway.session_service.get_session(
                        session_id=self._session_id, user=self._actor
                    )
                    self._gateway.session_service.append_transcript(
                        session=ses, speaker="representative", text=text
                    )
                except Exception:
                    pass
                await self._emit(
                    {"type": "transcript", "speaker": "representative", "source": "text", "text": text, "final": True}
                )
                await live_session.send_client_content(
                    turns=types.Content(role="user", parts=[types.Part(text=text)]),
                    turn_complete=True,
                )

    def _check_voice_note_guard(self, tool_name: str, tool_args: dict[str, Any]) -> dict[str, Any] | None:
        """Deterministically ensure Gemini asks the representative for an optional note before drafting."""
        if not self._enforce_note_prompt or tool_name != "draft_or_update_transaction":
            return None
        raw_note = str(tool_args.get("notes") or "").strip()
        note_declined = bool(tool_args.get("note_declined", False))

        # Allow updating an existing draft that already has a saved note without re-asking
        try:
            ses = self._gateway.session_service.get_session(
                session_id=self._session_id, user=self._actor
            )
            target_id = tool_args.get("transaction_id") or ses.current_transaction_id
            if target_id and not tool_args.get("start_new_transaction"):
                existing = self._gateway._persistence.operational.get_transaction(str(target_id))
                if existing is not None and existing.notes and not raw_note:
                    return None
        except Exception:
            pass

        if not raw_note and not note_declined:
            self._note_prompt_turn_seq = self._user_utterance_counter
            self._note_prompt_agent_turns = self._telemetry.turns_completed
            return {
                "ok": False,
                "error_code": "NOTE_NOT_COLLECTED",
                "error_message": (
                    "STOP! You have not asked the representative whether they want to add an optional note/reason yet. "
                    "End your tool calls NOW and ask the representative directly: "
                    "'Would you like to add any note or reason for this entry, or leave it blank?' "
                    "Wait for their answer before calling draft_or_update_transaction again (pass their exact words in "
                    "`notes`, OR pass `note_declined=true` ONLY if they explicitly say leave it blank / no note)."
                ),
                "session_state": SessionState.NEEDS_CLARIFICATION.value,
            }

        if not raw_note and note_declined and (
            self._note_prompt_agent_turns is None
            or self._telemetry.turns_completed <= self._note_prompt_agent_turns
        ):
            self._note_prompt_turn_seq = self._user_utterance_counter
            self._note_prompt_agent_turns = self._telemetry.turns_completed
            return {
                "ok": False,
                "error_code": "NOTE_NOT_COLLECTED",
                "error_message": (
                    "STOP! You have not asked and waited for the representative's reply yet. Speak out loud and ask whether "
                    "they want to add an optional note/reason or leave it blank, then wait for their spoken answer!"
                ),
                "session_state": SessionState.NEEDS_CLARIFICATION.value,
            }

        self._note_prompt_turn_seq = None
        self._note_prompt_agent_turns = None
        return None

    async def _handle_tool_calls(self, live_session: Any, function_calls: list[Any]) -> None:
        function_responses: list[types.FunctionResponse] = []
        for fc in function_calls:
            tool_name = str(fc.name)
            tool_args = dict(fc.args or {})
            self._telemetry.tool_call_count += 1

            note_guard_block = self._check_voice_note_guard(tool_name, tool_args)
            if note_guard_block is not None:
                await self._emit(
                    {
                        "type": "tool_call",
                        "tool_call_id": getattr(fc, "id", None),
                        "tool_name": tool_name,
                        "arguments": tool_args,
                        "result": note_guard_block,
                    }
                )
                function_responses.append(
                    types.FunctionResponse(
                        id=getattr(fc, "id", None),
                        name=tool_name,
                        response=note_guard_block,
                    )
                )
                continue

            # Execute STRICTLY through GovernanceAgentGateway (never direct DB/ERP)
            result = await self._gateway.execute_tool_async(
                session_id=self._session_id,
                actor=self._actor,
                tool_name=tool_name,
                arguments=tool_args,
                raise_on_error=False,
            )

            await self._emit(
                {
                    "type": "tool_call",
                    "tool_call_id": getattr(fc, "id", None),
                    "tool_name": tool_name,
                    "arguments": tool_args,
                    "result": result.model_dump(mode="json"),
                }
            )
            await self._emit(
                {"type": "state_change", "state": result.session_state.value}
            )

            response_payload = (
                {"ok": True, "session_state": result.session_state.value, "data": result.data}
                if result.ok
                else {
                    "ok": False,
                    "error_code": result.error_code,
                    "error_message": result.error_message,
                    "session_state": result.session_state.value,
                }
            )
            function_responses.append(
                types.FunctionResponse(
                    id=getattr(fc, "id", None),
                    name=tool_name,
                    response=response_payload,
                )
            )

        await live_session.send_tool_response(function_responses=function_responses)

    async def _receiver_loop(self, live_session: Any) -> None:
        while not self._stop_event.is_set():
            got_any = False
            async for msg in live_session.receive():
                got_any = True
                if self._stop_event.is_set():
                    return

                # Capture session resumption token for transparent reconnect recovery
                resumption = getattr(msg, "session_resumption_update", None)
                if resumption and getattr(resumption, "new_handle", None):
                    self._resumption_handle = resumption.new_handle

                # Capture real measured token usage
                usage = getattr(msg, "usage_metadata", None)
                if usage is not None:
                    self._telemetry.record_usage_metadata(usage)

                # Governed tool call roundtrip
                tool_call = getattr(msg, "tool_call", None)
                if tool_call and getattr(tool_call, "function_calls", None):
                    await self._handle_tool_calls(live_session, list(tool_call.function_calls))
                    continue

                sc = getattr(msg, "server_content", None)
                if sc is None:
                    continue

                # Native server-side barge-in interruption detected by Gemini VAD
                if getattr(sc, "interrupted", False):
                    self._telemetry.interruption_count += 1
                    interrupted_text = self._flush_transcript(
                        "agent", self._pending_output_transcript, interrupted=True
                    )
                    record = self._record_barge_in_event(
                        reason="user_barge_in", interrupted_text=interrupted_text
                    )
                    await self._emit({"type": "interrupted", "reason": "user_barge_in", "barge_in": record})
                    await self._emit({"type": "state_change", "state": SessionState.LISTENING.value})

                # Live input speech transcription (representative Hinglish/Tanglish speech)
                in_tr = getattr(sc, "input_transcription", None)
                if in_tr and getattr(in_tr, "text", None):
                    if not self._in_user_speech_turn:
                        self._in_user_speech_turn = True
                        self._user_utterance_counter += 1
                    self._pending_input_transcript.append(in_tr.text)
                    await self._emit(
                        {
                            "type": "transcript",
                            "speaker": "representative",
                            "source": "mic",
                            "text": in_tr.text,
                            "final": False,
                        }
                    )

                # Live output speech transcription (agent spoken response)
                out_tr = getattr(sc, "output_transcription", None)
                if out_tr and getattr(out_tr, "text", None):
                    self._pending_output_transcript.append(out_tr.text)
                    await self._emit(
                        {
                            "type": "transcript",
                            "speaker": "agent",
                            "text": out_tr.text,
                            "final": False,
                        }
                    )

                # Model turn audio / text parts
                model_turn = getattr(sc, "model_turn", None)
                if model_turn and getattr(model_turn, "parts", None):
                    for part in model_turn.parts:
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            audio_bytes = inline.data
                            self._telemetry.audio_output_bytes += len(audio_bytes)
                            await self._emit(
                                {
                                    "type": "audio_out",
                                    "data_b64": base64.b64encode(audio_bytes).decode("ascii"),
                                    "mime_type": getattr(
                                        inline,
                                        "mime_type",
                                        f"audio/pcm;rate={self._settings.audio_output_sample_rate}",
                                    ),
                                }
                            )
                        elif getattr(part, "text", None):
                            self._pending_output_transcript.append(part.text)

                if getattr(sc, "turn_complete", False):
                    self._in_user_speech_turn = False
                    in_final = self._flush_transcript("representative", self._pending_input_transcript)
                    if in_final:
                        await self._emit(
                            {
                                "type": "transcript",
                                "speaker": "representative",
                                "source": "mic",
                                "text": in_final,
                                "final": True,
                            }
                        )
                    out_final = self._flush_transcript("agent", self._pending_output_transcript)
                    if out_final:
                        await self._emit(
                            {"type": "transcript", "speaker": "agent", "text": out_final, "final": True}
                        )
                    self._telemetry.turns_completed += 1
                    self._persist_telemetry()
                    await self._emit({"type": "turn_complete", "usage": self._telemetry.to_dict()})

            if not got_any:
                # Underlying stream closed cleanly
                return

    async def _session_loop(self) -> None:
        system_instruction = self._build_grounded_prompt()
        max_attempts = self._settings.gemini_live_max_reconnects + 1

        for attempt in range(1, max_attempts + 1):
            if self._stop_event.is_set():
                return
            live_config = build_live_connect_config(
                settings=self._settings,
                system_instruction=system_instruction,
                resumption_handle=self._resumption_handle,
                vad_profile=self._vad_profile.name,
            )
            try:
                async with self._client.aio.live.connect(
                    model=self._settings.gemini_live_model,
                    config=live_config,
                ) as live_session:
                    try:
                        ses = self._gateway.session_service.get_session(
                            session_id=self._session_id, user=self._actor
                        )
                        self._gateway.session_service.transition_state(
                            session=ses, new_state=SessionState.LISTENING
                        )
                    except Exception:
                        pass

                    await self._emit(
                        {
                            "type": "session_ready",
                            "session_id": self._session_id,
                            "model": self._settings.gemini_live_model,
                            "provider": self._settings.gemini_provider,
                            "input_sample_rate": self._settings.audio_input_sample_rate,
                            "output_sample_rate": self._settings.audio_output_sample_rate,
                            "vad_profile": self._vad_profile.name,
                            "state": SessionState.LISTENING.value,
                            "attempt": attempt,
                        }
                    )

                    sender = asyncio.create_task(self._sender_loop(live_session))
                    receiver = asyncio.create_task(self._receiver_loop(live_session))
                    done, pending = await asyncio.wait(
                        {sender, receiver},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                        try:
                            await task
                        except asyncio.CancelledError:
                            pass
                    for task in done:
                        exc = task.exception()
                        if exc is not None:
                            raise exc
                    return

            except asyncio.CancelledError:
                return
            except Exception as exc:
                self._telemetry.retry_count += 1
                recoverable = attempt < max_attempts and not self._stop_event.is_set()
                logger.warning(
                    "Gemini Live connection error (attempt %s/%s): %s",
                    attempt,
                    max_attempts,
                    exc,
                )
                await self._emit(
                    {
                        "type": "error",
                        "code": "GEMINI_LIVE_CONNECTION_ERROR",
                        "message": f"Voice AI connection interrupted: {exc}",
                        "recoverable": recoverable,
                        "attempt": attempt,
                    }
                )
                if not recoverable:
                    try:
                        ses = self._gateway.session_service.get_session(
                            session_id=self._session_id, user=self._actor
                        )
                        self._gateway.session_service.transition_state(
                            session=ses,
                            new_state=SessionState.FAILED,
                            metadata_updates={"usage_telemetry": self._telemetry.to_dict()},
                        )
                    except Exception:
                        pass
                    return
                await asyncio.sleep(min(1.5 * attempt, 3.0))

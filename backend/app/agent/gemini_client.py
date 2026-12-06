"""Official google-genai Client factory (Keyless Vertex AI ADC default) and LiveConnectConfig builder."""

from __future__ import annotations

from typing import Any

from google import genai
from google.genai import types

from app.agent.audio_resilience import get_vad_profile
from app.agent.tool_schemas import get_gemini_tool_declarations
from app.core.config import Settings
from app.core.exceptions import ConfigurationError


def create_genai_client(settings: Settings, *, for_text: bool = False) -> genai.Client:
    """Instantiate official `google-genai` Client.

    - `GEMINI_PROVIDER=vertexai` (default): initializes `genai.Client(vertexai=True, project=..., location=...)`
      using keyless Application Default Credentials (ADC) locally and the attached
      `khaatavoice-backend` Service Account on Cloud Run. Never reads hardcoded JSON key files.
    - `GEMINI_PROVIDER=ai_studio`: optional fallback using `GEMINI_API_KEY`.
    """
    if settings.gemini_provider == "vertexai":
        location = (
            settings.google_cloud_text_location if for_text else settings.google_cloud_location
        )
        return genai.Client(
            vertexai=True,
            project=settings.google_cloud_project,
            location=location,
        )

    if settings.gemini_provider == "ai_studio":
        if not settings.gemini_api_key:
            raise ConfigurationError(
                "GEMINI_API_KEY is required when GEMINI_PROVIDER=ai_studio"
            )
        return genai.Client(api_key=settings.gemini_api_key)

    raise ConfigurationError(f"Unsupported GEMINI_PROVIDER: {settings.gemini_provider}")


def _build_schema(param_spec: dict[str, Any]) -> types.Schema:
    type_map = {
        "OBJECT": types.Type.OBJECT,
        "STRING": types.Type.STRING,
        "NUMBER": types.Type.NUMBER,
        "INTEGER": types.Type.INTEGER,
        "BOOLEAN": types.Type.BOOLEAN,
        "ARRAY": types.Type.ARRAY,
    }
    schema_type = type_map[param_spec["type"]]
    props = None
    if "properties" in param_spec:
        props = {k: _build_schema(v) for k, v in param_spec["properties"].items()}
    items = _build_schema(param_spec["items"]) if "items" in param_spec else None
    return types.Schema(
        type=schema_type,
        description=param_spec.get("description"),
        enum=param_spec.get("enum"),
        properties=props,
        items=items,
        required=param_spec.get("required"),
    )


def build_gemini_tools() -> list[types.Tool]:
    """Convert allowlisted Governance Gateway tool contracts into google-genai `types.Tool` objects."""
    declarations = [
        types.FunctionDeclaration(
            name=spec["name"],
            description=spec["description"],
            parameters=_build_schema(spec["parameters"]),
        )
        for spec in get_gemini_tool_declarations()
    ]
    return [types.Tool(function_declarations=declarations)]


def build_live_connect_config(
    *,
    settings: Settings,
    system_instruction: str,
    resumption_handle: str | None = None,
    vad_profile: str | None = None,
) -> types.LiveConnectConfig:
    """Build verified Vertex AI Gemini LiveConnectConfig with native audio, VAD profile, and tools."""
    profile = get_vad_profile(vad_profile or settings.gemini_default_vad_profile)
    start_sens = getattr(types.StartSensitivity, profile.start_sensitivity)
    end_sens = getattr(types.EndSensitivity, profile.end_sensitivity)

    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(
                    voice_name=settings.gemini_voice_name,
                )
            )
        ),
        system_instruction=system_instruction,
        tools=build_gemini_tools(),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                disabled=False,
                start_of_speech_sensitivity=start_sens,
                end_of_speech_sensitivity=end_sens,
                prefix_padding_ms=profile.prefix_padding_ms,
                silence_duration_ms=profile.silence_duration_ms,
            ),
            activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,
        ),
        session_resumption=(
            types.SessionResumptionConfig(handle=resumption_handle)
            if resumption_handle
            else types.SessionResumptionConfig()
        ),
    )

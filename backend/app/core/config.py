"""Typed application configuration for KhaataVoice.

Defaults strictly to keyless GCP Application Default Credentials (ADC) for:
- Vertex AI (`google-genai` SDK with `vertexai=True`)
- Cloud Firestore (`google-cloud-firestore`)
- BigQuery (`google-cloud-bigquery`)

Never hardcodes any service-account JSON key file path or credential.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=str(_ROOT_ENV),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_env: Literal["development", "staging", "production", "test"] = "development"
    app_name: str = "KhaataVoice"
    app_version: str = "0.1.0"
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173,http://localhost:3000"

    # Persistence & Analytics Backend
    data_backend: Literal["gcp", "sqlite"] = "gcp"
    google_cloud_project: str = "khaatavoice-prod"
    firestore_database: str = "(default)"
    bigquery_dataset: str = "khaatavoice_audit"
    bigquery_location: str = "asia-south1"
    sqlite_db_path: str = "./data/khaatavoice_test.db"

    # Gemini / Vertex AI (keyless ADC default)
    gemini_provider: Literal["vertexai", "ai_studio"] = "vertexai"
    google_cloud_location: str = "us-central1"
    google_cloud_text_location: str = "global"
    gemini_live_model: str = "gemini-live-2.5-flash-native-audio"
    gemini_voice_name: str = "Aoede"
    gemini_default_vad_profile: Literal["quiet", "field_noisy", "high_traffic"] = "field_noisy"
    audio_input_sample_rate: int = 16000
    audio_output_sample_rate: int = 24000
    gemini_live_max_reconnects: int = 2
    gemini_api_key: str | None = Field(default=None, repr=False)

    # Live Odoo ERP Integration
    odoo_url: str = ""
    odoo_db: str = ""
    odoo_username: str = ""
    odoo_password: str = Field(default="", repr=False)
    odoo_timeout_seconds: int = 15

    # Auth / Security
    jwt_secret_key: str = Field(default="replace-with-strong-random-secret", repr=False)
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "khaatavoice-api"
    jwt_access_token_expire_minutes: int = 30
    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = 120
    auth_rate_limit_per_minute: int = 20
    confirmation_ttl_minutes: int = 15
    agent_session_ttl_minutes: int = 60
    agent_tool_timeout_seconds: int = 20
    jury_quick_login_enabled: bool = True

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        level = value.strip().upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if level not in allowed:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(allowed)}")
        return level

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def persistence_mode_label(self) -> str:
        """Explicit human/UI-facing badge label distinguishing live GCP vs offline test mode."""
        return "GCP_LIVE" if self.data_backend == "gcp" else "SQLITE_TEST"

    @property
    def odoo_configured(self) -> bool:
        return bool(self.odoo_url and self.odoo_db and self.odoo_username and self.odoo_password)

    def public_summary(self) -> dict[str, object]:
        """Return safe non-secret configuration summary for status/health endpoints."""
        return {
            "app_name": self.app_name,
            "app_version": self.app_version,
            "app_env": self.app_env,
            "data_backend": self.data_backend,
            "persistence_mode": self.persistence_mode_label,
            "gcp": {
                "project": self.google_cloud_project,
                "firestore_database": self.firestore_database,
                "bigquery_dataset": self.bigquery_dataset,
                "bigquery_location": self.bigquery_location,
                "auth_mode": "ADC_KEYLESS",
            },
            "gemini": {
                "provider": self.gemini_provider,
                "live_model": self.gemini_live_model,
                "voice_name": self.gemini_voice_name,
                "default_vad_profile": self.gemini_default_vad_profile,
                "location": self.google_cloud_location,
                "text_location": self.google_cloud_text_location,
                "audio_input_sample_rate": self.audio_input_sample_rate,
                "audio_output_sample_rate": self.audio_output_sample_rate,
                "auth_mode": "ADC_KEYLESS" if self.gemini_provider == "vertexai" else "API_KEY",
            },
            "erp": {
                "provider": "ODOO",
                "configured": self.odoo_configured,
                "integration_mode": "LIVE_ODOO_ERP" if self.odoo_configured else "UNCONFIGURED",
            },
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()

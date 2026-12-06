"""Structured JSON logging with automatic redaction of sensitive keys and patterns."""

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

REDACTED = "[REDACTED]"

SENSITIVE_KEY_FRAGMENTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
    "private_key",
)

SENSITIVE_MESSAGE_PATTERNS = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]+=*"),
    re.compile(r"(?i)(password|passwd|api_key|apikey|secret|token)(\s*[=:]\s*)([^\s,;\"']+)"),
]


def redact_value(key: str, value: Any) -> Any:
    """Recursively scrub sensitive keys from nested dict/list payloads."""
    lowered = key.lower()
    if any(fragment in lowered for fragment in SENSITIVE_KEY_FRAGMENTS):
        return REDACTED
    return redact_payload(value)


def redact_payload(payload: Any) -> Any:
    """Recursively scrub sensitive fields from dicts, lists, and strings."""
    if isinstance(payload, dict):
        return {str(k): redact_value(str(k), v) for k, v in payload.items()}
    if isinstance(payload, list):
        return [redact_payload(item) for item in payload]
    if isinstance(payload, str):
        return redact_message(payload)
    return payload


def redact_message(message: str) -> str:
    """Mask bearer tokens and inline key=value secrets inside plain log messages."""
    sanitized = SENSITIVE_MESSAGE_PATTERNS[0].sub(rf"\1{REDACTED}", message)
    sanitized = SENSITIVE_MESSAGE_PATTERNS[1].sub(rf"\1\2{REDACTED}", sanitized)
    return sanitized


class RedactingJSONFormatter(logging.Formatter):
    """Formats log records as single-line JSON with sensitive data scrubbed."""

    def format(self, record: logging.LogRecord) -> str:
        log_entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_message(record.getMessage()),
        }
        extra_context = getattr(record, "context", None)
        if isinstance(extra_context, dict):
            log_entry["context"] = redact_payload(extra_context)
        if record.exc_info:
            log_entry["exception"] = redact_message(self.formatException(record.exc_info))
        return json.dumps(log_entry, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logging with redacting JSON formatter."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.handlers.clear()
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingJSONFormatter())
    root.addHandler(handler)

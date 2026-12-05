"""Domain and persistence exception hierarchy for KhaataVoice."""


class KhaataVoiceError(Exception):
    """Base application exception."""

    def __init__(self, message: str, *, code: str = "INTERNAL_ERROR", status_code: int = 500):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


class ConfigurationError(KhaataVoiceError):
    """Raised when required configuration is missing or invalid."""

    def __init__(self, message: str):
        super().__init__(message, code="CONFIGURATION_ERROR", status_code=500)


class PersistenceError(KhaataVoiceError):
    """Raised on database or analytics storage failures."""

    def __init__(self, message: str):
        super().__init__(message, code="PERSISTENCE_ERROR", status_code=503)


class EntityNotFoundError(KhaataVoiceError):
    """Raised when a requested domain record does not exist."""

    def __init__(self, entity: str, identifier: str):
        super().__init__(
            f"{entity} '{identifier}' not found",
            code="ENTITY_NOT_FOUND",
            status_code=404,
        )


class DuplicateIdempotencyKeyError(KhaataVoiceError):
    """Raised when attempting to persist a transaction with an existing idempotency key."""

    def __init__(self, idempotency_key: str):
        super().__init__(
            f"Transaction with idempotency_key '{idempotency_key}' already exists",
            code="DUPLICATE_IDEMPOTENCY_KEY",
            status_code=409,
        )


class DuplicateEntityError(KhaataVoiceError):
    """Raised when a unique constraint (e.g., email/username) is violated."""

    def __init__(self, entity: str, field: str, value: str):
        super().__init__(
            f"{entity} with {field} '{value}' already exists",
            code="DUPLICATE_ENTITY",
            status_code=409,
        )


class AuthenticationError(KhaataVoiceError):
    """Raised when credentials or bearer tokens are missing, invalid, expired, or revoked."""

    def __init__(self, message: str = "Authentication required"):
        super().__init__(message, code="UNAUTHORIZED", status_code=401)


class AuthorizationError(KhaataVoiceError):
    """Raised when an authenticated actor lacks required role, permission, or resource scope."""

    def __init__(self, message: str = "Insufficient permissions"):
        super().__init__(message, code="FORBIDDEN", status_code=403)


class RateLimitExceededError(KhaataVoiceError):
    """Raised when a client exceeds configured request rate limits."""

    def __init__(self, retry_after_seconds: int = 60):
        super().__init__(
            "Rate limit exceeded. Please retry later.",
            code="RATE_LIMIT_EXCEEDED",
            status_code=429,
        )
        self.retry_after_seconds = retry_after_seconds


class ERPIntegrationError(KhaataVoiceError):
    """Raised when the live ERP/ledger backend fails or rejects an operation."""

    def __init__(self, message: str):
        super().__init__(message, code="ERP_INTEGRATION_ERROR", status_code=502)


class ERPNotConfiguredError(KhaataVoiceError):
    """Raised when ERP integration credentials/URL are not configured."""

    def __init__(self, message: str = "ERP integration is not configured"):
        super().__init__(message, code="ERP_NOT_CONFIGURED", status_code=503)


class InvalidStateTransitionError(KhaataVoiceError):
    """Raised when an operation is invalid for the entity's current workflow state or version."""

    def __init__(self, message: str):
        super().__init__(message, code="INVALID_STATE_TRANSITION", status_code=409)


class ConfirmationRequiredError(KhaataVoiceError):
    """Raised when a financial commit lacks a valid, unexpired, version-matched confirmation."""

    def __init__(self, message: str):
        super().__init__(message, code="CONFIRMATION_REQUIRED", status_code=409)


class PolicyViolationError(KhaataVoiceError):
    """Raised when a transaction violates business policy and cannot be committed directly."""

    def __init__(self, message: str):
        super().__init__(message, code="POLICY_VIOLATION", status_code=409)


class ToolNotAllowedError(KhaataVoiceError):
    """Raised when the AI agent attempts to call an unregistered or unauthorized tool."""

    def __init__(self, tool_name: str):
        super().__init__(
            f"Tool '{tool_name}' is not registered or permitted by the Governance Agent Gateway",
            code="TOOL_NOT_ALLOWED",
            status_code=403,
        )


class ToolTimeoutError(KhaataVoiceError):
    """Raised when an enterprise tool call exceeds its configured execution timeout."""

    def __init__(self, tool_name: str, timeout_seconds: int):
        super().__init__(
            f"Tool '{tool_name}' timed out after {timeout_seconds}s",
            code="TOOL_TIMEOUT",
            status_code=504,
        )

"""In-memory sliding-window rate limiter middleware protecting API and auth routes."""

from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware


class SlidingWindowRateLimiter:
    """Thread-safe 60-second sliding-window rate limiter keyed by (bucket, client_ip)."""

    def __init__(self, *, window_seconds: int = 60) -> None:
        self._window = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], deque[float]] = {}

    def check(self, bucket: str, client_key: str, limit: int) -> tuple[bool, int]:
        """Record request and return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - self._window
        key = (bucket, client_key)
        with self._lock:
            entries = self._buckets.setdefault(key, deque())
            while entries and entries[0] <= cutoff:
                entries.popleft()
            if len(entries) >= limit:
                oldest = entries[0]
                retry_after = max(1, int(self._window - (now - oldest)) + 1)
                return False, retry_after
            entries.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Applies general and stricter auth-login rate limits when enabled in Settings."""

    def __init__(self, app, *, general_limit: int, auth_limit: int, enabled: bool = True) -> None:
        super().__init__(app)
        self.general_limit = general_limit
        self.auth_limit = auth_limit
        self.enabled = enabled
        self.limiter = SlidingWindowRateLimiter(window_seconds=60)

    async def dispatch(self, request: Request, call_next):
        if not self.enabled or request.url.path == "/health":
            return await call_next(request)

        forwarded_for = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        client_ip = forwarded_for or (request.client.host if request.client else "unknown")

        is_login = request.url.path.endswith("/auth/login") and request.method.upper() == "POST"
        bucket = "auth_login" if is_login else "general"
        limit = self.auth_limit if is_login else self.general_limit

        allowed, retry_after = self.limiter.check(bucket, client_ip, limit)
        if not allowed:
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": str(retry_after)},
                content={
                    "error": {
                        "code": "RATE_LIMIT_EXCEEDED",
                        "message": "Rate limit exceeded. Please retry later.",
                        "path": request.url.path,
                    }
                },
            )

        return await call_next(request)

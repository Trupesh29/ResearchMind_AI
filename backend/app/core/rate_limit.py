"""Lightweight thread-safe in-memory sliding-window rate limiter middleware."""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from backend.app.core.errors import ErrorCode

# (method, path_prefix) -> (max_requests, window_seconds)
DEFAULT_ROUTE_LIMITS: dict[tuple[str, str], tuple[int, float]] = {
    ("POST", "/api/research/query"): (120, 60.0),
    ("POST", "/api/papers"): (60, 60.0),
    ("POST", "/api/reports/generate"): (30, 60.0),
}


class SlidingWindowRateLimiter:
    """Thread-safe per-(client, route) sliding-window counter."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str, str], deque[float]] = {}

    def check(self, client_key: str, method: str, path: str, limit: int, window_seconds: float) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - window_seconds
        key = (client_key, method.upper(), path)
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Apply sliding-window rate limits to sensitive POST routes."""

    def __init__(
        self,
        app,
        limits: dict[tuple[str, str], tuple[int, float]] | None = None,
        enabled: bool = True,
    ) -> None:
        super().__init__(app)
        self.limits = limits if limits is not None else DEFAULT_ROUTE_LIMITS
        self.enabled = enabled

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if not self.enabled:
            return await call_next(request)

        rule = self._match_rule(request.method.upper(), request.url.path)
        if rule is None:
            return await call_next(request)

        max_req, window_s, matched_prefix = rule
        client_host = request.client.host if request.client else "unknown"
        allowed, retry_after = rate_limiter.check(client_host, request.method, matched_prefix, max_req, window_s)
        if not allowed:
            req_id = getattr(request.state, "request_id", "req_rate_limited")
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                headers={"Retry-After": str(retry_after), "X-Request-ID": req_id},
                content={
                    "error": {
                        "code": ErrorCode.RATE_LIMITED.value,
                        "message": f"Rate limit exceeded ({max_req} requests per {int(window_s)}s). Please retry shortly.",
                        "details": {"retry_after_seconds": retry_after},
                        "request_id": req_id,
                    }
                },
            )
        return await call_next(request)

    def _match_rule(self, method: str, path: str) -> tuple[int, float, str] | None:
        for (rule_method, prefix), (max_req, window_s) in self.limits.items():
            if method == rule_method and path == prefix:
                return max_req, window_s, prefix
        return None

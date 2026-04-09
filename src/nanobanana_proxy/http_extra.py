"""Security headers, HTTPS guard, internal-IP check."""

from __future__ import annotations

import ipaddress
from collections import defaultdict, deque
from time import monotonic

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from nanobanana_proxy.settings import Settings


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response


class HttpsOnlyMiddleware(BaseHTTPMiddleware):
    """Reject non-HTTPS when behind TLS terminator (use X-Forwarded-Proto)."""

    def __init__(self, app, settings: Settings) -> None:
        super().__init__(app)
        self._settings = settings  # reserved for future trust tuning

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.url.hostname not in ("localhost", "127.0.0.1"):
            proto = request.headers.get("x-forwarded-proto", request.url.scheme)
            if proto != "https":
                return JSONResponse(
                    {"error": "HTTPS required"},
                    status_code=403,
                )
        return await call_next(request)


def client_ip(request: Request, settings: Settings) -> str:
    if settings.trust_x_forwarded_for:
        xff = request.headers.get("x-forwarded-for") or ""
        if xff.strip():
            return xff.split(",")[0].strip()
    return request.client.host if request.client else ""


def is_internal_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return bool(
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
    )


class UserRateLimiter:
    """Simple in-memory rate limiter (MVP; use Redis in production)."""

    def __init__(self, max_per_minute: int) -> None:
        self._max = max_per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = monotonic()
        window = 60.0
        dq = self._hits[key]
        while dq and now - dq[0] > window:
            dq.popleft()
        if len(dq) >= self._max:
            return False
        dq.append(now)
        return True

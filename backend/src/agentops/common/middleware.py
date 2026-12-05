"""Pure-ASGI middleware: correlation IDs, access logging, Prometheus HTTP metrics, security headers.

Pure ASGI (instead of ``BaseHTTPMiddleware``) keeps streaming responses and WebSockets intact.
"""

from __future__ import annotations

import time

from prometheus_client import Counter, Histogram
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from agentops.common.context import CORRELATION_ID_HEADER, REQUEST_ID_HEADER, correlation_scope
from agentops.common.logging import get_logger

logger = get_logger("agentops.access")

HTTP_REQUESTS = Counter("agentops_http_requests_total", "HTTP requests", ["service", "method", "route", "status"])
HTTP_LATENCY = Histogram(
    "agentops_http_request_duration_seconds",
    "HTTP request latency",
    ["service", "method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

_QUIET_PATHS = ("/health/", "/metrics")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, *, service_name: str) -> None:
        self.app = app
        self.service_name = service_name

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        incoming = headers.get(CORRELATION_ID_HEADER.lower()) or headers.get(REQUEST_ID_HEADER.lower())

        with correlation_scope(incoming) as correlation_id:
            if scope["type"] == "websocket":
                await self.app(scope, receive, send)
                return

            status_code = 500
            started = time.perf_counter()

            async def send_wrapper(message: Message) -> None:
                nonlocal status_code
                if message["type"] == "http.response.start":
                    status_code = message["status"]
                    response_headers = MutableHeaders(scope=message)
                    response_headers[CORRELATION_ID_HEADER] = correlation_id
                await send(message)

            try:
                await self.app(scope, receive, send_wrapper)
            finally:
                duration = time.perf_counter() - started
                route = scope.get("route")
                route_path = getattr(route, "path", None) or "unmatched"
                method = scope.get("method", "GET")
                HTTP_REQUESTS.labels(self.service_name, method, route_path, str(status_code)).inc()
                HTTP_LATENCY.labels(self.service_name, method, route_path).observe(duration)
                path: str = scope.get("path", "")
                if not path.startswith(_QUIET_PATHS):
                    log = logger.warning if status_code >= 500 else logger.info
                    log(
                        "http_request",
                        method=method,
                        path=path,
                        route=route_path,
                        status=status_code,
                        duration_ms=round(duration * 1000, 2),
                    )


class SecurityHeadersMiddleware:
    """Conservative security headers for API responses."""

    HEADERS = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    }

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self.HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_wrapper)

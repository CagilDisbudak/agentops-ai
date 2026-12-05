"""Minimal W3C Trace Context propagation (``traceparent``) bound to structured logs.

This is intentionally small: AgentOps needs trace and request IDs on every log line so incidents can
be correlated across services; it does not export spans.
"""

from __future__ import annotations

import re
import secrets
from contextvars import ContextVar
from dataclasses import dataclass

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from agentops.common.context import CORRELATION_ID_HEADER, REQUEST_ID_HEADER, get_correlation_id

TRACEPARENT_HEADER = "traceparent"
_TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")


@dataclass(frozen=True, slots=True)
class TraceContext:
    trace_id: str
    span_id: str
    request_id: str
    parent_span_id: str | None = None

    @property
    def traceparent(self) -> str:
        return f"00-{self.trace_id}-{self.span_id}-01"


_current: ContextVar[TraceContext | None] = ContextVar("trace_context", default=None)


def new_trace_id() -> str:
    return secrets.token_hex(16)


def new_span_id() -> str:
    return secrets.token_hex(8)


def parse_traceparent(value: str | None) -> tuple[str, str] | None:
    if not value:
        return None
    match = _TRACEPARENT.match(value.strip().lower())
    if not match or match.group(1) == "0" * 32 or match.group(2) == "0" * 16:
        return None
    return match.group(1), match.group(2)


def current_trace() -> TraceContext | None:
    return _current.get()


def propagation_headers() -> dict[str, str]:
    """Headers for outgoing calls: continue the trace and the correlation ID."""
    headers: dict[str, str] = {}
    if trace := _current.get():
        headers[TRACEPARENT_HEADER] = trace.traceparent
    if cid := get_correlation_id():
        headers[CORRELATION_ID_HEADER] = cid
    return headers


class TraceContextMiddleware:
    """Starts a span per HTTP request, continuing an incoming ``traceparent`` when present."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        parent = parse_traceparent(headers.get(TRACEPARENT_HEADER))
        context = TraceContext(
            trace_id=parent[0] if parent else new_trace_id(),
            span_id=new_span_id(),
            parent_span_id=parent[1] if parent else None,
            request_id=secrets.token_hex(8),
        )
        token = _current.set(context)

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                response_headers[TRACEPARENT_HEADER] = context.traceparent
                response_headers[REQUEST_ID_HEADER] = context.request_id
            await send(message)

        try:
            with structlog.contextvars.bound_contextvars(
                trace_id=context.trace_id, span_id=context.span_id, request_id=context.request_id
            ):
                await self.app(scope, receive, send_wrapper)
        finally:
            _current.reset(token)

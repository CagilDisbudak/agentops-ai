"""Streaming reverse proxy built on httpx."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence

import httpx
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import StreamingResponse

from agentops.common.context import CORRELATION_ID_HEADER, get_correlation_id
from agentops.common.errors import AppError, DependencyUnavailableError, UpstreamTimeoutError
from agentops.common.logging import get_logger
from agentops.common.net import Network, client_ip, peer_is_trusted

logger = get_logger(__name__)

HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
    }
)
#: Headers the gateway sets itself; client-supplied values are discarded.
_OVERRIDDEN = frozenset({"x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "x-correlation-id"})


class PayloadTooLargeError(AppError):
    status_code, code, title = 413, "payload_too_large", "Payload Too Large"


class ReverseProxy:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        max_body_bytes: int,
        trusted_proxy_hops: int,
        trusted_networks: Sequence[Network] = (),
    ) -> None:
        self._client = client
        self._max_body = max_body_bytes
        self._trusted_hops = trusted_proxy_hops
        self._trusted_networks = tuple(trusted_networks)

    def _upstream_headers(self, request: Request) -> list[tuple[str, str]]:
        headers = [
            (name, value)
            for name, value in request.headers.items()
            if name.lower() not in HOP_BY_HOP and name.lower() not in _OVERRIDDEN
        ]
        ip = request.client.host if request.client else "unknown"
        trusted = self._trusted_hops > 0 and peer_is_trusted(ip, self._trusted_networks)
        prior = request.headers.get("x-forwarded-for") if trusted else None
        headers.append(("x-forwarded-for", f"{prior}, {ip}" if prior else ip))
        headers.append(("x-forwarded-proto", request.url.scheme))
        headers.append(("x-forwarded-host", request.headers.get("host", "")))
        if cid := get_correlation_id():
            headers.append((CORRELATION_ID_HEADER.lower(), cid))
        return headers

    async def _limited_body(self, request: Request) -> AsyncIterator[bytes]:
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > self._max_body:
                raise PayloadTooLargeError(f"Request body exceeds {self._max_body} bytes")
            yield chunk

    async def forward(self, request: Request, upstream_url: str, *, service: str) -> StreamingResponse:
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > self._max_body:
            raise PayloadTooLargeError(f"Request body exceeds {self._max_body} bytes")

        has_body = request.method not in ("GET", "HEAD", "OPTIONS", "DELETE") or bool(declared)
        upstream_request = self._client.build_request(
            request.method,
            httpx.URL(upstream_url, query=request.url.query.encode("latin-1")),
            headers=self._upstream_headers(request),
            content=self._limited_body(request) if has_body else None,
        )
        try:
            upstream = await self._client.send(upstream_request, stream=True)
        except PayloadTooLargeError:
            raise
        except httpx.TimeoutException as exc:
            logger.warning("upstream_timeout", upstream=service, error=str(exc))
            raise UpstreamTimeoutError(f"{service} did not respond in time") from exc
        except httpx.HTTPError as exc:
            logger.warning("upstream_unavailable", upstream=service, error=str(exc))
            raise DependencyUnavailableError(f"{service} is unavailable") from exc

        response_headers = {name: value for name, value in upstream.headers.items() if name.lower() not in HOP_BY_HOP}
        return StreamingResponse(
            upstream.aiter_raw(),
            status_code=upstream.status_code,
            headers=response_headers,
            background=BackgroundTask(upstream.aclose),
        )


def client_address(request: Request, trusted_proxy_hops: int, trusted_networks: Sequence[Network] = ()) -> str:
    return client_ip(request, trusted_proxy_hops=trusted_proxy_hops, trusted_networks=trusted_networks) or "unknown"

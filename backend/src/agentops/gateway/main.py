"""API Gateway composition root: authentication, rate limiting, routing, WebSocket hub."""

from __future__ import annotations

import asyncio
import socket
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import FastAPI, Request, Response, WebSocket
from redis.asyncio import Redis

from agentops.common.app import create_app
from agentops.common.context import CORRELATION_ID_HEADER, get_correlation_id
from agentops.common.errors import (
    AuthenticationError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitExceededError,
)
from agentops.common.lifecycle import ResourceStack
from agentops.common.logging import get_logger
from agentops.common.redis import RateLimiter, create_redis
from agentops.common.security.principal import Principal
from agentops.common.security.rbac import Permission
from agentops.common.security.tokens import TokenCodec, TokenType
from agentops.gateway.config import GatewaySettings, get_settings
from agentops.gateway.proxy import ReverseProxy, client_address
from agentops.gateway.routing import RouteTable
from agentops.gateway.ws import KafkaFanoutListener, WebSocketHub

logger = get_logger(__name__)

PROXY_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]


@dataclass
class GatewayContainer:
    settings: GatewaySettings
    http: httpx.AsyncClient
    redis: Redis
    rate_limiter: RateLimiter
    routes: RouteTable
    proxy: ReverseProxy
    hub: WebSocketHub


def build_container(
    settings: GatewaySettings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    redis: Redis | None = None,
) -> GatewayContainer:
    http = httpx.AsyncClient(
        transport=transport,
        timeout=httpx.Timeout(settings.proxy_timeout_seconds, connect=settings.proxy_connect_timeout_seconds),
        limits=httpx.Limits(max_connections=500, max_keepalive_connections=100),
        follow_redirects=False,
    )
    redis = redis or create_redis(settings.redis_url)
    return GatewayContainer(
        settings=settings,
        http=http,
        redis=redis,
        rate_limiter=RateLimiter(redis),
        routes=RouteTable.from_settings(settings),
        proxy=ReverseProxy(
            http,
            max_body_bytes=settings.max_request_body_bytes,
            trusted_proxy_hops=settings.trusted_proxy_hops,
            trusted_networks=settings.proxy_networks,
        ),
        hub=WebSocketHub(
            TokenCodec.from_settings(settings),
            max_connections=settings.ws_max_connections,
            max_connections_per_user=settings.ws_max_connections_per_user,
            queue_size=settings.ws_queue_size,
            heartbeat_seconds=settings.ws_heartbeat_seconds,
            auth_timeout_seconds=settings.ws_auth_timeout_seconds,
        ),
    )


def _authenticate(request: Request) -> Principal:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise AuthenticationError("Missing bearer token")
    codec: TokenCodec = request.app.state.token_codec
    claims = codec.decode(token.strip(), allowed_types={TokenType.ACCESS, TokenType.SERVICE})
    return Principal.from_claims(claims)


def create_gateway_app(
    settings: GatewaySettings | None = None,
    *,
    container_factory: Callable[[GatewaySettings], GatewayContainer] = build_container,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = container_factory(settings)
        app.state.container = container
        stack = ResourceStack(grace_seconds=settings.shutdown_grace_seconds)
        stack.push("redis", container.redis.aclose)
        stack.push("http-client", container.http.aclose)
        app.state.health_checks["redis"] = container.redis.ping

        if settings.kafka_enabled:
            listener = KafkaFanoutListener(
                container.hub,
                bootstrap_servers=settings.kafka_bootstrap_servers,
                client_id=f"gateway-ws-{socket.gethostname()}-{uuid.uuid4().hex[:6]}",
            )
            await listener.start()
            stack.push("ws-fanout", listener.stop)

        logger.info("service_started", routes=len(container.routes.demo_services))
        try:
            yield
        finally:
            app.state.shutting_down = True
            await stack.aclose()
            logger.info("service_stopped")

    app = create_app(
        settings,
        title="AgentOps API Gateway",
        description=(
            "Single entry point for the AgentOps dashboard and API clients. Routes `/api/v1/*` to the "
            "owning service, validates JWTs, applies rate limits and serves the `/ws` real-time channel. "
            "See each service's own OpenAPI document for endpoint details."
        ),
        lifespan=lifespan,
        cors=True,
    )

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.app.state.container.hub.handle(websocket)

    @app.get("/api/v1/demo/services", tags=["demo"], summary="Fault state of every demo service")
    async def demo_services(request: Request) -> list[dict[str, Any]]:
        principal = _authenticate(request)
        if not principal.has(Permission.SERVICES_READ):
            raise PermissionDeniedError("Missing permission: services:read")
        container: GatewayContainer = request.app.state.container
        headers = {"Authorization": request.headers["authorization"]}
        if cid := get_correlation_id():
            headers[CORRELATION_ID_HEADER] = cid

        async def fetch(name: str, url: str) -> dict[str, Any]:
            try:
                response = await container.http.get(f"{url}/admin/faults", headers=headers, timeout=3.0)
            except httpx.HTTPError as exc:
                return {
                    "service": name,
                    "reachable": False,
                    "error": type(exc).__name__,
                    "faults": [],
                    "supported": [],
                }
            if response.status_code != 200:
                return {
                    "service": name,
                    "reachable": True,
                    "error": f"HTTP {response.status_code}",
                    "faults": [],
                    "supported": [],
                }
            body: dict[str, Any] = response.json()
            return {
                "service": name,
                "reachable": True,
                "error": None,
                "faults": body.get("faults", []),
                "supported": body.get("supported", []),
            }

        demo = container.routes.demo_services
        return list(await asyncio.gather(*(fetch(name, url) for name, url in demo.items())))

    @app.api_route("/api/v1/{path:path}", methods=PROXY_METHODS, include_in_schema=False)
    async def proxy(request: Request, path: str) -> Response:
        container: GatewayContainer = request.app.state.container
        resolved = container.routes.resolve(request.url.path)
        if resolved is None:
            raise NotFoundError(f"No route for {request.url.path}")

        principal = None if resolved.public else _authenticate(request)
        if principal is not None:
            key, limit = f"gw:user:{principal.subject}", settings.rate_limit_authenticated_per_minute
        else:
            ip = client_address(request, settings.trusted_proxy_hops, settings.proxy_networks)
            key, limit = f"gw:ip:{ip}", settings.rate_limit_anonymous_per_minute
        result = await container.rate_limiter.hit(key, limit=limit, window_seconds=60)
        if not result.allowed:
            raise RateLimitExceededError(result.retry_after)

        response = await container.proxy.forward(request, resolved.url, service=resolved.name)
        response.headers["X-RateLimit-Limit"] = str(result.limit)
        response.headers["X-RateLimit-Remaining"] = str(result.remaining)
        return response

    return app

"""API Gateway tests: routing, authentication, rate limiting, proxy behaviour and the WebSocket hub."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis.asyncio import Redis
from starlette.websockets import WebSocketDisconnect

from agentops.common.config import Environment
from agentops.common.events import EventEnvelope
from agentops.common.security.tokens import TokenType
from agentops.contracts.events import LogIngested, LogLevel, NotificationCreated
from agentops.contracts.topics import LOGS_INGESTED, NOTIFICATIONS_EVENTS
from agentops.gateway.config import GatewaySettings
from agentops.gateway.main import GatewayContainer, build_container, create_gateway_app
from agentops.gateway.ws import WebSocketHub
from tests.conftest import TEST_JWT_SECRET, bearer


class UpstreamRecorder:
    """Fake upstream services behind ``httpx.MockTransport``."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.mode = "ok"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.mode == "down":
            raise httpx.ConnectError("connection refused", request=request)
        if self.mode == "slow":
            raise httpx.ReadTimeout("timed out", request=request)
        body = request.content.decode() if request.content else ""
        return httpx.Response(
            201 if request.method == "POST" else 200,
            json={
                "upstream": request.url.host,
                "path": request.url.path,
                "query": request.url.query.decode(),
                "body": body,
            },
            headers={"X-Upstream": "yes", "Connection": "keep-alive"},
        )


class StreamingMockTransport(httpx.AsyncBaseTransport):
    """Like ``httpx.MockTransport`` but returns an unread stream, as real network transports do."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self._handler = handler

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        response = self._handler(request)
        return httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(response.content))


@pytest.fixture
def gateway_settings() -> GatewaySettings:
    return GatewaySettings(
        environment=Environment.TEST,
        kafka_enabled=False,
        jwt_secret=SecretStr(TEST_JWT_SECRET),
        log_json=False,
        log_level="WARNING",
        rate_limit_anonymous_per_minute=5,
        rate_limit_authenticated_per_minute=5,
        max_request_body_bytes=1024,
        ws_heartbeat_seconds=30,
    )


@pytest.fixture
def upstream() -> UpstreamRecorder:
    return UpstreamRecorder()


@pytest.fixture
def container_factory(upstream: UpstreamRecorder, redis: Redis) -> Callable[[GatewaySettings], GatewayContainer]:
    def factory(settings: GatewaySettings) -> GatewayContainer:
        return build_container(settings, transport=StreamingMockTransport(upstream), redis=redis)

    return factory


@pytest.fixture
async def gateway(
    gateway_settings: GatewaySettings, container_factory: Callable[[GatewaySettings], GatewayContainer]
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_gateway_app(gateway_settings, container_factory=container_factory)
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app, client=("198.51.100.10", 5555))
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
            yield client


class TestProxy:
    async def test_forwards_to_owning_service_with_query_and_body(
        self, gateway: httpx.AsyncClient, upstream: UpstreamRecorder, make_token: Callable[..., str]
    ) -> None:
        response = await gateway.post(
            "/api/v1/incidents?status=OPEN&limit=5",
            headers={**bearer(make_token()), "X-Correlation-ID": "corr-1"},
            json={"title": "x"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["upstream"] == "incident-service"
        assert body["query"] == "status=OPEN&limit=5"
        assert json.loads(body["body"]) == {"title": "x"}
        assert response.headers["x-upstream"] == "yes"
        assert response.headers["x-correlation-id"] == "corr-1"
        assert response.headers["x-ratelimit-limit"] == "5"
        assert "connection" not in {k.lower() for k in response.headers if response.headers[k] == "keep-alive"}

        forwarded = upstream.requests[-1]
        assert forwarded.headers["authorization"].startswith("Bearer ")
        assert forwarded.headers["x-correlation-id"] == "corr-1"
        assert forwarded.headers["x-forwarded-for"] == "198.51.100.10"

    async def test_client_supplied_forwarded_for_is_replaced(
        self, gateway: httpx.AsyncClient, upstream: UpstreamRecorder, make_token: Callable[..., str]
    ) -> None:
        await gateway.get("/api/v1/logs", headers={**bearer(make_token()), "X-Forwarded-For": "6.6.6.6"})
        assert upstream.requests[-1].headers["x-forwarded-for"] == "198.51.100.10"

    @pytest.mark.parametrize(
        ("networks", "expected"),
        [("198.51.100.10/32", "203.0.113.7, 198.51.100.10"), ("172.30.250.250/32", "198.51.100.10")],
    )
    async def test_forwarded_for_is_kept_only_from_trusted_proxies(
        self,
        gateway_settings: GatewaySettings,
        container_factory: Callable[[GatewaySettings], GatewayContainer],
        upstream: UpstreamRecorder,
        make_token: Callable[..., str],
        networks: str,
        expected: str,
    ) -> None:
        settings = gateway_settings.model_copy(update={"trusted_proxy_hops": 1, "trusted_proxy_networks": networks})
        app = create_gateway_app(settings, container_factory=container_factory)
        async with LifespanManager(app) as manager:
            transport = httpx.ASGITransport(app=manager.app, client=("198.51.100.10", 5555))
            async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
                await client.get("/api/v1/logs", headers={**bearer(make_token()), "X-Forwarded-For": "203.0.113.7"})
        assert upstream.requests[-1].headers["x-forwarded-for"] == expected

    async def test_public_routes_do_not_require_a_token(self, gateway: httpx.AsyncClient) -> None:
        response = await gateway.post("/api/v1/auth/login", json={"email": "a@b.co", "password": "x"})
        assert response.json()["upstream"] == "auth-service"

    async def test_protected_routes_require_a_valid_token(
        self, gateway: httpx.AsyncClient, upstream: UpstreamRecorder, make_token: Callable[..., str]
    ) -> None:
        assert (await gateway.get("/api/v1/incidents")).status_code == 401
        assert (await gateway.get("/api/v1/incidents", headers=bearer("bad"))).status_code == 401
        expired = make_token(ttl=-60)
        assert (await gateway.get("/api/v1/incidents", headers=bearer(expired))).status_code == 401
        assert upstream.requests == []

    async def test_service_tokens_are_accepted(
        self, gateway: httpx.AsyncClient, make_token: Callable[..., str]
    ) -> None:
        token = make_token(token_type=TokenType.SERVICE, subject="service:agent", scopes=["mcp:read"])
        assert (await gateway.get("/api/v1/mcp/tools", headers=bearer(token))).status_code == 200

    async def test_demo_fault_routes_are_rewritten(
        self, gateway: httpx.AsyncClient, upstream: UpstreamRecorder, make_token: Callable[..., str]
    ) -> None:
        response = await gateway.post(
            "/api/v1/demo/payment-service/faults", headers=bearer(make_token()), json={"type": "http_500"}
        )
        assert response.json()["path"] == "/admin/faults"
        assert upstream.requests[-1].url.host == "payment-service"

    async def test_unknown_route(self, gateway: httpx.AsyncClient, make_token: Callable[..., str]) -> None:
        response = await gateway.get("/api/v1/does-not-exist", headers=bearer(make_token()))
        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/problem+json")

    @pytest.mark.parametrize(("mode", "status"), [("down", 503), ("slow", 504)])
    async def test_upstream_failures_map_to_gateway_errors(
        self,
        gateway: httpx.AsyncClient,
        upstream: UpstreamRecorder,
        make_token: Callable[..., str],
        mode: str,
        status: int,
    ) -> None:
        upstream.mode = mode
        response = await gateway.get("/api/v1/logs", headers=bearer(make_token()))
        assert response.status_code == status
        assert "log-service" in response.json()["detail"]

    async def test_request_body_limit(self, gateway: httpx.AsyncClient, make_token: Callable[..., str]) -> None:
        response = await gateway.post("/api/v1/knowledge/documents", headers=bearer(make_token()), content=b"x" * 2048)
        assert response.status_code == 413


class TestRateLimiting:
    async def test_authenticated_limit_per_user(
        self, gateway: httpx.AsyncClient, make_token: Callable[..., str]
    ) -> None:
        alice, bob = make_token(subject="alice"), make_token(subject="bob")
        statuses = [(await gateway.get("/api/v1/logs", headers=bearer(alice))).status_code for _ in range(6)]
        assert statuses[:5] == [200] * 5
        assert statuses[5] == 429
        assert (await gateway.get("/api/v1/logs", headers=bearer(bob))).status_code == 200

    async def test_anonymous_limit_per_ip(self, gateway: httpx.AsyncClient) -> None:
        responses = [await gateway.post("/api/v1/auth/login", json={}) for _ in range(6)]
        assert responses[-1].status_code == 429
        assert responses[-1].headers["retry-after"]


class TestHealth:
    async def test_gateway_health(self, gateway: httpx.AsyncClient) -> None:
        assert (await gateway.get("/health/ready")).json()["checks"] == {"redis": "ok"}
        cors = await gateway.options(
            "/api/v1/incidents",
            headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"},
        )
        assert cors.headers["access-control-allow-origin"] == "http://localhost:3000"


# ------------------------------------------------------------------------------------------------
# WebSocket hub
# ------------------------------------------------------------------------------------------------
@pytest.fixture
def ws_app(
    gateway_settings: GatewaySettings, container_factory: Callable[[GatewaySettings], GatewayContainer]
) -> Iterator[tuple[TestClient, FastAPI]]:
    app = create_gateway_app(gateway_settings, container_factory=container_factory)
    with TestClient(app) as client:
        yield client, app


def _log_envelope(service: str, level: LogLevel) -> bytes:
    from datetime import UTC, datetime

    payload = LogIngested(id=1, timestamp=datetime.now(UTC), service=service, level=level, message="boom")
    return EventEnvelope.wrap(payload, producer="log-service").to_bytes()


def _dispatch(client: TestClient, app: FastAPI, topic: str, raw: bytes) -> int:
    hub: WebSocketHub = app.state.container.hub
    assert client.portal is not None
    result: int = client.portal.call(hub.dispatch_raw, topic, raw)
    return result


def _receive_until(ws: Any, frame_type: str | None = None, channel: str | None = None) -> dict[str, Any]:
    for _ in range(10):
        frame: dict[str, Any] = ws.receive_json()
        if (frame_type and frame.get("type") == frame_type) or (channel and frame.get("channel") == channel):
            return frame
    raise AssertionError("expected frame not received")


class TestWebSocketHub:
    def test_rejects_connections_without_valid_token(self, ws_app: tuple[TestClient, FastAPI]) -> None:
        client, _ = ws_app
        with client.websocket_connect("/ws?token=garbage") as ws, pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1008

    def test_streams_filtered_logs_to_subscribers(
        self, ws_app: tuple[TestClient, FastAPI], make_token: Callable[..., str]
    ) -> None:
        client, app = ws_app
        with client.websocket_connect(f"/ws?token={make_token(role='viewer')}") as ws:
            welcome = ws.receive_json()
            assert "logs" in welcome["channels"]
            ws.send_json(
                {
                    "type": "subscribe",
                    "channels": ["logs"],
                    "filters": {"service": ["payment-service"], "level": ["ERROR"]},
                }
            )
            assert _receive_until(ws, frame_type="subscribed")["channels"] == ["logs"]

            assert _dispatch(client, app, LOGS_INGESTED, _log_envelope("order-service", LogLevel.ERROR)) == 0
            assert _dispatch(client, app, LOGS_INGESTED, _log_envelope("payment-service", LogLevel.INFO)) == 0
            assert _dispatch(client, app, LOGS_INGESTED, _log_envelope("payment-service", LogLevel.ERROR)) == 1
            frame = _receive_until(ws, channel="logs")
            assert frame["event_type"] == "log.ingested"
            assert frame["data"]["service"] == "payment-service"

    def test_authentication_via_first_message(
        self, ws_app: tuple[TestClient, FastAPI], make_token: Callable[..., str]
    ) -> None:
        client, _ = ws_app
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "auth", "token": make_token()})
            assert ws.receive_json()["type"] == "welcome"
            ws.send_json({"type": "ping"})
            assert _receive_until(ws, frame_type="pong")

    def test_notifications_only_reach_their_recipient(
        self, ws_app: tuple[TestClient, FastAPI], make_token: Callable[..., str]
    ) -> None:
        import uuid
        from datetime import UTC, datetime

        client, app = ws_app
        me, other = uuid.uuid4(), uuid.uuid4()

        def notification(user_id: uuid.UUID | None, role: str | None = None) -> bytes:
            payload = NotificationCreated(
                notification_id=uuid.uuid4(),
                user_id=user_id,
                audience_role=role,
                type="incident.created",
                severity="high",
                title="t",
                body="b",
                created_at=datetime.now(UTC),
            )
            return EventEnvelope.wrap(payload, producer="notification-service").to_bytes()

        with client.websocket_connect(f"/ws?token={make_token(subject=str(me))}") as ws:
            ws.receive_json()
            ws.send_json({"type": "subscribe", "channels": ["notifications"]})
            _receive_until(ws, frame_type="subscribed")
            assert _dispatch(client, app, NOTIFICATIONS_EVENTS, notification(other)) == 0
            assert _dispatch(client, app, NOTIFICATIONS_EVENTS, notification(me)) == 1
            assert _dispatch(client, app, NOTIFICATIONS_EVENTS, notification(None)) == 1

    def test_channels_without_permission_are_denied(
        self, ws_app: tuple[TestClient, FastAPI], make_token: Callable[..., str]
    ) -> None:
        client, _ = ws_app
        token = make_token(token_type=TokenType.ACCESS, role="viewer")
        with client.websocket_connect(f"/ws?token={token}") as ws:
            ws.receive_json()
            ws.send_json({"type": "subscribe", "channels": ["logs", "secrets"]})
            frame = _receive_until(ws, frame_type="subscribed")
            assert frame["channels"] == ["logs"]
            assert frame["denied"] == ["secrets"]


class TestDemoAggregation:
    async def test_lists_fault_state_of_every_demo_service(
        self, gateway: httpx.AsyncClient, upstream: UpstreamRecorder, make_token: Callable[..., str]
    ) -> None:
        response = await gateway.get("/api/v1/demo/services", headers=bearer(make_token(role="viewer")))
        assert response.status_code == 200
        services = {s["service"]: s for s in response.json()}
        assert set(services) == {"user-service", "order-service", "payment-service", "inventory-service"}
        assert all(s["reachable"] for s in services.values())
        paths = {r.url.path for r in upstream.requests}
        assert paths == {"/admin/faults"}
        assert all(r.headers["authorization"].startswith("Bearer ") for r in upstream.requests)

    async def test_unreachable_services_are_reported_not_hidden(
        self, gateway: httpx.AsyncClient, upstream: UpstreamRecorder, make_token: Callable[..., str]
    ) -> None:
        upstream.mode = "down"
        services = (await gateway.get("/api/v1/demo/services", headers=bearer(make_token()))).json()
        assert all(not s["reachable"] and s["error"] == "ConnectError" for s in services)

    async def test_requires_authentication(self, gateway: httpx.AsyncClient) -> None:
        assert (await gateway.get("/api/v1/demo/services")).status_code == 401


def test_notification_audience_includes_higher_roles() -> None:
    import asyncio
    from typing import cast

    from fastapi import WebSocket

    from agentops.common.security.principal import Principal, PrincipalKind
    from agentops.common.security.rbac import Role, permissions_for_role
    from agentops.gateway.ws import ClientConnection

    def connection(role: Role) -> ClientConnection:
        principal = Principal(subject="u", kind=PrincipalKind.USER, permissions=permissions_for_role(role), role=role)
        return ClientConnection(
            websocket=cast(WebSocket, None),
            principal=principal,
            claims=cast(Any, None),
            queue=asyncio.Queue(),
            channels={"notifications"},
        )

    engineer_only = {"user_id": None, "audience_role": "engineer"}
    assert [connection(r).wants("notifications", engineer_only) for r in (Role.VIEWER, Role.ENGINEER, Role.ADMIN)] == [
        False,
        True,
        True,
    ]
    assert connection(Role.VIEWER).wants("notifications", {"user_id": None, "audience_role": None})

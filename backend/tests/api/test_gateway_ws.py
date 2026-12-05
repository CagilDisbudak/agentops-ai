"""WebSocket hub edge cases: re-authentication, expiry, limits, malformed input and the Kafka fan-out."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any, NamedTuple

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from agentops.common.security.tokens import TokenType
from agentops.contracts.events import LogLevel
from agentops.contracts.topics import LOGS_INGESTED
from agentops.gateway import ws as ws_module
from agentops.gateway.config import GatewaySettings
from agentops.gateway.main import GatewayContainer, create_gateway_app
from agentops.gateway.ws import CLOSE_POLICY_VIOLATION, CLOSE_TOKEN_EXPIRED, KafkaFanoutListener, WebSocketHub
from tests.api.test_gateway import (  # noqa: F401 - fixtures
    _log_envelope,
    _receive_until,
    container_factory,
    gateway_settings,
    upstream,
)

OTHER = "00000000-0000-0000-0000-000000000002"


@pytest.fixture
def make_ws_app(
    gateway_settings: GatewaySettings, container_factory: Callable[[GatewaySettings], GatewayContainer]
) -> Callable[..., Any]:
    def factory(**overrides: Any) -> Iterator[tuple[TestClient, FastAPI]]:
        settings = gateway_settings.model_copy(update=overrides)
        app = create_gateway_app(settings, container_factory=container_factory)
        return TestClient(app), app  # type: ignore[return-value]

    return factory


def _drain(ws: Any) -> None:
    for _ in range(10):
        ws.receive_json()


def closed_with(ws: Any) -> int:
    with pytest.raises(WebSocketDisconnect) as exc:
        _drain(ws)
    return exc.value.code


class TestReauthentication:
    def test_rotated_token_for_the_same_user_is_accepted(
        self, make_ws_app: Callable[..., Any], make_token: Callable[..., str]
    ) -> None:
        client, _ = make_ws_app()
        with client, client.websocket_connect(f"/ws?token={make_token(role='admin')}") as ws:
            ws.receive_json()
            ws.send_json({"type": "subscribe", "channels": ["logs", "incidents"]})
            assert _receive_until(ws, frame_type="subscribed")["channels"] == ["incidents", "logs"]
            ws.send_json({"type": "auth", "token": make_token(role="viewer")})
            assert _receive_until(ws, frame_type="reauthenticated")["expires_at"] > 0
            ws.send_json({"type": "subscribe", "channels": []})
            assert _receive_until(ws, frame_type="subscribed")["channels"] == ["incidents", "logs"]

    def test_token_of_another_user_closes_the_socket(
        self, make_ws_app: Callable[..., Any], make_token: Callable[..., str]
    ) -> None:
        client, _ = make_ws_app()
        with client, client.websocket_connect(f"/ws?token={make_token()}") as ws:
            ws.receive_json()
            ws.send_json({"type": "auth", "token": make_token(subject=OTHER)})
            assert closed_with(ws) == CLOSE_POLICY_VIOLATION

    def test_invalid_rotated_token_closes_the_socket(
        self, make_ws_app: Callable[..., Any], make_token: Callable[..., str]
    ) -> None:
        client, _ = make_ws_app()
        with client, client.websocket_connect(f"/ws?token={make_token()}") as ws:
            ws.receive_json()
            ws.send_json({"type": "auth", "token": "not-a-token"})
            assert closed_with(ws) == CLOSE_POLICY_VIOLATION

    def test_service_tokens_cannot_open_a_socket(
        self, make_ws_app: Callable[..., Any], make_token: Callable[..., str]
    ) -> None:
        client, _ = make_ws_app()
        with client, client.websocket_connect(f"/ws?token={make_token(token_type=TokenType.SERVICE)}") as ws:
            assert closed_with(ws) == CLOSE_POLICY_VIOLATION

    def test_first_message_must_authenticate_in_time(self, make_ws_app: Callable[..., Any]) -> None:
        client, _ = make_ws_app(ws_auth_timeout_seconds=0.2)
        with client, client.websocket_connect("/ws") as ws:
            assert closed_with(ws) == CLOSE_POLICY_VIOLATION

    def test_expired_session_is_closed_by_the_heartbeat(
        self, make_ws_app: Callable[..., Any], make_token: Callable[..., str]
    ) -> None:
        client, _ = make_ws_app(ws_heartbeat_seconds=0.2)
        with client, client.websocket_connect(f"/ws?token={make_token(ttl=1)}") as ws:
            assert ws.receive_json()["type"] == "welcome"
            assert closed_with(ws) == CLOSE_TOKEN_EXPIRED


class TestLimitsAndInput:
    def test_connection_limit(self, make_ws_app: Callable[..., Any], make_token: Callable[..., str]) -> None:
        client, _ = make_ws_app(ws_max_connections=1)
        token = make_token()
        with client, client.websocket_connect(f"/ws?token={token}") as first:
            first.receive_json()
            with pytest.raises(WebSocketDisconnect) as exc:
                client.websocket_connect(f"/ws?token={token}").__enter__()
            assert exc.value.code == 1013

    def test_one_user_cannot_take_every_slot(
        self, make_ws_app: Callable[..., Any], make_token: Callable[..., str]
    ) -> None:
        client, _ = make_ws_app(ws_max_connections_per_user=1)
        with client, client.websocket_connect(f"/ws?token={make_token()}") as first:
            first.receive_json()
            with client.websocket_connect(f"/ws?token={make_token()}") as second:
                assert closed_with(second) == 1013
            with client.websocket_connect(f"/ws?token={make_token(subject=OTHER)}") as other:
                assert other.receive_json()["type"] == "welcome"

    def test_malformed_messages_and_unsubscribe(
        self, make_ws_app: Callable[..., Any], make_token: Callable[..., str]
    ) -> None:
        client, app = make_ws_app()
        with client, client.websocket_connect(f"/ws?token={make_token()}") as ws:
            ws.receive_json()
            ws.send_text("{not json")
            assert _receive_until(ws, frame_type="error")["detail"] == "Invalid message"
            ws.send_json({"type": "launch-missiles"})
            assert _receive_until(ws, frame_type="error")
            ws.send_json({"type": "subscribe", "channels": ["logs"]})
            _receive_until(ws, frame_type="subscribed")
            ws.send_json({"type": "unsubscribe", "channels": ["logs"]})
            assert _receive_until(ws, frame_type="subscribed")["channels"] == []
            hub: WebSocketHub = app.state.container.hub
            assert client.portal is not None
            raw = _log_envelope("payment-service", LogLevel.ERROR)
            assert client.portal.call(hub.dispatch_raw, LOGS_INGESTED, raw) == 0

    def test_invalid_envelopes_and_unknown_topics_are_ignored(
        self, make_ws_app: Callable[..., Any], make_token: Callable[..., str]
    ) -> None:
        client, app = make_ws_app()
        with client:
            hub: WebSocketHub = app.state.container.hub
            assert hub.dispatch_raw(LOGS_INGESTED, b"{}") == 0
            assert hub.dispatch_raw("unknown.topic", _log_envelope("x", LogLevel.INFO)) == 0

    def test_slow_clients_lose_the_oldest_frames(
        self, make_ws_app: Callable[..., Any], make_token: Callable[..., str]
    ) -> None:
        conn = ws_module.ClientConnection(
            websocket=None,  # type: ignore[arg-type]
            principal=None,  # type: ignore[arg-type]
            claims=None,  # type: ignore[arg-type]
            queue=asyncio.Queue(maxsize=2),
        )
        for i in range(5):
            conn.enqueue({"n": i})
        assert conn.dropped == 3
        assert [conn.queue.get_nowait()["n"], conn.queue.get_nowait()["n"]] == [3, 4]


class Partition(NamedTuple):
    topic: str


class FakeConsumer:
    """Stands in for ``AIOKafkaConsumer``: fails once, then serves one batch and idles."""

    instances: list[FakeConsumer] = []

    def __init__(self, *topics: str, **_: Any) -> None:
        self.topics = topics
        self.stopped = False
        self.served = False
        FakeConsumer.instances.append(self)

    async def start(self) -> None:
        if len(FakeConsumer.instances) == 1:
            from aiokafka.errors import KafkaConnectionError

            raise KafkaConnectionError("broker down")

    async def getmany(self, **_: Any) -> dict[Any, list[Any]]:
        if self.served:
            await asyncio.sleep(0.05)
            return {}
        self.served = True
        message = SimpleNamespace(value=_log_envelope("payment-service", LogLevel.ERROR))
        return {Partition(LOGS_INGESTED): [message]}

    async def stop(self) -> None:
        self.stopped = True


async def test_kafka_fanout_reconnects_and_dispatches(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeConsumer.instances = []
    monkeypatch.setattr(ws_module, "AIOKafkaConsumer", FakeConsumer)
    monkeypatch.setattr(ws_module, "backoff_delay", lambda *a, **k: 0.01)
    dispatched: list[str] = []

    class Hub:
        def dispatch_raw(self, topic: str, raw: bytes) -> int:
            dispatched.append(topic)
            return 1

    listener = KafkaFanoutListener(Hub(), bootstrap_servers="kafka:9092", client_id="gw")  # type: ignore[arg-type]
    await listener.start()
    for _ in range(100):
        if dispatched:
            break
        await asyncio.sleep(0.02)
    assert dispatched == [LOGS_INGESTED]
    assert listener.connected is True
    assert FakeConsumer.instances[0].stopped  # the failed consumer was closed before retrying
    await listener.stop()
    assert listener.connected is False and FakeConsumer.instances[-1].stopped


async def test_kafka_fanout_survives_an_unexpected_error(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeConsumer.instances = [object()]  # type: ignore[list-item]  # skip the simulated broker outage
    monkeypatch.setattr(ws_module, "AIOKafkaConsumer", FakeConsumer)
    monkeypatch.setattr(ws_module, "backoff_delay", lambda *a, **k: 0.01)
    dispatched: list[str] = []

    class FlakyHub:
        def dispatch_raw(self, topic: str, raw: bytes) -> int:
            if not dispatched:
                dispatched.append("crash")
                raise RuntimeError("bug in dispatch")
            dispatched.append(topic)
            return 1

    listener = KafkaFanoutListener(FlakyHub(), bootstrap_servers="kafka:9092", client_id="gw")  # type: ignore[arg-type]
    await listener.start()
    for _ in range(100):
        if len(dispatched) > 1:
            break
        await asyncio.sleep(0.02)
    await listener.stop()
    assert dispatched == ["crash", LOGS_INGESTED]

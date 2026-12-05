"""WebSocket hub: authenticated real-time fan-out of Kafka events to dashboard clients.

Every gateway instance consumes the relevant topics *without* a consumer group (each instance needs
every event) starting at the latest offset, and pushes frames to subscribed clients whose
permissions and filters match.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from dataclasses import dataclass, field
from typing import Any

from aiokafka import AIOKafkaConsumer
from aiokafka.errors import KafkaError
from fastapi import WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError
from starlette.websockets import WebSocketState

from agentops.common.backoff import backoff_delay
from agentops.common.errors import AppError
from agentops.common.events.envelope import EventEnvelope
from agentops.common.logging import get_logger
from agentops.common.security.principal import Principal
from agentops.common.security.rbac import Permission, roles_at_or_below
from agentops.common.security.tokens import TokenClaims, TokenCodec, TokenType
from agentops.contracts import topics

logger = get_logger(__name__)

TOPIC_CHANNELS: dict[str, str] = {
    topics.LOGS_INGESTED: "logs",
    topics.METRICS_SNAPSHOTS: "metrics",
    topics.SERVICES_HEALTH: "services",
    topics.INCIDENTS_EVENTS: "incidents",
    topics.APPROVALS_EVENTS: "approvals",
    topics.AGENT_EVENTS: "agent",
    topics.REMEDIATION_EVENTS: "agent",  # execution and verification of approved actions
    topics.NOTIFICATIONS_EVENTS: "notifications",
}

#: ``None`` means "any authenticated user" (notifications are filtered per recipient instead).
CHANNEL_PERMISSIONS: dict[str, Permission | None] = {
    "logs": Permission.LOGS_READ,
    "metrics": Permission.METRICS_READ,
    "services": Permission.SERVICES_READ,
    "incidents": Permission.INCIDENTS_READ,
    "approvals": Permission.INCIDENTS_READ,
    "agent": Permission.AGENT_READ,
    "notifications": None,
}

CLOSE_POLICY_VIOLATION = 1008
CLOSE_TRY_AGAIN_LATER = 1013
CLOSE_TOKEN_EXPIRED = 4401


class SubscriptionFilters(BaseModel):
    service: list[str] | None = None
    level: list[str] | None = None
    incident_id: str | None = None


class ClientMessage(BaseModel):
    type: str = Field(pattern="^(auth|subscribe|unsubscribe|pong|ping)$")
    token: str | None = None
    channels: list[str] = Field(default_factory=list)
    filters: SubscriptionFilters | None = None


@dataclass(eq=False)
class ClientConnection:
    websocket: WebSocket
    principal: Principal
    claims: TokenClaims
    queue: asyncio.Queue[dict[str, Any]]
    channels: set[str] = field(default_factory=set)
    filters: SubscriptionFilters = field(default_factory=SubscriptionFilters)
    dropped: int = 0

    def authorized_for(self, channel: str) -> bool:
        if channel not in CHANNEL_PERMISSIONS:
            return False
        required = CHANNEL_PERMISSIONS[channel]
        return required is None or self.principal.has(required)

    def wants(self, channel: str, data: dict[str, Any]) -> bool:
        if channel not in self.channels:
            return False
        f = self.filters
        if channel == "notifications":
            user_id = data.get("user_id")
            role = data.get("audience_role")
            if user_id is not None and user_id != self.principal.subject:
                return False
            # An audience role includes every higher role (engineer notifications reach admins too).
            return role is None or (self.principal.role is not None and role in roles_at_or_below(self.principal.role))
        service = data.get("service")
        if f.service and channel in ("logs", "metrics", "services") and service not in f.service:
            return False
        if f.level and channel == "logs" and data.get("level") not in f.level:
            return False
        return not (
            f.incident_id
            and channel in ("incidents", "approvals", "agent")
            and str(data.get("incident_id")) != f.incident_id
        )

    def enqueue(self, frame: dict[str, Any]) -> None:
        """Bounded queue: slow clients lose the oldest frames instead of stalling the hub."""
        if self.queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self.queue.get_nowait()
                self.dropped += 1
        self.queue.put_nowait(frame)


class WebSocketHub:
    def __init__(
        self,
        codec: TokenCodec,
        *,
        max_connections: int,
        max_connections_per_user: int = 20,
        queue_size: int,
        heartbeat_seconds: float,
        auth_timeout_seconds: float,
    ) -> None:
        self._codec = codec
        self._max_connections = max_connections
        self._max_per_user = max_connections_per_user
        #: Sockets accepted but not yet authenticated count against the global limit too.
        self._pending = 0
        self._queue_size = queue_size
        self._heartbeat = heartbeat_seconds
        self._auth_timeout = auth_timeout_seconds
        self.connections: set[ClientConnection] = set()

    # -- dispatch ----------------------------------------------------------------------------------
    def dispatch(self, channel: str, event_type: str, data: dict[str, Any]) -> int:
        frame = {"channel": channel, "event_type": event_type, "data": data}
        delivered = 0
        for conn in list(self.connections):
            if conn.wants(channel, data):
                conn.enqueue(frame)
                delivered += 1
        return delivered

    def dispatch_raw(self, topic: str, raw: bytes) -> int:
        channel = TOPIC_CHANNELS.get(topic)
        if channel is None:
            return 0
        try:
            envelope = EventEnvelope.from_bytes(raw)
        except ValidationError:
            logger.warning("ws_invalid_envelope", topic=topic)
            return 0
        return self.dispatch(channel, envelope.event_type, envelope.data)

    # -- connection lifecycle ----------------------------------------------------------------------
    def _authenticate(self, token: str | None) -> tuple[Principal, TokenClaims]:
        if not token:
            raise AppError("Missing token")
        claims = self._codec.decode(token, allowed_types={TokenType.ACCESS})
        return Principal.from_claims(claims), claims

    async def handle(self, websocket: WebSocket) -> None:
        if len(self.connections) + self._pending >= self._max_connections:
            await websocket.close(code=CLOSE_TRY_AGAIN_LATER, reason="Too many connections")
            return
        self._pending += 1
        try:
            await websocket.accept()
            token = websocket.query_params.get("token")
            try:
                if token is None:
                    first = await asyncio.wait_for(websocket.receive_json(), self._auth_timeout)
                    token = ClientMessage.model_validate(first).token
                principal, claims = self._authenticate(token)
            except (
                TimeoutError,
                ValidationError,
                AppError,
                WebSocketDisconnect,
                json.JSONDecodeError,
                ValueError,
            ):
                await self._safe_close(websocket, CLOSE_POLICY_VIOLATION, "Authentication required")
                return
        finally:
            self._pending -= 1
        # One user cannot take every slot and lock others out of live updates.
        if sum(1 for c in self.connections if c.principal.subject == principal.subject) >= self._max_per_user:
            await self._safe_close(websocket, CLOSE_TRY_AGAIN_LATER, "Too many connections for this user")
            return

        conn = ClientConnection(websocket, principal, claims, asyncio.Queue(maxsize=self._queue_size))
        self.connections.add(conn)
        logger.info("ws_connected", subject=principal.subject, connections=len(self.connections))
        await websocket.send_json(
            {
                "type": "welcome",
                "subject": principal.subject,
                "channels": sorted(c for c in CHANNEL_PERMISSIONS if conn.authorized_for(c)),
            }
        )
        sender = asyncio.create_task(self._sender(conn))
        heartbeat = asyncio.create_task(self._heartbeat_loop(conn))
        try:
            await self._receiver(conn)
        finally:
            sender.cancel()
            heartbeat.cancel()
            await asyncio.gather(sender, heartbeat, return_exceptions=True)
            self.connections.discard(conn)
            logger.info(
                "ws_disconnected",
                subject=principal.subject,
                dropped=conn.dropped,
                connections=len(self.connections),
            )

    async def _receiver(self, conn: ClientConnection) -> None:
        while True:
            try:
                raw = await conn.websocket.receive_json()
                message = ClientMessage.model_validate(raw)
            except WebSocketDisconnect:
                return
            except (ValidationError, json.JSONDecodeError, ValueError):
                conn.enqueue({"type": "error", "detail": "Invalid message"})
                continue
            except RuntimeError:  # socket already closed by the heartbeat
                return
            if message.type == "subscribe":
                denied = [c for c in message.channels if not conn.authorized_for(c)]
                conn.channels |= {c for c in message.channels if conn.authorized_for(c)}
                if message.filters is not None:
                    conn.filters = message.filters
                conn.enqueue({"type": "subscribed", "channels": sorted(conn.channels), "denied": denied})
            elif message.type == "unsubscribe":
                conn.channels -= set(message.channels)
                conn.enqueue({"type": "subscribed", "channels": sorted(conn.channels), "denied": []})
            elif message.type == "auth":
                try:
                    principal, claims = self._authenticate(message.token)
                except AppError:
                    await self._safe_close(conn.websocket, CLOSE_POLICY_VIOLATION, "Invalid token")
                    return
                if principal.subject != conn.principal.subject:
                    await self._safe_close(conn.websocket, CLOSE_POLICY_VIOLATION, "Subject mismatch")
                    return
                conn.principal, conn.claims = principal, claims
                conn.channels = {c for c in conn.channels if conn.authorized_for(c)}
                conn.enqueue({"type": "reauthenticated", "expires_at": claims.exp})
            elif message.type == "ping":
                conn.enqueue({"type": "pong"})

    async def _sender(self, conn: ClientConnection) -> None:
        while True:
            frame = await conn.queue.get()
            if conn.websocket.application_state != WebSocketState.CONNECTED:
                return
            await conn.websocket.send_json(frame)

    async def _heartbeat_loop(self, conn: ClientConnection) -> None:
        while True:
            await asyncio.sleep(self._heartbeat)
            if time.time() >= conn.claims.exp:
                await self._safe_close(conn.websocket, CLOSE_TOKEN_EXPIRED, "Token expired")
                return
            conn.enqueue({"type": "ping", "ts": int(time.time())})

    @staticmethod
    async def _safe_close(websocket: WebSocket, code: int, reason: str) -> None:
        if websocket.application_state == WebSocketState.CONNECTED:
            with contextlib.suppress(RuntimeError):
                await websocket.close(code=code, reason=reason)


class KafkaFanoutListener:
    """Feeds the hub from Kafka. No consumer group: each gateway instance receives every event."""

    def __init__(self, hub: WebSocketHub, *, bootstrap_servers: str, client_id: str) -> None:
        self._hub = hub
        self._bootstrap_servers = bootstrap_servers
        self._client_id = client_id
        self._task: asyncio.Task[None] | None = None
        self.connected = False

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="ws-kafka-fanout")

    async def _run(self) -> None:
        attempt = 0
        while True:
            consumer = AIOKafkaConsumer(
                *TOPIC_CHANNELS.keys(),
                bootstrap_servers=self._bootstrap_servers,
                client_id=self._client_id,
                group_id=None,
                auto_offset_reset="latest",
                enable_auto_commit=False,
            )
            try:
                await consumer.start()
                self.connected = True
                attempt = 0
                logger.info("ws_fanout_started")
                while True:
                    batches = await consumer.getmany(timeout_ms=500, max_records=500)
                    for partition, messages in batches.items():
                        for message in messages:
                            self._hub.dispatch_raw(partition.topic, message.value)
            except asyncio.CancelledError:
                raise
            except (KafkaError, OSError) as exc:
                delay = backoff_delay(attempt, base=1.0, maximum=30.0)
                attempt += 1
                logger.warning("ws_fanout_error", error=str(exc), retry_in=round(delay, 2))
                await asyncio.sleep(delay)
            except Exception as exc:
                # A bug must not silently end live updates for every client until the gateway restarts.
                delay = backoff_delay(attempt, base=1.0, maximum=30.0)
                attempt += 1
                logger.exception("ws_fanout_crashed", error=f"{type(exc).__name__}: {exc}", retry_in=round(delay, 2))
                await asyncio.sleep(delay)
            finally:
                self.connected = False
                await consumer.stop()

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

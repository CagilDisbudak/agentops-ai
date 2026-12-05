"""Event bus port with Kafka and in-memory adapters."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from aiokafka import AIOKafkaProducer
from aiokafka.errors import KafkaError

from agentops.common.backoff import backoff_delay
from agentops.common.errors import DependencyUnavailableError
from agentops.common.events.envelope import EventEnvelope
from agentops.common.logging import get_logger
from agentops.contracts.events import EventPayload

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class PublishedMessage:
    topic: str
    key: str | None
    value: bytes
    headers: tuple[tuple[str, bytes], ...]

    def envelope(self) -> EventEnvelope:
        return EventEnvelope.from_bytes(self.value)


class EventBus(ABC):
    """Port used by application code. ``publish`` wraps a payload in an envelope."""

    def __init__(self, producer_name: str) -> None:
        self.producer_name = producer_name

    async def publish(self, topic: str, payload: EventPayload, *, key: str | None = None) -> EventEnvelope:
        envelope = EventEnvelope.wrap(payload, producer=self.producer_name, key=key)
        await self.publish_envelope(topic, envelope)
        return envelope

    async def publish_envelope(self, topic: str, envelope: EventEnvelope) -> None:
        headers = [
            ("event_type", envelope.event_type.encode()),
            ("content-type", b"application/json"),
        ]
        if envelope.correlation_id:
            headers.append(("correlation_id", envelope.correlation_id.encode()))
        await self.publish_raw(topic, envelope.to_bytes(), key=envelope.key, headers=headers)

    @abstractmethod
    async def publish_raw(
        self,
        topic: str,
        value: bytes,
        *,
        key: str | None = None,
        headers: list[tuple[str, bytes]] | None = None,
    ) -> None: ...

    async def start(self) -> None:  # noqa: B027 - optional hook
        """Connect to the broker (no-op for in-memory)."""

    async def stop(self) -> None:  # noqa: B027 - optional hook
        """Flush and disconnect (no-op for in-memory)."""

    async def check_ready(self) -> None:  # noqa: B027 - optional hook
        """Raise if the bus cannot publish."""


Subscriber = Callable[[str, bytes], Awaitable[object]]


class InMemoryEventBus(EventBus):
    """Synchronous in-process bus for tests and single-process tooling.

    Subscribers receive ``(topic, raw_value)`` exactly like a Kafka consumer would, so the same
    :class:`~agentops.common.events.consumer.EventProcessor` can be exercised end-to-end.
    """

    def __init__(self, producer_name: str = "test", *, max_messages: int = 10_000) -> None:
        super().__init__(producer_name)
        self.messages: deque[PublishedMessage] = deque(maxlen=max_messages)
        self._subscribers: dict[str, list[Subscriber]] = defaultdict(list)

    def subscribe(self, topic: str, subscriber: Subscriber) -> None:
        self._subscribers[topic].append(subscriber)

    async def publish_raw(
        self,
        topic: str,
        value: bytes,
        *,
        key: str | None = None,
        headers: list[tuple[str, bytes]] | None = None,
    ) -> None:
        self.messages.append(PublishedMessage(topic, key, value, tuple(headers or ())))
        for subscriber in list(self._subscribers.get(topic, [])):
            await subscriber(topic, value)

    def envelopes(self, topic: str | None = None, event_type: str | None = None) -> list[EventEnvelope]:
        result = []
        for message in self.messages:
            if topic is not None and message.topic != topic:
                continue
            try:
                envelope = message.envelope()
            except ValueError:
                continue
            if event_type is None or envelope.event_type == event_type:
                result.append(envelope)
        return result


class KafkaEventBus(EventBus):
    """Idempotent Kafka producer (``acks=all``) that connects in the background with backoff."""

    def __init__(self, producer_name: str, *, bootstrap_servers: str, client_id: str | None = None) -> None:
        super().__init__(producer_name)
        self._bootstrap_servers = bootstrap_servers
        self._client_id = client_id or producer_name
        self._producer: AIOKafkaProducer | None = None
        self._ready = asyncio.Event()
        self._connector: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._connector = asyncio.create_task(self._connect_forever(), name=f"kafka-producer-{self._client_id}")

    async def _connect_forever(self) -> None:
        attempt = 0
        while True:
            producer = AIOKafkaProducer(
                bootstrap_servers=self._bootstrap_servers,
                client_id=self._client_id,
                acks="all",
                enable_idempotence=True,
                linger_ms=5,
                compression_type="gzip",
            )
            try:
                await producer.start()
            except (KafkaError, OSError) as exc:
                await producer.stop()
                delay = backoff_delay(attempt, base=1.0, maximum=30.0)
                logger.warning("kafka_producer_connect_failed", error=str(exc), retry_in=round(delay, 2))
                attempt += 1
                await asyncio.sleep(delay)
                continue
            self._producer = producer
            self._ready.set()
            logger.info("kafka_producer_connected", bootstrap_servers=self._bootstrap_servers)
            return

    async def wait_ready(self, timeout: float) -> bool:
        try:
            await asyncio.wait_for(self._ready.wait(), timeout)
            return True
        except TimeoutError:
            return False

    async def publish_raw(
        self,
        topic: str,
        value: bytes,
        *,
        key: str | None = None,
        headers: list[tuple[str, bytes]] | None = None,
    ) -> None:
        if self._producer is None and not await self.wait_ready(timeout=5.0):
            raise DependencyUnavailableError("Kafka is not available")
        assert self._producer is not None
        try:
            await self._producer.send_and_wait(
                topic, value=value, key=key.encode() if key else None, headers=headers or []
            )
        except KafkaError as exc:
            raise DependencyUnavailableError(f"Failed to publish to {topic}: {exc}") from exc

    async def check_ready(self) -> None:
        if not self._ready.is_set():
            raise DependencyUnavailableError("Kafka producer not connected")

    async def stop(self) -> None:
        if self._connector and not self._connector.done():
            self._connector.cancel()
        if self._producer is not None:
            try:
                await self._producer.flush()
            finally:
                await self._producer.stop()
            self._producer = None
            self._ready.clear()

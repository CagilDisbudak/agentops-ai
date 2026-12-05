"""Reliable event consumption: idempotency, retries with exponential backoff, and dead-lettering.

``EventProcessor`` contains the delivery policy and is transport-agnostic (unit-testable with the
in-memory bus). ``KafkaConsumerWorker`` drives it from a Kafka consumer group with manual commits.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from aiokafka import AIOKafkaConsumer, TopicPartition
from aiokafka.errors import CommitFailedError, KafkaError
from prometheus_client import Counter, Histogram
from pydantic import ValidationError

from agentops.common.backoff import NonRetryableError, backoff_delay
from agentops.common.context import correlation_scope
from agentops.common.db import utcnow
from agentops.common.events.bus import EventBus
from agentops.common.events.envelope import EventEnvelope
from agentops.common.logging import get_logger
from agentops.common.redis import IdempotencyStore
from agentops.contracts.topics import dlq_topic

logger = get_logger(__name__)

EventHandler = Callable[[EventEnvelope], Awaitable[object]]

EVENTS_CONSUMED = Counter(
    "agentops_events_consumed_total",
    "Events handled by consumer groups",
    ["group", "topic", "outcome"],
)
HANDLER_DURATION = Histogram(
    "agentops_event_handler_duration_seconds",
    "Event handler duration",
    ["group", "topic"],
)
CONSUMER_RESTARTS = Counter(
    "agentops_kafka_consumer_restarts_total",
    "Consumer loops restarted after an unexpected error",
    ["group"],
)
COMMIT_FAILURES = Counter(
    "agentops_kafka_commit_failures_total",
    "Offset commits rejected because the group rebalanced (messages are redelivered and deduplicated)",
    ["group"],
)


class ProcessingOutcome(StrEnum):
    PROCESSED = "processed"
    DUPLICATE = "duplicate"
    DEAD_LETTERED = "dead_lettered"


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_retries: int = 5
    base_delay_seconds: float = 0.5
    max_delay_seconds: float = 30.0
    idempotency_ttl_seconds: int = 7 * 24 * 3600


class EventProcessor:
    def __init__(
        self,
        *,
        group_id: str,
        handler: EventHandler,
        dlq_publisher: EventBus,
        idempotency: IdempotencyStore,
        policy: RetryPolicy | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.group_id = group_id
        self._handler = handler
        self._dlq = dlq_publisher
        self._idempotency = idempotency
        self._policy = policy or RetryPolicy()
        self._sleep = sleep

    async def process(self, topic: str, raw: bytes, *, key: str | None = None) -> ProcessingOutcome:
        try:
            envelope = EventEnvelope.from_bytes(raw)
        except ValidationError as exc:
            await self._dead_letter(topic, raw, key=key, envelope=None, error=exc, attempts=0)
            return self._count(topic, ProcessingOutcome.DEAD_LETTERED)

        dedup_key = f"{self.group_id}:{envelope.event_id}"
        if await self._idempotency.is_processed(dedup_key):
            return self._count(topic, ProcessingOutcome.DUPLICATE)

        attempt = 0
        with correlation_scope(envelope.correlation_id):
            while True:
                started = time.perf_counter()
                try:
                    await self._handler(envelope)
                except (NonRetryableError, ValidationError) as exc:
                    await self._dead_letter(topic, raw, key=key, envelope=envelope, error=exc, attempts=attempt + 1)
                    await self._idempotency.mark_processed(dedup_key, self._policy.idempotency_ttl_seconds)
                    return self._count(topic, ProcessingOutcome.DEAD_LETTERED)
                except Exception as exc:
                    attempt += 1
                    if attempt > self._policy.max_retries:
                        await self._dead_letter(topic, raw, key=key, envelope=envelope, error=exc, attempts=attempt)
                        await self._idempotency.mark_processed(dedup_key, self._policy.idempotency_ttl_seconds)
                        return self._count(topic, ProcessingOutcome.DEAD_LETTERED)
                    delay = backoff_delay(
                        attempt - 1,
                        base=self._policy.base_delay_seconds,
                        maximum=self._policy.max_delay_seconds,
                    )
                    logger.warning(
                        "event_handler_retry",
                        group=self.group_id,
                        topic=topic,
                        event_type=envelope.event_type,
                        event_id=str(envelope.event_id),
                        attempt=attempt,
                        retry_in=round(delay, 3),
                        error=str(exc),
                        error_type=type(exc).__name__,
                    )
                    await self._sleep(delay)
                    continue
                finally:
                    HANDLER_DURATION.labels(self.group_id, topic).observe(time.perf_counter() - started)
                await self._idempotency.mark_processed(dedup_key, self._policy.idempotency_ttl_seconds)
                return self._count(topic, ProcessingOutcome.PROCESSED)

    def _count(self, topic: str, outcome: ProcessingOutcome) -> ProcessingOutcome:
        EVENTS_CONSUMED.labels(self.group_id, topic, outcome.value).inc()
        return outcome

    async def _dead_letter(
        self,
        topic: str,
        raw: bytes,
        *,
        key: str | None,
        envelope: EventEnvelope | None,
        error: BaseException,
        attempts: int,
    ) -> None:
        record = {
            "original_topic": topic,
            "consumer_group": self.group_id,
            "error": str(error)[:2000],
            "error_type": type(error).__name__,
            "attempts": attempts,
            "failed_at": utcnow().isoformat(),
            "envelope": envelope.model_dump(mode="json") if envelope else None,
            "raw": None if envelope else raw.decode("utf-8", errors="replace")[:10_000],
        }
        logger.error(
            "event_dead_lettered",
            group=self.group_id,
            topic=topic,
            event_type=envelope.event_type if envelope else None,
            error=str(error)[:500],
            attempts=attempts,
        )
        await self._dlq.publish_raw(
            dlq_topic(topic),
            json.dumps(record).encode("utf-8"),
            key=key or (envelope.key if envelope else None),
            headers=[("error_type", type(error).__name__.encode())],
        )


class KafkaConsumerWorker:
    """Consumes topics with manual offset commits after each message is processed or dead-lettered.

    The loop survives broker restarts: a commit rejected by a group rebalance is skipped (the message is
    redelivered and recognised as a duplicate), and any other error restarts the consumer with backoff
    instead of silently ending consumption while the service still looks healthy.
    """

    def __init__(
        self,
        *,
        bootstrap_servers: str,
        topics: Sequence[str],
        group_id: str,
        processor: EventProcessor,
        auto_offset_reset: str = "earliest",
        client_id: str | None = None,
        max_records: int = 100,
        pause_when: Callable[[], bool] | None = None,
        consumer_factory: Callable[[], AIOKafkaConsumer] | None = None,
        restart_delay_seconds: float = 1.0,
    ) -> None:
        self._pause_when = pause_when
        self.paused = False
        self._bootstrap_servers = bootstrap_servers
        self._topics = list(topics)
        self._group_id = group_id
        self._processor = processor
        self._auto_offset_reset = auto_offset_reset
        self._client_id = client_id or group_id
        self._max_records = max_records
        self._consumer_factory = consumer_factory or self._new_consumer
        self._restart_delay = restart_delay_seconds
        self._consumer: AIOKafkaConsumer | None = None
        self._task: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()
        self.connected = False
        self.restarts = 0

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"kafka-consumer-{self._group_id}")

    def _new_consumer(self) -> AIOKafkaConsumer:
        return AIOKafkaConsumer(
            *self._topics,
            bootstrap_servers=self._bootstrap_servers,
            group_id=self._group_id,
            client_id=self._client_id,
            enable_auto_commit=False,
            auto_offset_reset=self._auto_offset_reset,
        )

    async def _connect(self) -> AIOKafkaConsumer:
        attempt = 0
        while not self._stopping.is_set():
            consumer = self._consumer_factory()
            try:
                await consumer.start()
                logger.info("kafka_consumer_started", group=self._group_id, topics=self._topics)
                return consumer
            except (KafkaError, OSError) as exc:
                await consumer.stop()
                delay = backoff_delay(attempt, base=self._restart_delay, maximum=30.0)
                logger.warning(
                    "kafka_consumer_connect_failed",
                    group=self._group_id,
                    error=str(exc),
                    retry_in=round(delay, 2),
                )
                attempt += 1
                if await self._stopped_within(delay):
                    break
        raise asyncio.CancelledError

    async def _stopped_within(self, seconds: float) -> bool:
        try:
            await asyncio.wait_for(self._stopping.wait(), seconds)
        except TimeoutError:
            return False
        return True

    async def _run(self) -> None:
        failures = 0
        while not self._stopping.is_set():
            try:
                self._consumer = await self._connect()
            except asyncio.CancelledError:
                return
            self.connected = True
            started = time.monotonic()
            try:
                await self._consume(self._consumer)
            except asyncio.CancelledError:
                raise
            except Exception:
                # A consumer that ran for a while starts over with a short delay.
                failures = 0 if time.monotonic() - started > 60 else failures + 1
                delay = backoff_delay(failures, base=self._restart_delay, maximum=30.0)
                self.restarts += 1
                CONSUMER_RESTARTS.labels(self._group_id).inc()
                logger.exception("kafka_consumer_crashed", group=self._group_id, restart_in=round(delay, 2))
                await self._discard_consumer()
                if await self._stopped_within(delay):
                    return
            finally:
                self.connected = False

    async def _consume(self, consumer: AIOKafkaConsumer) -> None:
        while not self._stopping.is_set():
            self._apply_pause(consumer)
            batches = await consumer.getmany(timeout_ms=500, max_records=self._max_records)
            await self._handle_batches(consumer, batches)

    async def _handle_batches(self, consumer: AIOKafkaConsumer, batches: dict[TopicPartition, list[Any]]) -> None:
        for partition, messages in batches.items():
            for message in messages:
                key = message.key.decode() if message.key else None
                await self._processor.process(partition.topic, message.value, key=key)
                offsets = {TopicPartition(partition.topic, partition.partition): message.offset + 1}
                try:
                    await consumer.commit(offsets)
                except CommitFailedError as exc:
                    # The group rebalanced (e.g. the broker restarted). The message was already handled and marked
                    # processed, so its redelivery is skipped as a duplicate. Drop the rest of this batch: after the
                    # rebalance the next fetch starts again from the committed offsets.
                    COMMIT_FAILURES.labels(self._group_id).inc()
                    logger.warning("kafka_commit_failed_rebalance", group=self._group_id, error=str(exc)[:300])
                    return

    async def _discard_consumer(self) -> None:
        consumer, self._consumer = self._consumer, None
        self.paused = False
        if consumer is not None:
            try:
                await consumer.stop()
            except Exception:  # the broken consumer is being replaced anyway
                logger.warning("kafka_consumer_stop_failed", group=self._group_id)

    def _apply_pause(self, consumer: AIOKafkaConsumer) -> None:
        """Pause fetching (while staying in the group) when ``pause_when`` says so; lag then grows."""
        should_pause = bool(self._pause_when and self._pause_when())
        assignment = consumer.assignment()
        if should_pause and not self.paused and assignment:
            consumer.pause(*assignment)
            self.paused = True
            logger.warning("kafka_consumer_paused", group=self._group_id)
        elif not should_pause and self.paused:
            consumer.resume(*assignment)
            self.paused = False
            logger.info("kafka_consumer_resumed", group=self._group_id)

    async def stop(self, grace_seconds: float = 10.0) -> None:
        self._stopping.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(self._task), grace_seconds)
            except (TimeoutError, asyncio.CancelledError):
                self._task.cancel()
            except Exception:  # noqa: S110 - crash already logged in _run
                pass
        if self._consumer is not None:
            await self._consumer.stop()
            self._consumer = None
        logger.info("kafka_consumer_stopped", group=self._group_id)

"""Kafka consumer policy tests: idempotency, retries with backoff, dead-lettering."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from aiokafka import TopicPartition
from aiokafka.errors import CommitFailedError

from agentops.common.backoff import NonRetryableError, backoff_delay, retry_async
from agentops.common.events import (
    EventEnvelope,
    EventProcessor,
    InMemoryEventBus,
    KafkaConsumerWorker,
    ProcessingOutcome,
    RetryPolicy,
)
from agentops.common.redis import InMemoryIdempotencyStore
from agentops.contracts.events import EVENT_REGISTRY, AuditOutcome, AuditRecorded, LogLevel, LogRecorded
from agentops.contracts.topics import AUDIT_EVENTS, dlq_topic


def audit_event() -> AuditRecorded:
    return AuditRecorded(
        occurred_at=datetime.now(UTC),
        actor_type="user",
        action="test.action",
        outcome=AuditOutcome.SUCCESS,
        source_service="tests",
    )


class Recorder:
    def __init__(self, failures: int = 0, exc: Exception | None = None) -> None:
        self.calls = 0
        self.failures = failures
        self.exc = exc or RuntimeError("transient")

    async def __call__(self, envelope: EventEnvelope) -> None:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.exc


async def no_sleep(_: float) -> None:
    return None


def make_processor(handler: Recorder, bus: InMemoryEventBus, max_retries: int = 3) -> EventProcessor:
    return EventProcessor(
        group_id="test-group",
        handler=handler,
        dlq_publisher=bus,
        idempotency=InMemoryIdempotencyStore(),
        policy=RetryPolicy(max_retries=max_retries, base_delay_seconds=0.01, max_delay_seconds=0.05),
        sleep=no_sleep,
    )


def envelope_bytes() -> bytes:
    return EventEnvelope.wrap(audit_event(), producer="tests", key="k").to_bytes()


async def test_processes_and_deduplicates() -> None:
    bus, handler = InMemoryEventBus(), Recorder()
    processor = make_processor(handler, bus)
    raw = envelope_bytes()
    assert await processor.process(AUDIT_EVENTS, raw) == ProcessingOutcome.PROCESSED
    assert await processor.process(AUDIT_EVENTS, raw) == ProcessingOutcome.DUPLICATE
    assert handler.calls == 1
    assert not bus.messages


async def test_retries_transient_failures_then_succeeds() -> None:
    bus, handler = InMemoryEventBus(), Recorder(failures=2)
    assert await make_processor(handler, bus).process(AUDIT_EVENTS, envelope_bytes()) == ProcessingOutcome.PROCESSED
    assert handler.calls == 3
    assert not bus.messages


async def test_dead_letters_after_max_retries() -> None:
    bus, handler = InMemoryEventBus(), Recorder(failures=100)
    processor = make_processor(handler, bus, max_retries=2)
    raw = envelope_bytes()
    assert await processor.process(AUDIT_EVENTS, raw, key="k") == ProcessingOutcome.DEAD_LETTERED
    assert handler.calls == 3  # initial attempt + 2 retries
    [dlq] = list(bus.messages)
    assert dlq.topic == dlq_topic(AUDIT_EVENTS)
    record = json.loads(dlq.value)
    assert record["attempts"] == 3
    assert record["consumer_group"] == "test-group"
    assert record["envelope"]["event_type"] == "audit.recorded"
    # A redelivery after dead-lettering is not processed again.
    assert await processor.process(AUDIT_EVENTS, raw) == ProcessingOutcome.DUPLICATE


async def test_non_retryable_errors_go_straight_to_dlq() -> None:
    bus, handler = InMemoryEventBus(), Recorder(failures=1, exc=NonRetryableError("bad input"))
    assert await make_processor(handler, bus).process(AUDIT_EVENTS, envelope_bytes()) == ProcessingOutcome.DEAD_LETTERED
    assert handler.calls == 1
    assert json.loads(bus.messages[0].value)["error_type"] == "NonRetryableError"


async def test_malformed_messages_are_dead_lettered_with_raw_payload() -> None:
    bus, handler = InMemoryEventBus(), Recorder()
    outcome = await make_processor(handler, bus).process(AUDIT_EVENTS, b'{"not": "an envelope"}')
    assert outcome == ProcessingOutcome.DEAD_LETTERED
    assert handler.calls == 0
    record = json.loads(bus.messages[0].value)
    assert record["envelope"] is None
    assert "not" in record["raw"]


async def test_in_memory_bus_delivers_to_subscribers() -> None:
    bus, handler = InMemoryEventBus("producer-x"), Recorder()
    processor = make_processor(handler, bus)
    bus.subscribe(AUDIT_EVENTS, processor.process)
    envelope = await bus.publish(AUDIT_EVENTS, audit_event(), key="actor")
    assert handler.calls == 1
    assert envelope.producer == "producer-x"
    assert bus.envelopes(AUDIT_EVENTS, "audit.recorded")[0].event_id == envelope.event_id
    headers = dict(bus.messages[0].headers)
    assert headers["event_type"] == b"audit.recorded"


class TestEnvelope:
    def test_payload_type_mismatch_is_non_retryable(self) -> None:
        envelope = EventEnvelope.wrap(audit_event(), producer="tests")
        with pytest.raises(NonRetryableError):
            envelope.payload(LogRecorded)

    def test_future_version_is_rejected(self) -> None:
        envelope = EventEnvelope.wrap(audit_event(), producer="tests").model_copy(update={"event_version": 99})
        with pytest.raises(NonRetryableError, match="version"):
            envelope.payload(AuditRecorded)

    def test_payload_validation_rejects_invalid_levels(self) -> None:
        envelope = EventEnvelope(
            event_type="log.recorded",
            producer="t",
            data={"timestamp": "2026-01-01T00:00:00Z", "service": "s", "level": "LOUD", "message": "m"},
        )
        with pytest.raises(ValueError, match="level"):
            envelope.payload(LogRecorded)

    def test_registry_covers_documented_events(self) -> None:
        assert {
            "log.recorded",
            "incident.created",
            "approval.decided",
            "audit.recorded",
        } <= EVENT_REGISTRY.keys()
        assert LogLevel.CRITICAL.value == "CRITICAL"


class TestBackoff:
    def test_delay_is_capped_and_jittered(self) -> None:
        for attempt in range(10):
            delay = backoff_delay(attempt, base=0.5, maximum=4.0)
            assert 0 < delay <= 4.0
        assert backoff_delay(3, base=1.0, maximum=100.0, jitter=False) == 8.0

    async def test_retry_async_succeeds_and_respects_non_retryable(self) -> None:
        calls = 0

        async def flaky() -> str:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise ConnectionError("down")
            return "ok"

        assert await retry_async(flaky, attempts=5, base=0.001, maximum=0.01, sleep=no_sleep) == "ok"

        async def fatal() -> None:
            raise NonRetryableError("no")

        with pytest.raises(NonRetryableError):
            await retry_async(fatal, attempts=5, base=0.001, maximum=0.01, sleep=no_sleep)

    async def test_retry_async_raises_after_last_attempt(self) -> None:
        async def always_fail() -> None:
            raise ConnectionError("down")

        with pytest.raises(ConnectionError):
            await retry_async(always_fail, attempts=2, base=0.001, maximum=0.01, sleep=no_sleep)


class FakeConsumer:
    def __init__(self) -> None:
        self.paused: set[str] = set()

    def assignment(self) -> set[str]:
        return {"demo.orders-0", "demo.orders-1"}

    def pause(self, *partitions: str) -> None:
        self.paused |= set(partitions)

    def resume(self, *partitions: str) -> None:
        self.paused -= set(partitions)


def test_consumer_worker_pauses_and_resumes_on_demand() -> None:
    from agentops.common.events import KafkaConsumerWorker

    failing = False
    worker = KafkaConsumerWorker(
        bootstrap_servers="unused:9092",
        topics=["demo.orders"],
        group_id="g",
        processor=make_processor(Recorder(), InMemoryEventBus()),
        pause_when=lambda: failing,
    )
    consumer = FakeConsumer()
    worker._apply_pause(consumer)  # type: ignore[arg-type]
    assert not worker.paused and not consumer.paused
    failing = True
    worker._apply_pause(consumer)  # type: ignore[arg-type]
    assert worker.paused and consumer.paused == consumer.assignment()
    failing = False
    worker._apply_pause(consumer)  # type: ignore[arg-type]
    assert not worker.paused and not consumer.paused


# -- consumer loop resilience (a broker restart must not end consumption) ------------------------------------
class FakeMessage:
    def __init__(self, raw: bytes, offset: int) -> None:
        self.key = b"k"
        self.value = raw
        self.offset = offset


class LoopConsumer:
    """Stands in for AIOKafkaConsumer: serves batches, then idles; can fail commits or fetches."""

    def __init__(self, batches: list[dict], *, commit_failures: int = 0, fetch_error: Exception | None = None) -> None:
        self.batches = batches
        self.commit_failures = commit_failures
        self.fetch_error = fetch_error
        self.commits: list[int] = []
        self.started = self.stopped = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    def assignment(self) -> set[str]:
        return set()

    async def getmany(self, timeout_ms: int, max_records: int) -> dict:
        if self.fetch_error is not None:
            raise self.fetch_error
        if self.batches:
            return self.batches.pop(0)
        await asyncio.sleep(0.005)
        return {}

    async def commit(self, offsets: dict) -> None:
        if self.commit_failures:
            self.commit_failures -= 1
            raise CommitFailedError("rebalanced")
        self.commits.extend(offsets.values())


async def wait_until(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    end = asyncio.get_running_loop().time() + timeout
    while not predicate():
        assert asyncio.get_running_loop().time() < end, "condition not reached"
        await asyncio.sleep(0.005)


def worker_with(consumers: list[LoopConsumer], handler: Recorder) -> KafkaConsumerWorker:
    queue = list(consumers)
    return KafkaConsumerWorker(
        bootstrap_servers="unused:9092",
        topics=[AUDIT_EVENTS],
        group_id="g",
        processor=make_processor(handler, InMemoryEventBus()),
        consumer_factory=lambda: queue.pop(0),  # type: ignore[arg-type,return-value]
        restart_delay_seconds=0.01,
    )


async def test_commit_rejected_by_rebalance_keeps_consuming_and_skips_the_redelivery() -> None:
    tp = TopicPartition(AUDIT_EVENTS, 0)
    first, second = envelope_bytes(), envelope_bytes()
    # The first commit fails (group rebalanced); after the rebalance the broker redelivers message 0.
    consumer = LoopConsumer(
        [{tp: [FakeMessage(first, 0)]}, {tp: [FakeMessage(first, 0), FakeMessage(second, 1)]}],
        commit_failures=1,
    )
    handler = Recorder()
    worker = worker_with([consumer], handler)
    await worker.start()
    await wait_until(lambda: consumer.commits == [1, 2])
    await worker.stop()
    assert handler.calls == 2  # the redelivered message was recognised as a duplicate
    assert worker.restarts == 0


async def test_unexpected_error_restarts_the_consumer() -> None:
    tp = TopicPartition(AUDIT_EVENTS, 0)
    broken = LoopConsumer([], fetch_error=RuntimeError("connection reset"))
    healthy = LoopConsumer([{tp: [FakeMessage(envelope_bytes(), 0)]}])
    handler = Recorder()
    worker = worker_with([broken, healthy], handler)
    await worker.start()
    await wait_until(lambda: healthy.commits == [1])
    await worker.stop()
    assert broken.stopped and worker.restarts == 1
    assert handler.calls == 1

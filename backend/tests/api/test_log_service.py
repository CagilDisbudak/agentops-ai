"""Log collection service tests (FR-OBS-1..4)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from asgi_lifespan import LifespanManager
from pydantic import SecretStr
from redis.asyncio import Redis

from agentops.common.config import Environment
from agentops.common.db import Database
from agentops.common.events import EventEnvelope, InMemoryEventBus
from agentops.common.security.tokens import TokenType
from agentops.contracts.events import LogLevel, LogRecorded
from agentops.contracts.topics import LOGS_INGESTED, LOGS_RAW, dlq_topic
from agentops.logs.config import LogSettings
from agentops.logs.main import LogContainer, build_container, create_log_app
from tests.conftest import DATABASE_URL, TEST_JWT_SECRET, bearer

NOW = datetime.now(UTC).replace(microsecond=0)


def record(service: str, level: LogLevel, message: str, minutes_ago: float = 0, **extra: object) -> LogRecorded:
    return LogRecorded(
        timestamp=NOW - timedelta(minutes=minutes_ago), service=service, level=level, message=message, **extra
    )  # type: ignore[arg-type]


@pytest.fixture
async def log_env(database: Database, redis: Redis) -> AsyncIterator[tuple[httpx.AsyncClient, InMemoryEventBus]]:
    bus = InMemoryEventBus("log-service")
    settings = LogSettings(
        environment=Environment.TEST,
        database_url=DATABASE_URL,
        kafka_enabled=False,
        jwt_secret=SecretStr(TEST_JWT_SECRET),
        log_json=False,
        log_level="WARNING",
        max_ingest_batch=3,
    )

    def factory(s: LogSettings) -> LogContainer:
        return build_container(s, redis=redis, bus=bus, db=database)

    app = create_log_app(settings, container_factory=factory)
    async with (
        LifespanManager(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://logs") as client,
    ):
        yield client, bus


async def produce(bus: InMemoryEventBus, *records: LogRecorded) -> list[EventEnvelope]:
    return [await bus.publish(LOGS_RAW, r, key=r.service) for r in records]


async def test_consumes_raw_logs_stores_and_announces(
    log_env: tuple[httpx.AsyncClient, InMemoryEventBus], make_token: Callable[..., str]
) -> None:
    client, bus = log_env
    [envelope] = await produce(
        bus,
        record(
            "payment-service",
            LogLevel.ERROR,
            "Database connection failed",
            trace_id="t-1",
            request_id="r-1",
            exception_type="ConnectionRefusedError",
            attributes={"db_system": "postgresql"},
        ),
    )
    [ingested] = bus.envelopes(LOGS_INGESTED)
    assert ingested.data["service"] == "payment-service"
    assert ingested.data["id"] >= 1

    page = (await client.get("/api/v1/logs", headers=bearer(make_token(role="viewer")))).json()
    [entry] = page["items"]
    assert entry["message"] == "Database connection failed"
    assert entry["trace_id"] == "t-1"
    assert entry["attributes"] == {"db_system": "postgresql"}

    # Redelivery of the same Kafka message is ignored (idempotent on event_id).
    await bus.publish_raw(LOGS_RAW, envelope.to_bytes())
    assert len(bus.envelopes(LOGS_INGESTED)) == 1


async def test_invalid_records_are_dead_lettered(log_env: tuple[httpx.AsyncClient, InMemoryEventBus]) -> None:
    _, bus = log_env
    bad = EventEnvelope(
        event_type="log.recorded",
        producer="x",
        data={"timestamp": NOW.isoformat(), "service": "s", "level": "LOUD", "message": "m"},
    )
    await bus.publish_envelope(LOGS_RAW, bad)
    [dlq] = [m for m in bus.messages if m.topic == dlq_topic(LOGS_RAW)]
    assert json.loads(dlq.value)["error_type"] == "NonRetryableError"
    assert bus.envelopes(LOGS_INGESTED) == []


async def test_search_filters_and_cursor_pagination(
    log_env: tuple[httpx.AsyncClient, InMemoryEventBus], make_token: Callable[..., str]
) -> None:
    client, bus = log_env
    await produce(
        bus,
        *[record("order-service", LogLevel.INFO, f"Order confirmed {i}", minutes_ago=10 - i) for i in range(5)],
        record(
            "payment-service",
            LogLevel.ERROR,
            "Database connection failed: connection refused",
            minutes_ago=1,
            exception_type="ConnectionRefusedError",
            trace_id="trace-x",
        ),
        record("payment-service", LogLevel.WARNING, "Payment declined", minutes_ago=2),
        record(
            "inventory-service",
            LogLevel.CRITICAL,
            "Fatal error: worker process is terminating",
            minutes_ago=3,
        ),
    )
    headers = bearer(make_token(role="viewer"))

    async def search(**params: object) -> dict[str, object]:
        response = await client.get("/api/v1/logs", headers=headers, params=params)
        assert response.status_code == 200, response.text
        body: dict[str, object] = response.json()
        return body

    errors = await search(level=["ERROR", "CRITICAL"])
    assert [i["service"] for i in errors["items"]] == ["payment-service", "inventory-service"]  # type: ignore[index]
    assert (await search(service="payment-service", level="WARNING"))["items"][0]["message"] == "Payment declined"  # type: ignore[index]
    assert len((await search(trace_id="trace-x"))["items"]) == 1  # type: ignore[arg-type]
    assert len((await search(q="connection refused"))["items"]) == 1  # type: ignore[arg-type]
    assert len((await search(q="ConnectionRefusedError"))["items"]) == 1  # type: ignore[arg-type]
    assert len((await search(exception_type="ConnectionRefusedError"))["items"]) == 1  # type: ignore[arg-type]
    recent = await search(start=(NOW - timedelta(minutes=2, seconds=30)).isoformat())
    assert len(recent["items"]) == 2  # type: ignore[arg-type]

    # Cursor pagination walks every entry exactly once, newest first.
    seen: list[str] = []
    cursor = None
    while True:
        page = await search(limit=3, **({"cursor": cursor} if cursor else {}))
        seen += [i["message"] for i in page["items"]]  # type: ignore[attr-defined]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == 8 and len(set(seen)) == 8
    assert seen[0] == "Database connection failed: connection refused"
    assert seen[-1] == "Order confirmed 0"
    assert (await client.get("/api/v1/logs", headers=headers, params={"cursor": "!!bad"})).status_code == 400


async def test_stats_and_single_entry(
    log_env: tuple[httpx.AsyncClient, InMemoryEventBus], make_token: Callable[..., str]
) -> None:
    client, bus = log_env
    await produce(
        bus,
        record("order-service", LogLevel.INFO, "a", minutes_ago=1),
        record("order-service", LogLevel.ERROR, "b", minutes_ago=1),
        record("user-service", LogLevel.INFO, "c", minutes_ago=2),
        record("user-service", LogLevel.INFO, "old", minutes_ago=120),
    )
    headers = bearer(make_token(role="viewer"))
    stats = (await client.get("/api/v1/logs/stats", headers=headers, params={"window_minutes": 60})).json()
    assert stats["by_level"] == {"INFO": 2, "ERROR": 1}
    assert stats["by_service"]["order-service"] == {"INFO": 1, "ERROR": 1}
    assert sum(sum(b["counts"].values()) for b in stats["series"]) == 3

    entry_id = bus.envelopes(LOGS_INGESTED)[0].data["id"]
    assert (await client.get(f"/api/v1/logs/{entry_id}", headers=headers)).json()["message"] == "a"
    assert (await client.get("/api/v1/logs/999999", headers=headers)).status_code == 404


async def test_http_ingest_requires_service_scope(
    log_env: tuple[httpx.AsyncClient, InMemoryEventBus], make_token: Callable[..., str]
) -> None:
    client, bus = log_env
    payload = {"records": [record("external-app", LogLevel.INFO, "hello").model_dump(mode="json")]}
    engineer = bearer(make_token(role="engineer"))
    assert (await client.post("/api/v1/logs/ingest", headers=engineer, json=payload)).status_code == 403
    ingester = bearer(make_token(token_type=TokenType.SERVICE, subject="service:collector", scopes=["logs:ingest"]))
    response = await client.post("/api/v1/logs/ingest", headers=ingester, json=payload)
    assert response.status_code == 202
    assert response.json() == {"accepted": 1}
    assert bus.envelopes(LOGS_INGESTED)[0].data["service"] == "external-app"
    too_many = {"records": payload["records"] * 4}
    assert (await client.post("/api/v1/logs/ingest", headers=ingester, json=too_many)).status_code == 422


async def test_logs_require_permission(log_env: tuple[httpx.AsyncClient, InMemoryEventBus]) -> None:
    client, _ = log_env
    assert (await client.get("/api/v1/logs")).status_code == 401


async def test_retention_deletes_old_entries(database: Database, redis: Redis) -> None:
    from agentops.logs.service import LogIngestService

    bus = InMemoryEventBus()
    service = LogIngestService(database, bus)
    for minutes in (0, 60 * 24 * 10):
        envelope = EventEnvelope.wrap(record("s", LogLevel.INFO, "m", minutes_ago=minutes), producer="t")
        await service.handle_raw(envelope)
    assert await service.enforce_retention(days=7) == 1

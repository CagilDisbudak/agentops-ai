"""Log collection service composition root."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI
from redis.asyncio import Redis

from agentops.common.app import create_app
from agentops.common.db import Database
from agentops.common.events import (
    EventBus,
    EventProcessor,
    InMemoryEventBus,
    KafkaConsumerWorker,
    KafkaEventBus,
    RetryPolicy,
)
from agentops.common.lifecycle import ResourceStack
from agentops.common.logging import get_logger
from agentops.common.redis import DistributedLock, RedisIdempotencyStore, create_redis
from agentops.contracts.topics import LOGS_RAW
from agentops.logs import models  # noqa: F401 - register ORM models
from agentops.logs.api import router
from agentops.logs.config import LogSettings, get_settings
from agentops.logs.service import LogIngestService

logger = get_logger(__name__)


@dataclass
class LogContainer:
    settings: LogSettings
    db: Database
    redis: Redis
    bus: EventBus
    ingest: LogIngestService


def build_container(
    settings: LogSettings,
    *,
    redis: Redis | None = None,
    bus: EventBus | None = None,
    db: Database | None = None,
) -> LogContainer:
    bus = bus or (
        KafkaEventBus(settings.service_name, bootstrap_servers=settings.kafka_bootstrap_servers)
        if settings.kafka_enabled
        else InMemoryEventBus(settings.service_name)
    )
    db = db or Database(
        settings.database_url,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
    )
    return LogContainer(
        settings=settings,
        db=db,
        redis=redis or create_redis(settings.redis_url),
        bus=bus,
        ingest=LogIngestService(db, bus),
    )


def create_log_app(
    settings: LogSettings | None = None,
    *,
    container_factory: Callable[[LogSettings], LogContainer] = build_container,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = container_factory(settings)
        app.state.container = container
        stack = ResourceStack(grace_seconds=settings.shutdown_grace_seconds)
        stack.push("database", container.db.dispose)
        stack.push("redis", container.redis.aclose)
        app.state.health_checks.update({"database": container.db.ping, "redis": container.redis.ping})

        await container.bus.start()
        stack.push("event-bus", container.bus.stop)
        processor = EventProcessor(
            group_id=settings.consumer_group,
            handler=container.ingest.handle_raw,
            dlq_publisher=container.bus,
            idempotency=RedisIdempotencyStore(container.redis),
            policy=RetryPolicy(
                max_retries=settings.kafka_max_retries,
                base_delay_seconds=settings.kafka_retry_base_delay_seconds,
                max_delay_seconds=settings.kafka_retry_max_delay_seconds,
                idempotency_ttl_seconds=settings.kafka_idempotency_ttl_seconds,
            ),
        )
        if settings.kafka_enabled:
            app.state.health_checks["kafka"] = container.bus.check_ready
            worker = KafkaConsumerWorker(
                bootstrap_servers=settings.kafka_bootstrap_servers,
                topics=[LOGS_RAW],
                group_id=settings.consumer_group,
                processor=processor,
                max_records=500,
            )
            await worker.start()
            stack.push("logs-consumer", lambda: worker.stop(settings.shutdown_grace_seconds))
        elif isinstance(container.bus, InMemoryEventBus):
            container.bus.subscribe(LOGS_RAW, processor.process)

        async def retention_loop() -> None:
            while True:
                await asyncio.sleep(settings.retention_interval_seconds)
                lock = DistributedLock(
                    container.redis, "log-retention", ttl_ms=int(settings.retention_interval_seconds * 900)
                )
                if await lock.acquire(timeout=0):
                    try:
                        await container.ingest.enforce_retention(settings.retention_days)
                    except Exception as exc:
                        logger.warning("log_retention_failed", error=str(exc))

        stack.spawn("log-retention", retention_loop())
        logger.info("service_started")
        try:
            yield
        finally:
            app.state.shutting_down = True
            await stack.aclose()
            logger.info("service_stopped")

    app = create_app(
        settings,
        title="AgentOps Log Collection Service",
        description="Ingests structured logs (Kafka `logs.raw` and HTTP), stores them and serves search.",
        lifespan=lifespan,
    )
    app.state.service_info = {"dependencies": ["postgres", "redis", "kafka"]}
    app.include_router(router)
    return app

"""Notification service composition root."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from fastapi import FastAPI
from redis.asyncio import Redis

from agentops.common.app import create_app
from agentops.common.audit import AuditEmitter
from agentops.common.db import Database
from agentops.common.events import (
    EventBus,
    EventEnvelope,
    EventProcessor,
    InMemoryEventBus,
    KafkaConsumerWorker,
    KafkaEventBus,
    RetryPolicy,
)
from agentops.common.lifecycle import ResourceStack
from agentops.common.logging import get_logger
from agentops.common.redis import RedisIdempotencyStore, create_redis
from agentops.contracts.topics import APPROVALS_EVENTS, INCIDENTS_EVENTS, NOTIFICATIONS_EVENTS
from agentops.notifications import models  # noqa: F401 - register ORM models
from agentops.notifications.api import router
from agentops.notifications.config import NotificationSettings, get_settings
from agentops.notifications.senders import EmailSender, Resolver, Sender, SlackSender, WebhookSender, _resolve
from agentops.notifications.service import DeliveryWorker, NotificationService

logger = get_logger(__name__)


@dataclass
class NotificationContainer:
    settings: NotificationSettings
    db: Database
    redis: Redis
    bus: EventBus
    audit: AuditEmitter
    worker: DeliveryWorker
    http: httpx.AsyncClient


def build_container(
    settings: NotificationSettings,
    *,
    redis: Redis | None = None,
    bus: EventBus | None = None,
    db: Database | None = None,
    http: httpx.AsyncClient | None = None,
    senders: dict[str, Sender] | None = None,
    resolver: Resolver = _resolve,
) -> NotificationContainer:
    bus = bus or (
        KafkaEventBus(settings.service_name, bootstrap_servers=settings.kafka_bootstrap_servers)
        if settings.kafka_enabled
        else InMemoryEventBus(settings.service_name)
    )
    db = db or Database(
        settings.database_url, pool_size=settings.database_pool_size, max_overflow=settings.database_max_overflow
    )
    # No redirects: a public webhook must not bounce the request to an internal address.
    http = http or httpx.AsyncClient(follow_redirects=False)
    senders = senders or {
        "webhook": WebhookSender(http, settings, resolver),
        "slack": SlackSender(http, settings),
        "email": EmailSender(settings),
    }
    return NotificationContainer(
        settings=settings,
        db=db,
        redis=redis or create_redis(settings.redis_url),
        bus=bus,
        audit=AuditEmitter(bus, source_service=settings.service_name),
        worker=DeliveryWorker(db, settings, senders),
        http=http,
    )


def event_handler(container: NotificationContainer) -> Callable[[EventEnvelope], Awaitable[None]]:
    async def handle(envelope: EventEnvelope) -> None:
        async with container.db.session() as session:
            created = await NotificationService(session, settings=container.settings).ingest(envelope)
        if created is not None:  # announced after commit; the gateway fans it out over WebSocket
            await container.bus.publish(NOTIFICATIONS_EVENTS, created, key=str(created.user_id or "broadcast"))

    return handle


def create_notification_app(
    settings: NotificationSettings | None = None,
    *,
    container_factory: Callable[[NotificationSettings], NotificationContainer] = build_container,
    run_worker: bool = True,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = container_factory(settings)
        app.state.container = container
        stack = ResourceStack(grace_seconds=settings.shutdown_grace_seconds)
        stack.push("database", container.db.dispose)
        stack.push("redis", container.redis.aclose)
        stack.push("http", container.http.aclose)
        app.state.health_checks.update({"database": container.db.ping, "redis": container.redis.ping})

        await container.bus.start()
        stack.push("event-bus", container.bus.stop)
        processor = EventProcessor(
            group_id=settings.consumer_group,
            handler=event_handler(container),
            dlq_publisher=container.bus,
            idempotency=RedisIdempotencyStore(container.redis),
            policy=RetryPolicy(
                max_retries=settings.kafka_max_retries,
                base_delay_seconds=settings.kafka_retry_base_delay_seconds,
                max_delay_seconds=settings.kafka_retry_max_delay_seconds,
            ),
        )
        if settings.kafka_enabled:
            app.state.health_checks["kafka"] = container.bus.check_ready
            consumer = KafkaConsumerWorker(
                bootstrap_servers=settings.kafka_bootstrap_servers,
                topics=[INCIDENTS_EVENTS, APPROVALS_EVENTS],
                group_id=settings.consumer_group,
                processor=processor,
            )
            await consumer.start()
            stack.push("event-consumer", lambda: consumer.stop(settings.shutdown_grace_seconds))
        elif isinstance(container.bus, InMemoryEventBus):
            container.bus.subscribe(INCIDENTS_EVENTS, processor.process)
            container.bus.subscribe(APPROVALS_EVENTS, processor.process)

        async def delivery_loop() -> None:
            while True:
                try:
                    if await container.worker.run_once() == 0:
                        await asyncio.sleep(settings.delivery_poll_interval_seconds)
                except Exception:
                    logger.exception("delivery_loop_failed")
                    await asyncio.sleep(settings.delivery_poll_interval_seconds)

        if run_worker:
            stack.spawn("delivery-worker", delivery_loop())
        logger.info("service_started", smtp=bool(settings.smtp_host))
        try:
            yield
        finally:
            app.state.shutting_down = True
            await stack.aclose()
            logger.info("service_stopped")

    app = create_app(
        settings,
        title="AgentOps Notification Service",
        description="In-app notifications, signed webhooks, Slack and email for incident and approval events.",
        lifespan=lifespan,
    )
    app.state.service_info = {"dependencies": ["postgres", "redis", "kafka"]}
    app.include_router(router)
    return app

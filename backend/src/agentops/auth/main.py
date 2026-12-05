"""Auth service composition root."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI
from redis.asyncio import Redis

from agentops.auth import models  # noqa: F401 - register ORM models
from agentops.auth.api import audit_router, auth_router, users_router
from agentops.auth.config import AuthSettings, get_settings
from agentops.auth.service import AuditService, BootstrapService
from agentops.common.app import create_app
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
from agentops.common.redis import DistributedLock, RateLimiter, RedisIdempotencyStore, create_redis
from agentops.common.security.passwords import PasswordHasher
from agentops.common.security.tokens import TokenCodec
from agentops.contracts.topics import AUDIT_EVENTS

logger = get_logger(__name__)


@dataclass
class AuthContainer:
    settings: AuthSettings
    db: Database
    redis: Redis
    bus: EventBus
    hasher: PasswordHasher
    codec: TokenCodec
    rate_limiter: RateLimiter


def build_container(settings: AuthSettings) -> AuthContainer:
    redis = create_redis(settings.redis_url)
    bus: EventBus = (
        KafkaEventBus(settings.service_name, bootstrap_servers=settings.kafka_bootstrap_servers)
        if settings.kafka_enabled
        else InMemoryEventBus(settings.service_name)
    )
    return AuthContainer(
        settings=settings,
        db=Database(
            settings.database_url,
            echo=settings.database_echo,
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
        ),
        redis=redis,
        bus=bus,
        hasher=PasswordHasher(),
        codec=TokenCodec.from_settings(settings),
        rate_limiter=RateLimiter(redis),
    )


def create_auth_app(
    settings: AuthSettings | None = None,
    *,
    container_factory: Callable[[AuthSettings], AuthContainer] = build_container,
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

        bootstrap_lock = DistributedLock(container.redis, "auth-bootstrap", ttl_ms=60_000)
        async with bootstrap_lock.hold(timeout=60), container.db.session() as session:
            summary = await BootstrapService(session=session, settings=settings, hasher=container.hasher).run()
        logger.info("bootstrap_completed", **summary)

        await container.bus.start()
        stack.push("event-bus", container.bus.stop)

        if settings.kafka_enabled:
            app.state.health_checks["kafka"] = container.bus.check_ready

            async def handle_audit(envelope: EventEnvelope) -> None:
                async with container.db.session() as session:
                    await AuditService(session).ingest(envelope)

            worker = KafkaConsumerWorker(
                bootstrap_servers=settings.kafka_bootstrap_servers,
                topics=[AUDIT_EVENTS],
                group_id=settings.audit_consumer_group,
                processor=EventProcessor(
                    group_id=settings.audit_consumer_group,
                    handler=handle_audit,
                    dlq_publisher=container.bus,
                    idempotency=RedisIdempotencyStore(container.redis),
                    policy=RetryPolicy(
                        max_retries=settings.kafka_max_retries,
                        base_delay_seconds=settings.kafka_retry_base_delay_seconds,
                        max_delay_seconds=settings.kafka_retry_max_delay_seconds,
                        idempotency_ttl_seconds=settings.kafka_idempotency_ttl_seconds,
                    ),
                ),
            )
            await worker.start()
            stack.push("audit-consumer", lambda: worker.stop(settings.shutdown_grace_seconds))

        logger.info("service_started")
        try:
            yield
        finally:
            app.state.shutting_down = True
            await stack.aclose()
            logger.info("service_stopped")

    app = create_app(
        settings,
        title="AgentOps Auth Service",
        description="Users, JWT access/refresh tokens, RBAC, service credentials and the audit trail.",
        lifespan=lifespan,
    )
    app.include_router(auth_router)
    app.include_router(users_router)
    app.include_router(audit_router)
    return app

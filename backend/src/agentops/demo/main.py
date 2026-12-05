"""Composition root shared by the four demo services (role selected with ``DEMO_ROLE``)."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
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
from agentops.common.log_shipping import LogShipper
from agentops.common.logging import get_logger
from agentops.common.redis import DistributedLock, RedisIdempotencyStore, create_redis
from agentops.common.tracing import TraceContextMiddleware
from agentops.contracts.topics import DEMO_ORDERS
from agentops.demo import models  # noqa: F401 - register ORM models
from agentops.demo.admin import router as admin_router
from agentops.demo.config import ROLE_DEPENDENCIES, ROLE_DISPLAY_NAMES, DemoSettings, get_settings
from agentops.demo.database import FaultAwareDatabase
from agentops.demo.faults import CONTROL_LOGGER, FaultInjector, FaultMiddleware, FaultType
from agentops.demo.routes import ROLE_ROUTERS, PeerClients, reserve_stock, restock
from agentops.demo.seed import seed_products, seed_users

logger = get_logger(__name__)


@dataclass
class DemoContainer:
    settings: DemoSettings
    db: FaultAwareDatabase
    redis: Redis
    bus: EventBus
    faults: FaultInjector
    audit: AuditEmitter
    peers: PeerClients | None = None


def build_container(
    settings: DemoSettings,
    *,
    redis: Redis | None = None,
    bus: EventBus | None = None,
    database: Database | None = None,
    peer_transport: httpx.AsyncBaseTransport | None = None,
    faults: FaultInjector | None = None,
) -> DemoContainer:
    bus = bus or (
        KafkaEventBus(settings.service_name, bootstrap_servers=settings.kafka_bootstrap_servers)
        if settings.kafka_enabled
        else InMemoryEventBus(settings.service_name)
    )
    faults = faults or FaultInjector(
        service=settings.service_name, role=settings.demo_role, crash_exit_code=settings.crash_exit_code
    )
    primary = database or Database(
        settings.database_url,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
    )
    return DemoContainer(
        settings=settings,
        db=FaultAwareDatabase(primary, failure_url=settings.db_failure_url, faults=faults),
        redis=redis or create_redis(settings.redis_url),
        bus=bus,
        faults=faults,
        audit=AuditEmitter(bus, source_service=settings.service_name),
        peers=PeerClients(settings, transport=peer_transport) if settings.demo_role == "order" else None,
    )


async def _periodic(interval: float, action: Callable[[], object]) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            result = action()
            if asyncio.iscoroutine(result):
                await result
        except Exception as exc:  # keep background loops alive; failures are logged by the action
            logger.debug("periodic_task_failed", error=str(exc))


def create_demo_app(
    settings: DemoSettings | None = None,
    *,
    container_factory: Callable[[DemoSettings], DemoContainer] = build_container,
) -> FastAPI:
    settings = settings or get_settings()
    role = settings.demo_role

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = container_factory(settings)
        app.state.container = container
        stack = ResourceStack(grace_seconds=settings.shutdown_grace_seconds)
        stack.push("database", container.db.dispose)
        stack.push("redis", container.redis.aclose)
        stack.push("faults", lambda: asyncio.to_thread(container.faults.shutdown))
        app.state.health_checks.update({"database": container.db.ping, "redis": container.redis.ping})

        if role in ("user", "inventory"):
            lock = DistributedLock(container.redis, f"demo-seed-{role}", ttl_ms=60_000)
            async with lock.hold(timeout=60), container.db.primary.session() as session:
                seeded = await (
                    seed_users(session, settings.seed_users)
                    if role == "user"
                    else seed_products(session, settings.seed_products)
                )
            logger.info("seed_completed", role=role, created=seeded)

        await container.bus.start()
        stack.push("event-bus", container.bus.stop)
        if settings.kafka_enabled:
            app.state.health_checks["kafka"] = container.bus.check_ready

        if settings.log_shipping_enabled:
            shipper = LogShipper(container.bus, service=settings.service_name, exclude_loggers=(CONTROL_LOGGER,))
            await shipper.start()
            app.state.log_shipper = shipper
            stack.push("log-shipper", shipper.stop)

        if container.peers is not None:
            stack.push("peer-clients", container.peers.aclose)

        if role == "inventory":

            async def handle_order(envelope: EventEnvelope) -> None:
                await reserve_stock(container.db, envelope)

            processor = EventProcessor(
                group_id=settings.inventory_consumer_group,
                handler=handle_order,
                dlq_publisher=container.bus,
                idempotency=RedisIdempotencyStore(container.redis),
                policy=RetryPolicy(
                    max_retries=settings.kafka_max_retries,
                    base_delay_seconds=settings.kafka_retry_base_delay_seconds,
                    max_delay_seconds=settings.kafka_retry_max_delay_seconds,
                ),
            )
            if settings.kafka_enabled:
                worker = KafkaConsumerWorker(
                    bootstrap_servers=settings.kafka_bootstrap_servers,
                    topics=[DEMO_ORDERS],
                    group_id=settings.inventory_consumer_group,
                    processor=processor,
                    pause_when=lambda: container.faults.is_active(FaultType.KAFKA_CONSUMER_FAILURE),
                )
                await worker.start()
                stack.push("order-consumer", lambda: worker.stop(settings.shutdown_grace_seconds))
            elif isinstance(container.bus, InMemoryEventBus):
                container.bus.subscribe(DEMO_ORDERS, processor.process)
            stack.spawn(
                "restock",
                _periodic(
                    30,
                    lambda: restock(container.db, threshold=settings.restock_threshold, amount=settings.restock_amount),
                ),
            )

        stack.spawn("fault-reaper", _periodic(1, container.faults.active))
        logger.info("service_started", role=role)
        try:
            yield
        finally:
            app.state.shutting_down = True
            with contextlib.suppress(Exception):
                await stack.aclose()
            logger.info("service_stopped")

    app = create_app(
        settings,
        title=f"AgentOps Demo - {ROLE_DISPLAY_NAMES[role]}",
        description="Demo microservice used to exercise detection, investigation and remediation. "
        "Business API under /api, fault injection under /admin.",
        lifespan=lifespan,
        middleware=[
            (FaultMiddleware, {}),
            (TraceContextMiddleware, {}),
        ],
    )
    app.state.service_info = {
        "kind": "demo",
        "role": role,
        "display_name": ROLE_DISPLAY_NAMES[role],
        "dependencies": ROLE_DEPENDENCIES[role],
    }
    app.include_router(ROLE_ROUTERS[role])
    app.include_router(admin_router)
    return app

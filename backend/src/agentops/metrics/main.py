"""Metrics collection service composition root."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from fastapi import FastAPI
from redis.asyncio import Redis

from agentops.common.app import create_app
from agentops.common.db import Database
from agentops.common.events import EventBus, InMemoryEventBus, KafkaEventBus
from agentops.common.lifecycle import ResourceStack
from agentops.common.logging import get_logger
from agentops.common.redis import DistributedLock, create_redis
from agentops.metrics import models  # noqa: F401 - register ORM models
from agentops.metrics.api import metrics_router, services_router
from agentops.metrics.collector import MetricsCollector
from agentops.metrics.config import MetricsSettings, get_settings
from agentops.metrics.probes import HealthProber, KafkaLagProbe, LagProbe, NoLagProbe, PrometheusClient

logger = get_logger(__name__)


@dataclass
class MetricsContainer:
    settings: MetricsSettings
    db: Database
    redis: Redis
    bus: EventBus
    http: httpx.AsyncClient
    collector: MetricsCollector
    lag_probe: LagProbe


def build_container(
    settings: MetricsSettings,
    *,
    redis: Redis | None = None,
    bus: EventBus | None = None,
    db: Database | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    lag_probe: LagProbe | None = None,
) -> MetricsContainer:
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
    http = httpx.AsyncClient(timeout=settings.probe_timeout_seconds, transport=transport)
    lag_probe = lag_probe or (
        KafkaLagProbe(bootstrap_servers=settings.kafka_bootstrap_servers, targets=settings.lag_targets)
        if settings.kafka_enabled
        else NoLagProbe()
    )
    collector = MetricsCollector(
        settings=settings,
        db=db,
        bus=bus,
        prober=HealthProber(http),
        prometheus=PrometheusClient(http, settings.prometheus_url),
        lag_probe=lag_probe,
    )
    return MetricsContainer(
        settings=settings,
        db=db,
        redis=redis or create_redis(settings.redis_url),
        bus=bus,
        http=http,
        collector=collector,
        lag_probe=lag_probe,
    )


def create_metrics_app(
    settings: MetricsSettings | None = None,
    *,
    container_factory: Callable[[MetricsSettings], MetricsContainer] = build_container,
    run_collector: bool = True,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = container_factory(settings)
        app.state.container = container
        stack = ResourceStack(grace_seconds=settings.shutdown_grace_seconds)
        stack.push("database", container.db.dispose)
        stack.push("redis", container.redis.aclose)
        stack.push("http-client", container.http.aclose)
        stack.push("lag-probe", container.lag_probe.close)
        app.state.health_checks.update({"database": container.db.ping, "redis": container.redis.ping})

        await container.collector.ensure_registry()
        await container.bus.start()
        stack.push("event-bus", container.bus.stop)
        if settings.kafka_enabled:
            app.state.health_checks["kafka"] = container.bus.check_ready

        async def collect_loop() -> None:
            interval = settings.collect_interval_seconds
            cycles = 0
            while True:
                # Single active collector across replicas: the lock expires just before the next cycle.
                lock = DistributedLock(container.redis, "metrics-collector", ttl_ms=int(interval * 900))
                if await lock.acquire(timeout=0):
                    try:
                        await container.collector.collect_once()
                        cycles += 1
                        if cycles % 240 == 0:
                            await container.collector.purge_samples()
                    except Exception:
                        logger.exception("metrics_cycle_failed")
                await asyncio.sleep(interval)

        if run_collector:
            stack.spawn("collector", collect_loop())
        logger.info("service_started", monitored=[s.name for s in settings.services])
        try:
            yield
        finally:
            app.state.shutting_down = True
            await stack.aclose()
            logger.info("service_stopped")

    app = create_app(
        settings,
        title="AgentOps Metrics Collection Service",
        description="Service registry, health probing, Prometheus metrics, Kafka consumer lag and snapshots.",
        lifespan=lifespan,
    )
    app.state.service_info = {"dependencies": ["postgres", "redis", "kafka", "prometheus"]}
    app.include_router(services_router)
    app.include_router(metrics_router)
    return app

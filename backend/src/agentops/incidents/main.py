"""Incident management service composition root."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import FastAPI
from prometheus_client import Counter
from redis.asyncio import Redis

from agentops.common.app import create_app
from agentops.common.audit import AuditEmitter
from agentops.common.backoff import NonRetryableError
from agentops.common.db import Database, utcnow
from agentops.common.events import (
    EventBus,
    EventEnvelope,
    EventProcessor,
    InMemoryEventBus,
    KafkaConsumerWorker,
    KafkaEventBus,
    RetryPolicy,
)
from agentops.common.http import ServiceClient, ServiceTokenProvider
from agentops.common.lifecycle import ResourceStack
from agentops.common.logging import get_logger
from agentops.common.redis import DistributedLock, RedisIdempotencyStore, create_redis
from agentops.contracts.events import LogIngested, MetricsSnapshot
from agentops.contracts.topics import LOGS_INGESTED, METRICS_SNAPSHOTS
from agentops.incidents import models  # noqa: F401 - register ORM models
from agentops.incidents.api import approvals_router, incidents_router, reports_router, rules_router
from agentops.incidents.approvals import ApprovalService
from agentops.incidents.config import IncidentSettings, get_settings
from agentops.incidents.detection import DetectionEngine, DetectionState
from agentops.incidents.service import CachedRuleProvider, IncidentManager, RuleService, SignalAction
from agentops.incidents.topology import MetricsServiceTopology, StaticTopology, TopologyProvider

logger = get_logger(__name__)

STALE_EVENTS = Counter(
    "agentops_detector_stale_events_total", "Logs and metric snapshots skipped because they were too old", ["kind"]
)


@dataclass
class IncidentContainer:
    settings: IncidentSettings
    db: Database
    redis: Redis
    bus: EventBus
    audit: AuditEmitter
    rules: CachedRuleProvider
    engine: DetectionEngine
    manager: IncidentManager
    topology: TopologyProvider


def build_topology(settings: IncidentSettings) -> TopologyProvider:
    if not (settings.service_client_id and settings.service_client_secret):
        logger.warning("topology_disabled", reason="SERVICE_CLIENT_ID/SECRET not configured")
        return StaticTopology()
    tokens = ServiceTokenProvider(
        auth_url=settings.auth_service_url,
        client_id=settings.service_client_id,
        client_secret=settings.service_client_secret.get_secret_value(),
        scopes=["services:read"],
    )
    return MetricsServiceTopology(
        ServiceClient(settings.metrics_service_url, token_provider=tokens, timeout=5.0),
        cache_seconds=settings.topology_cache_seconds,
    )


def build_container(
    settings: IncidentSettings,
    *,
    redis: Redis | None = None,
    bus: EventBus | None = None,
    db: Database | None = None,
    topology: TopologyProvider | None = None,
) -> IncidentContainer:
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
    redis = redis or create_redis(settings.redis_url)
    topology = topology or build_topology(settings)
    rules = CachedRuleProvider(db, ttl_seconds=settings.rules_cache_seconds)
    return IncidentContainer(
        settings=settings,
        db=db,
        redis=redis,
        bus=bus,
        audit=AuditEmitter(bus, source_service=settings.service_name),
        rules=rules,
        engine=DetectionEngine(DetectionState(redis), rules),
        manager=IncidentManager(
            db=db,
            redis=redis,
            bus=bus,
            topology=topology,
            correlation_window_seconds=settings.correlation_window_seconds,
            settle_seconds=settings.settle_seconds,
            max_evidence_per_incident=settings.max_evidence_per_incident,
        ),
        topology=topology,
    )


def detection_handler(
    container: IncidentContainer, *, clock: Callable[[], datetime] = utcnow
) -> Callable[[EventEnvelope], Awaitable[None]]:
    max_age = timedelta(seconds=container.settings.max_event_age_seconds)

    def stale(observed_at: datetime, kind: str) -> bool:
        if not max_age or observed_at >= clock() - max_age:
            return False
        STALE_EVENTS.labels(kind).inc()
        return True

    async def handle(envelope: EventEnvelope) -> None:
        if envelope.event_type == MetricsSnapshot.EVENT_TYPE:
            snapshot = envelope.payload(MetricsSnapshot)
            if stale(snapshot.timestamp, "metrics"):
                return
            signals, recoveries = await container.engine.on_snapshot(snapshot)
            for recovery in recoveries:
                await container.manager.handle_recovery(recovery)
        elif envelope.event_type == LogIngested.EVENT_TYPE:
            log = envelope.payload(LogIngested)
            if stale(log.timestamp, "log"):
                return
            signals = await container.engine.on_log(log)
        else:
            raise NonRetryableError(f"Unexpected event type {envelope.event_type}")
        for signal in signals:
            outcome = await container.manager.handle_signal(signal)
            if outcome.action == SignalAction.SETTLING:
                # Re-arm the rule: if the breach outlasts the settling period, the next check opens an incident.
                await container.engine.rearm(signal.fingerprint)

    return handle


async def sweep_approvals(container: IncidentContainer) -> int:
    """Expire overdue approvals and announce them (``approval.decided`` with status ``expired``)."""
    async with container.db.session() as session:
        service = ApprovalService(
            session, bus=container.bus, audit=container.audit, ttl_seconds=container.settings.approval_ttl_seconds
        )
        expired = await service.expire_due()
    await service.flush_events()
    return expired


def create_incident_app(
    settings: IncidentSettings | None = None,
    *,
    container_factory: Callable[[IncidentSettings], IncidentContainer] = build_container,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = container_factory(settings)
        app.state.container = container
        stack = ResourceStack(grace_seconds=settings.shutdown_grace_seconds)
        stack.push("database", container.db.dispose)
        stack.push("redis", container.redis.aclose)
        if isinstance(container.topology, MetricsServiceTopology):
            stack.push("topology-client", container.topology.aclose)
        app.state.health_checks.update({"database": container.db.ping, "redis": container.redis.ping})

        lock = DistributedLock(container.redis, "incident-rules-seed", ttl_ms=30_000)
        async with lock.hold(timeout=30), container.db.session() as session:
            created = await RuleService(session).ensure_defaults()
        logger.info("detection_rules_ready", created=created)

        await container.bus.start()
        stack.push("event-bus", container.bus.stop)
        processor = EventProcessor(
            group_id=settings.detector_consumer_group,
            handler=detection_handler(container),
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
                topics=[METRICS_SNAPSHOTS, LOGS_INGESTED],
                group_id=settings.detector_consumer_group,
                processor=processor,
                auto_offset_reset="latest",
                max_records=500,
            )
            await worker.start()
            stack.push("detector-consumer", lambda: worker.stop(settings.shutdown_grace_seconds))
        elif isinstance(container.bus, InMemoryEventBus):
            container.bus.subscribe(METRICS_SNAPSHOTS, processor.process)
            container.bus.subscribe(LOGS_INGESTED, processor.process)

        async def approval_sweeper() -> None:
            interval = settings.approval_sweep_interval_seconds
            while True:
                await asyncio.sleep(interval)
                # One sweeper per cycle across replicas: the lock expires just before the next cycle.
                lock = DistributedLock(container.redis, "approval-sweeper", ttl_ms=int(interval * 900))
                if not await lock.acquire(timeout=0):
                    continue
                try:
                    expired = await sweep_approvals(container)
                    if expired:
                        logger.info("approvals_expired", count=expired)
                except Exception:
                    logger.exception("approval_sweep_failed")

        stack.spawn("approval-sweeper", approval_sweeper())

        logger.info("service_started")
        try:
            yield
        finally:
            app.state.shutting_down = True
            await stack.aclose()
            logger.info("service_stopped")

    app = create_app(
        settings,
        title="AgentOps Incident Management Service",
        description="Detection rules, incident correlation and deduplication, lifecycle, timeline, evidence.",
        lifespan=lifespan,
    )
    app.state.service_info = {"dependencies": ["postgres", "redis", "kafka", "metrics-service"]}
    app.include_router(incidents_router)
    app.include_router(rules_router)
    app.include_router(approvals_router)
    app.include_router(reports_router)
    return app

"""Periodic collection: probe health, query Prometheus and Kafka, persist and publish snapshots."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete

from agentops.common.db import Database, utcnow
from agentops.common.events import EventBus
from agentops.common.logging import get_logger
from agentops.contracts.events import MetricsSnapshot, ServiceHealthChanged, ServiceStatus
from agentops.contracts.topics import METRICS_SNAPSHOTS, SERVICES_HEALTH
from agentops.metrics.config import MetricsSettings, MonitoredService
from agentops.metrics.models import MetricSample, ServiceRecord
from agentops.metrics.probes import HealthProber, LagProbe, ProbeResult, PrometheusClient, metric_queries

logger = get_logger(__name__)

SNAPSHOT_METRICS = (
    "cpu_percent",
    "memory_mb",
    "latency_p95_ms",
    "request_rate",
    "error_rate",
    "consumer_lag",
)

#: With at least this many services, a round in which every probe timed out is not believed: services fail on
#: their own, while all of them going silent in the same second means the collector or its host was stalled.
STALL_MIN_TARGETS = 3


class MetricsCollector:
    def __init__(
        self,
        *,
        settings: MetricsSettings,
        db: Database,
        bus: EventBus,
        prober: HealthProber,
        prometheus: PrometheusClient,
        lag_probe: LagProbe,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._settings = settings
        self._db = db
        self._bus = bus
        self._prober = prober
        self._prometheus = prometheus
        self._lag = lag_probe
        self._clock = clock
        self.prometheus_available = False
        self.last_cycle_at: datetime | None = None

    async def ensure_registry(self) -> None:
        async with self._db.session() as session:
            for target in self._settings.services:
                record = await session.get(ServiceRecord, target.name)
                if record is None:
                    session.add(ServiceRecord(name=target.name, display_name=target.name, base_url=target.base_url))
                elif record.base_url != target.base_url:
                    record.base_url = target.base_url

    async def _prometheus_values(self) -> dict[str, dict[str, float]]:
        queries = metric_queries(self._settings.rate_window)
        try:
            results = await asyncio.gather(*(self._prometheus.vector(q) for q in queries.values()))
        except Exception as exc:
            if self.prometheus_available:
                logger.warning("prometheus_unavailable", error=str(exc))
            self.prometheus_available = False
            return {}
        self.prometheus_available = True
        return dict(zip(queries.keys(), results, strict=True))

    async def _lags(self) -> dict[str, int]:
        try:
            return await self._lag.measure()
        except Exception as exc:
            logger.warning("consumer_lag_unavailable", error=str(exc))
            return {}

    async def collect_once(self) -> list[MetricsSnapshot]:
        targets: list[MonitoredService] = self._settings.services
        probes, prom, lags = await asyncio.gather(
            asyncio.gather(*(self._prober.probe(t) for t in targets)),
            self._prometheus_values(),
            self._lags(),
        )
        now = self._clock()
        if len(probes) >= STALL_MIN_TARGETS and all(p.timed_out for p in probes):
            # Recording this round would mark every service down and open an incident for each of them.
            logger.warning("probe_round_inconclusive", services=len(probes), reason="every readiness probe timed out")
            return []
        snapshots: list[MetricsSnapshot] = []
        changes: list[ServiceHealthChanged] = []
        async with self._db.session() as session:
            for target, probe in zip(targets, probes, strict=True):
                snapshot = MetricsSnapshot(
                    service=target.name,
                    timestamp=now,
                    up=probe.status != ServiceStatus.DOWN,
                    cpu_percent=prom.get("cpu_percent", {}).get(target.name),
                    memory_mb=prom.get("memory_mb", {}).get(target.name),
                    latency_p95_ms=prom.get("latency_p95_ms", {}).get(target.name),
                    request_rate=prom.get("request_rate", {}).get(target.name),
                    error_rate=prom.get("error_rate", {}).get(target.name),
                    consumer_lag=lags.get(target.name),
                )
                snapshots.append(snapshot)
                record = await session.get(ServiceRecord, target.name)
                if record is None:
                    record = ServiceRecord(name=target.name, display_name=target.name, base_url=target.base_url)
                    session.add(record)
                change = self._apply(record, probe, snapshot, now)
                if change is not None:
                    changes.append(change)
                for metric in SNAPSHOT_METRICS:
                    value = getattr(snapshot, metric)
                    if value is not None:
                        session.add(MetricSample(service=target.name, metric=metric, value=float(value), timestamp=now))
                session.add(
                    MetricSample(service=target.name, metric="up", value=1.0 if snapshot.up else 0.0, timestamp=now)
                )
        for snapshot in snapshots:
            await self._bus.publish(METRICS_SNAPSHOTS, snapshot, key=snapshot.service)
        for change in changes:
            await self._bus.publish(SERVICES_HEALTH, change, key=change.service)
            log = logger.warning if change.status != ServiceStatus.HEALTHY else logger.info
            log(
                "service_health_changed",
                service=change.service,
                previous=change.previous_status.value,
                status=change.status.value,
                reason=change.reason,
            )
        self.last_cycle_at = now
        return snapshots

    @staticmethod
    def _apply(
        record: ServiceRecord, probe: ProbeResult, snapshot: MetricsSnapshot, now: datetime
    ) -> ServiceHealthChanged | None:
        info: dict[str, Any] = probe.info
        if info:
            record.display_name = str(info.get("display_name") or record.display_name)
            record.kind = str(info.get("kind") or record.kind)
            record.version = str(info.get("version")) if info.get("version") else record.version
            deps = info.get("dependencies")
            if isinstance(deps, list):
                record.dependencies = [str(d) for d in deps]
        if snapshot.up:
            record.last_seen_at = now
        record.latest_metrics = snapshot.model_dump(mode="json", exclude={"service", "timestamp"})
        record.latest_metrics_at = now
        previous = ServiceStatus(record.status)
        record.status_reason = probe.reason
        if probe.status == previous:
            return None
        record.status = probe.status.value
        record.last_status_change_at = now
        return ServiceHealthChanged(
            service=record.name,
            previous_status=previous,
            status=probe.status,
            reason=probe.reason,
            changed_at=now,
        )

    async def purge_samples(self) -> int:
        cutoff = self._clock() - timedelta(hours=self._settings.sample_retention_hours)
        async with self._db.session() as session:
            result = await session.execute(delete(MetricSample).where(MetricSample.timestamp < cutoff))
            return int(getattr(result, "rowcount", 0) or 0)

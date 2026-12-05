"""Data sources for the metrics collector: health probes, Prometheus, Kafka consumer lag."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from aiokafka import AIOKafkaConsumer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient

from agentops.common.errors import DependencyUnavailableError
from agentops.common.logging import get_logger
from agentops.contracts.events import ServiceStatus
from agentops.metrics.config import LagTarget, MonitoredService

logger = get_logger(__name__)

#: Endpoints excluded from traffic metrics (probes and scrapes are not user traffic).
_NON_TRAFFIC = 'route!~"/health.*|/metrics|/service-info"'


@dataclass(frozen=True, slots=True)
class ProbeResult:
    service: str
    status: ServiceStatus
    reason: str | None
    info: dict[str, Any] = field(default_factory=dict)
    #: The probe got no answer in time (as opposed to a refused connection or an error status).
    timed_out: bool = False


class HealthProber:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def probe(self, target: MonitoredService) -> ProbeResult:
        try:
            response = await self._http.get(f"{target.base_url}/health/ready")
        except httpx.TimeoutException:
            return ProbeResult(target.name, ServiceStatus.DOWN, "readiness probe timed out", timed_out=True)
        except httpx.HTTPError as exc:
            return ProbeResult(target.name, ServiceStatus.DOWN, f"readiness probe failed: {type(exc).__name__}")
        if response.status_code == 200:
            status, reason = ServiceStatus.HEALTHY, None
        else:
            failing = ""
            try:
                checks = response.json().get("checks", {})
                failing = ", ".join(f"{name}={value}" for name, value in checks.items() if value != "ok")
            except ValueError:
                pass
            status = ServiceStatus.DEGRADED
            reason = f"readiness HTTP {response.status_code}" + (f" ({failing})" if failing else "")
        info: dict[str, Any] = {}
        try:
            info_response = await self._http.get(f"{target.base_url}/service-info")
            if info_response.status_code == 200:
                info = info_response.json()
        except (httpx.HTTPError, ValueError):
            pass
        return ProbeResult(target.name, status, reason[:500] if reason else None, info)


class PrometheusClient:
    def __init__(self, http: httpx.AsyncClient, base_url: str) -> None:
        self._http = http
        self._base_url = base_url.rstrip("/")

    async def vector(self, query: str) -> dict[str, float]:
        """Instant query returning ``{service_label: value}``; NaN/Inf values are dropped."""
        try:
            response = await self._http.get(f"{self._base_url}/api/v1/query", params={"query": query})
        except httpx.HTTPError as exc:
            raise DependencyUnavailableError(f"Prometheus unreachable: {exc}") from exc
        if response.status_code != 200:
            raise DependencyUnavailableError(f"Prometheus query failed with HTTP {response.status_code}")
        body = response.json()
        if body.get("status") != "success":
            raise DependencyUnavailableError(f"Prometheus error: {body.get('error')}")
        values: dict[str, float] = {}
        for sample in body["data"]["result"]:
            service = sample.get("metric", {}).get("service")
            if not service:
                continue
            value = float(sample["value"][1])
            if math.isfinite(value):
                values[service] = value
        return values

    async def ready(self) -> None:
        response = await self._http.get(f"{self._base_url}/-/ready")
        if response.status_code != 200:
            raise DependencyUnavailableError("Prometheus not ready")


def metric_queries(window: str) -> dict[str, str]:
    requests = f"agentops_http_requests_total{{{_NON_TRAFFIC}}}"
    errors = f'agentops_http_requests_total{{{_NON_TRAFFIC},status=~"5.."}}'
    buckets = f"agentops_http_request_duration_seconds_bucket{{{_NON_TRAFFIC}}}"
    return {
        "request_rate": f"sum by (service) (rate({requests}[{window}]))",
        "error_rate": (f"sum by (service) (rate({errors}[{window}])) / sum by (service) (rate({requests}[{window}]))"),
        "latency_p95_ms": (f"histogram_quantile(0.95, sum by (le, service) (rate({buckets}[{window}]))) * 1000"),
        "cpu_percent": f"sum by (service) (rate(process_cpu_seconds_total[{window}])) * 100",
        "memory_mb": "sum by (service) (process_resident_memory_bytes) / 1048576",
    }


class LagProbe(Protocol):
    async def measure(self) -> dict[str, int]: ...

    async def close(self) -> None: ...


class KafkaLagProbe:
    """Measures ``sum(end_offset - committed_offset)`` per consumer group and topic."""

    def __init__(self, *, bootstrap_servers: str, targets: list[LagTarget]) -> None:
        self._bootstrap_servers = bootstrap_servers
        self._targets = targets
        self._admin: AIOKafkaAdminClient | None = None
        self._consumer: AIOKafkaConsumer | None = None

    async def _connect(self) -> tuple[AIOKafkaAdminClient, AIOKafkaConsumer]:
        if self._admin is None or self._consumer is None:
            admin = AIOKafkaAdminClient(bootstrap_servers=self._bootstrap_servers, client_id="metrics-lag-admin")
            consumer = AIOKafkaConsumer(
                bootstrap_servers=self._bootstrap_servers,
                group_id=None,
                client_id="metrics-lag-probe",
                enable_auto_commit=False,
            )
            await admin.start()
            try:
                await consumer.start()
            except Exception:
                await admin.close()
                raise
            self._admin, self._consumer = admin, consumer
        return self._admin, self._consumer

    async def measure(self) -> dict[str, int]:
        if not self._targets:
            return {}
        try:
            admin, consumer = await self._connect()
            lags: dict[str, int] = {}
            await consumer.topics()  # refresh metadata
            for target in self._targets:
                partitions = consumer.partitions_for_topic(target.topic) or set()
                tps = [TopicPartition(target.topic, p) for p in sorted(partitions)]
                if not tps:
                    continue
                committed = await admin.list_consumer_group_offsets(target.group, partitions=tps)
                ends = await consumer.end_offsets(tps)
                lag = 0
                for tp in tps:
                    meta = committed.get(tp)
                    offset = meta.offset if meta is not None and meta.offset >= 0 else 0
                    lag += max(0, ends[tp] - offset)
                lags[target.service] = lag
            return lags
        except Exception:
            await self.close()
            raise

    async def close(self) -> None:
        if self._consumer is not None:
            await self._consumer.stop()
        if self._admin is not None:
            await self._admin.close()
        self._admin, self._consumer = None, None


class NoLagProbe:
    async def measure(self) -> dict[str, int]:
        return {}

    async def close(self) -> None:
        return None

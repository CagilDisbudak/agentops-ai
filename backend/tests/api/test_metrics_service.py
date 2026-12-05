"""Metrics collection service tests (FR-OBS-6, FR-OBS-7)."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from redis.asyncio import Redis

from agentops.common.config import Environment
from agentops.common.db import Database
from agentops.common.events import InMemoryEventBus
from agentops.contracts.topics import METRICS_SNAPSHOTS, SERVICES_HEALTH
from agentops.metrics.collector import MetricsCollector
from agentops.metrics.config import MetricsSettings
from agentops.metrics.main import MetricsContainer, build_container, create_metrics_app
from tests.conftest import DATABASE_URL, TEST_JWT_SECRET, bearer

SERVICES = ("user-service", "order-service", "payment-service", "inventory-service")
DEPENDENCIES = {
    "user-service": ["postgres"],
    "order-service": ["user-service", "inventory-service", "payment-service", "postgres", "kafka"],
    "payment-service": ["postgres"],
    "inventory-service": ["postgres", "kafka"],
}


@dataclass
class FakeCluster:
    """Answers health probes, /service-info and the Prometheus query API."""

    health: dict[str, int | str] = field(
        default_factory=lambda: {
            "user-service": 200,
            "order-service": 200,
            "payment-service": 503,
            "inventory-service": "down",
        }
    )
    prometheus_up: bool = True
    values: dict[str, dict[str, float]] = field(
        default_factory=lambda: {
            "request_rate": {"user-service": 2.0, "order-service": 4.0, "payment-service": 0.0},
            "error_rate": {"order-service": 0.25, "user-service": 0.0},
            "latency_p95_ms": {"user-service": 40.0, "order-service": 820.0},
            "cpu_percent": {"user-service": 3.5, "order-service": 97.0},
            "memory_mb": {"user-service": 80.0, "order-service": 95.5},
        }
    )
    queries: list[str] = field(default_factory=list)

    def metric_for(self, query: str) -> str:
        if "histogram_quantile" in query:
            return "latency_p95_ms"
        if "process_cpu" in query:
            return "cpu_percent"
        if "resident_memory" in query:
            return "memory_mb"
        if 'status=~"5.."' in query:
            return "error_rate"
        return "request_rate"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "prometheus":
            if not self.prometheus_up:
                raise httpx.ConnectError("refused", request=request)
            query = request.url.params["query"]
            self.queries.append(query)
            result = [
                {"metric": {"service": s}, "value": [time.time(), str(v)]}
                for s, v in self.values[self.metric_for(query)].items()
            ]
            result.append({"metric": {"service": "order-service-nan"}, "value": [time.time(), "NaN"]})
            return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": result}})
        state = self.health[host]
        if state == "timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        if state == "down":
            raise httpx.ConnectError("[Errno 111] Connection refused", request=request)
        if request.url.path == "/service-info":
            return httpx.Response(
                200,
                json={
                    "name": host,
                    "kind": "demo",
                    "version": "0.1.0",
                    "display_name": host.replace("-", " ").title(),
                    "dependencies": DEPENDENCIES[host],
                },
            )
        checks = {"database": "ok" if state == 200 else "error: ConnectionRefusedError", "redis": "ok"}
        return httpx.Response(int(state), json={"status": "ok" if state == 200 else "degraded", "checks": checks})


class FakeLag:
    def __init__(self) -> None:
        self.lag: dict[str, int] = {"inventory-service": 42}

    async def measure(self) -> dict[str, int]:
        return dict(self.lag)

    async def close(self) -> None:
        return None


@dataclass
class MetricsEnv:
    app: FastAPI
    client: httpx.AsyncClient
    bus: InMemoryEventBus
    cluster: FakeCluster
    lag: FakeLag

    @property
    def collector(self) -> MetricsCollector:
        container: MetricsContainer = self.app.state.container
        return container.collector


@pytest.fixture
async def metrics_env(database: Database, redis: Redis) -> AsyncIterator[MetricsEnv]:
    cluster, lag, bus = FakeCluster(), FakeLag(), InMemoryEventBus("metrics-service")
    settings = MetricsSettings(
        environment=Environment.TEST,
        database_url=DATABASE_URL,
        kafka_enabled=False,
        jwt_secret=SecretStr(TEST_JWT_SECRET),
        log_json=False,
        log_level="WARNING",
        monitored_services=",".join(f"{s}=http://{s}" for s in SERVICES),
        prometheus_url="http://prometheus",
    )

    def factory(s: MetricsSettings) -> MetricsContainer:
        return build_container(
            s, redis=redis, bus=bus, db=database, transport=httpx.MockTransport(cluster), lag_probe=lag
        )

    app = create_metrics_app(settings, container_factory=factory, run_collector=False)
    async with (
        LifespanManager(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://metrics") as client,
    ):
        yield MetricsEnv(app, client, bus, cluster, lag)


async def test_collect_builds_snapshots_from_probes_prometheus_and_kafka(metrics_env: MetricsEnv) -> None:
    snapshots = {s.service: s for s in await metrics_env.collector.collect_once()}
    order, inventory = snapshots["order-service"], snapshots["inventory-service"]
    assert order.up and order.error_rate == 0.25 and order.cpu_percent == 97.0 and order.latency_p95_ms == 820.0
    assert not inventory.up
    assert inventory.consumer_lag == 42
    assert snapshots["payment-service"].up  # degraded is still reachable
    assert metrics_env.collector.prometheus_available
    assert len(metrics_env.bus.envelopes(METRICS_SNAPSHOTS)) == 4
    # Non-traffic endpoints (health probes, scrapes) are excluded from every traffic query.
    assert all("/health" in q for q in metrics_env.cluster.queries if "agentops_http" in q)

    changes = {e.data["service"]: e.data for e in metrics_env.bus.envelopes(SERVICES_HEALTH)}
    assert changes["user-service"]["status"] == "healthy"
    assert changes["payment-service"]["status"] == "degraded"
    assert "database=error" in changes["payment-service"]["reason"]
    assert changes["inventory-service"]["status"] == "down"


async def test_health_events_only_on_status_change(metrics_env: MetricsEnv) -> None:
    await metrics_env.collector.collect_once()
    await metrics_env.collector.collect_once()
    assert len(metrics_env.bus.envelopes(SERVICES_HEALTH)) == 4
    metrics_env.cluster.health["payment-service"] = 200
    await metrics_env.collector.collect_once()
    [*_, change] = metrics_env.bus.envelopes(SERVICES_HEALTH)
    assert (change.data["service"], change.data["previous_status"], change.data["status"]) == (
        "payment-service",
        "degraded",
        "healthy",
    )


async def test_a_round_where_every_probe_times_out_is_not_recorded(metrics_env: MetricsEnv) -> None:
    await metrics_env.collector.collect_once()
    published = len(metrics_env.bus.envelopes(METRICS_SNAPSHOTS)), len(metrics_env.bus.envelopes(SERVICES_HEALTH))
    # The host stalls: every probe times out in the same round. Nothing is marked down.
    metrics_env.cluster.health = dict.fromkeys(metrics_env.cluster.health, "timeout")
    assert await metrics_env.collector.collect_once() == []
    assert (
        len(metrics_env.bus.envelopes(METRICS_SNAPSHOTS)),
        len(metrics_env.bus.envelopes(SERVICES_HEALTH)),
    ) == published

    # One service timing out on its own is a real failure.
    metrics_env.cluster.health = {**dict.fromkeys(metrics_env.cluster.health, 200), "user-service": "timeout"}
    snapshots = {s.service: s for s in await metrics_env.collector.collect_once()}
    assert not snapshots["user-service"].up
    assert snapshots["order-service"].up


async def test_prometheus_outage_keeps_health_monitoring(metrics_env: MetricsEnv) -> None:
    metrics_env.cluster.prometheus_up = False
    snapshots = {s.service: s for s in await metrics_env.collector.collect_once()}
    assert not metrics_env.collector.prometheus_available
    assert snapshots["user-service"].up
    assert snapshots["user-service"].cpu_percent is None
    assert snapshots["inventory-service"].consumer_lag == 42


async def test_service_registry_and_topology_api(metrics_env: MetricsEnv, make_token: Callable[..., str]) -> None:
    await metrics_env.collector.collect_once()
    headers = bearer(make_token(role="viewer"))
    services = {s["name"]: s for s in (await metrics_env.client.get("/api/v1/services", headers=headers)).json()}
    assert services["order-service"]["kind"] == "demo"
    assert services["order-service"]["display_name"] == "Order Service"
    assert services["order-service"]["latest_metrics"]["error_rate"] == 0.25
    assert services["inventory-service"]["status"] == "down"
    assert services["inventory-service"]["dependencies"] == []  # unreachable: nothing declared yet

    one = (await metrics_env.client.get("/api/v1/services/payment-service", headers=headers)).json()
    assert one["status"] == "degraded"
    assert (await metrics_env.client.get("/api/v1/services/nope", headers=headers)).status_code == 404

    topology = (await metrics_env.client.get("/api/v1/services/topology", headers=headers)).json()
    kinds = {n["id"]: n["kind"] for n in topology["nodes"]}
    assert kinds["postgres"] == "infrastructure" and kinds["kafka"] == "infrastructure"
    assert {"source": "order-service", "target": "payment-service"} in topology["edges"]


async def test_summary_and_series(metrics_env: MetricsEnv, make_token: Callable[..., str]) -> None:
    for _ in range(3):
        await metrics_env.collector.collect_once()
    headers = bearer(make_token(role="viewer"))
    summary = (await metrics_env.client.get("/api/v1/metrics/summary", headers=headers)).json()
    assert (summary["healthy"], summary["degraded"], summary["down"]) == (2, 1, 1)
    assert summary["request_rate"] == 6.0
    assert summary["error_rate"] == pytest.approx(1 / 6, rel=1e-3)  # request-weighted
    assert summary["avg_latency_p95_ms"] == pytest.approx((40 * 2 + 820 * 4) / 6, rel=1e-3)

    series = (
        await metrics_env.client.get(
            "/api/v1/metrics/order-service",
            headers=headers,
            params={"metric": "cpu_percent", "minutes": 5, "step_seconds": 60},
        )
    ).json()
    assert series["points"] and all(p["value"] == 97.0 for p in series["points"])
    bad = await metrics_env.client.get("/api/v1/metrics/order-service", headers=headers, params={"metric": "nope"})
    assert bad.status_code == 422
    assert (await metrics_env.client.get("/api/v1/metrics/summary")).status_code == 401


async def test_sample_retention(metrics_env: MetricsEnv) -> None:
    await metrics_env.collector.collect_once()
    assert await metrics_env.collector.purge_samples() == 0


def test_lag_target_and_service_parsing() -> None:
    settings = MetricsSettings(
        monitored_services="a=http://a:1/, b=http://b:2",
        consumer_lag_targets="inventory-service=demo-inventory:demo.orders,broken",
    )
    assert [(s.name, s.base_url) for s in settings.services] == [("a", "http://a:1"), ("b", "http://b:2")]
    [target] = settings.lag_targets
    assert (target.service, target.group, target.topic) == (
        "inventory-service",
        "demo-inventory",
        "demo.orders",
    )


async def test_prometheus_client_reports_query_errors() -> None:
    from agentops.common.errors import DependencyUnavailableError
    from agentops.metrics.probes import PrometheusClient

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "error", "error": "parse error"})

    client = PrometheusClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), "http://prometheus")
    with pytest.raises(DependencyUnavailableError, match="parse error"):
        await client.vector("up")

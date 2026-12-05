"""Vertical slice: fault -> real logs and probes -> log service -> metrics -> incident (FR-DEMO-3 steps 1-3).

Everything runs in-process; an in-memory bus stands in for Kafka with the same envelopes and consumer
policy. The only fake is Prometheus (traffic metrics), because there is no scraper in the test.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from redis.asyncio import Redis

from agentops.common.config import Environment
from agentops.common.db import Database
from agentops.common.events import InMemoryEventBus
from agentops.contracts.topics import INCIDENTS_EVENTS, LOGS_INGESTED, LOGS_RAW, METRICS_SNAPSHOTS
from agentops.demo.config import DemoSettings
from agentops.demo.main import build_container as build_demo
from agentops.demo.main import create_demo_app
from agentops.incidents.config import IncidentSettings
from agentops.incidents.main import build_container as build_incidents
from agentops.incidents.main import create_incident_app
from agentops.incidents.topology import StaticTopology
from agentops.logs.config import LogSettings
from agentops.logs.main import build_container as build_logs
from agentops.logs.main import create_log_app
from agentops.metrics.collector import MetricsCollector
from agentops.metrics.config import MetricsSettings
from agentops.metrics.probes import HealthProber, NoLagProbe, PrometheusClient
from tests.conftest import DATABASE_URL, TEST_JWT_SECRET, SharedDatabase, bearer


def common(**extra: object) -> dict[str, object]:
    return {
        "environment": Environment.TEST,
        "database_url": DATABASE_URL,
        "kafka_enabled": False,
        "jwt_secret": SecretStr(TEST_JWT_SECRET),
        "log_json": True,
        "log_level": "INFO",
        **extra,
    }


@dataclass
class Slice:
    bus: InMemoryEventBus
    payment: httpx.AsyncClient
    incidents: httpx.AsyncClient
    payment_app: FastAPI
    redis: Redis
    database: Database


@pytest.fixture
async def platform(database: Database, redis: Redis) -> AsyncIterator[Slice]:
    bus = InMemoryEventBus("platform")  # shared "Kafka"
    db = SharedDatabase(database)
    payment_settings = DemoSettings(
        **common(
            service_name="payment-service",
            demo_role="payment",
            log_shipping_enabled=True,
            seed_users=1,
            seed_products=1,
        )
    )
    # Consumers start first and stop last; the log-producing payment service stops first.
    incident_app = create_incident_app(
        IncidentSettings(**common(rules_cache_seconds=0)),
        container_factory=lambda s: build_incidents(s, redis=redis, bus=bus, db=db, topology=StaticTopology()),
    )
    log_app = create_log_app(
        LogSettings(**common()), container_factory=lambda s: build_logs(s, redis=redis, bus=bus, db=db)
    )
    payment_app = create_demo_app(
        payment_settings, container_factory=lambda s: build_demo(s, redis=redis, bus=bus, database=db)
    )
    async with AsyncExitStack() as stack:
        for app in (incident_app, log_app, payment_app):
            await stack.enter_async_context(LifespanManager(app))

        async def client(app: FastAPI, url: str) -> httpx.AsyncClient:
            return await stack.enter_async_context(
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=url)
            )

        yield Slice(
            bus,
            await client(payment_app, "http://payment-service"),
            await client(incident_app, "http://incidents"),
            payment_app,
            redis,
            database,
        )


async def wait_for(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.05)


async def test_db_failure_is_detected_from_real_logs_and_correlated_with_probes(
    platform: Slice, make_token: Callable[..., str]
) -> None:
    engineer = bearer(make_token(role="engineer"))

    # 1. A user triggers a database failure in the payment service.
    injected = await platform.payment.post("/admin/faults", headers=engineer, json={"type": "db_failure"})
    assert injected.status_code == 201

    # The service now fails for real; its own error logs are shipped to logs.raw.
    for _ in range(3):
        response = await platform.payment.get("/api/payments/00000000-0000-0000-0000-000000000001")
        assert response.status_code == 503

    # 2-3. Log service stores them, announces log.ingested, the detector opens an incident.
    await wait_for(lambda: bool(platform.bus.envelopes(INCIDENTS_EVENTS, "incident.created")))
    [created] = platform.bus.envelopes(INCIDENTS_EVENTS, "incident.created")
    assert created.data["rule_id"] == "db_connection_failure"
    assert created.data["affected_services"] == ["payment-service"]
    shipped = [
        e for e in platform.bus.envelopes(LOGS_RAW) if e.data["message"].startswith("Database connection failed")
    ]
    assert len(shipped) >= 3 and all(e.data["trace_id"] for e in shipped)
    ingested_ids = {str(e.data["id"]) for e in platform.bus.envelopes(LOGS_INGESTED)}

    incident_id = created.data["incident_id"]
    evidence = (await platform.incidents.get(f"/api/v1/incidents/{incident_id}/evidence", headers=engineer)).json()
    assert len(evidence) >= 3
    assert {e["ref_id"] for e in evidence} <= ingested_ids  # evidence points at stored log rows
    assert all("Database connection failed" in e["summary"] for e in evidence)

    # Monitoring: the collector probes the *real* payment service (readiness fails because the DB is
    # unreachable) and Prometheus reports a 5xx spike; the signal joins the same incident.
    def fake_prometheus(request: httpx.Request) -> httpx.Response:
        query = request.url.params["query"]
        value = "0.6" if 'status=~"5.."' in query else "2.0"
        result = [{"metric": {"service": "payment-service"}, "value": [time.time(), value]}]
        if "histogram_quantile" in query or "process_" in query:
            result = []
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": result}})

    async def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "prometheus":
            return fake_prometheus(request)
        return await httpx.ASGITransport(app=platform.payment_app).handle_async_request(request)

    class Router(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return await route(request)

    http = httpx.AsyncClient(transport=Router())
    collector = MetricsCollector(
        settings=MetricsSettings(
            **common(
                monitored_services="payment-service=http://payment-service",
                prometheus_url="http://prometheus",
            )
        ),
        db=platform.database,
        bus=platform.bus,
        prober=HealthProber(http),
        prometheus=PrometheusClient(http, "http://prometheus"),
        lag_probe=NoLagProbe(),
    )
    await collector.ensure_registry()
    for _ in range(2):
        [snapshot] = await collector.collect_once()
    await http.aclose()
    assert snapshot.error_rate == 0.6 and snapshot.up
    assert len(platform.bus.envelopes(METRICS_SNAPSHOTS)) == 2

    incident = (await platform.incidents.get(f"/api/v1/incidents/{incident_id}", headers=engineer)).json()
    assert incident["related_fingerprints"] == ["http_5xx_rate:payment-service"]
    assert incident["occurrence_count"] >= 2
    assert len(platform.bus.envelopes(INCIDENTS_EVENTS, "incident.created")) == 1  # one incident, not two

    services = (await platform.incidents.get("/api/v1/incidents", headers=engineer, params={"active": "true"})).json()
    assert services["total"] == 1

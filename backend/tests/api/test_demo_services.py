"""Demo environment tests: the four services run together in-process (FR-DEMO-1, FR-DEMO-2)."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import select

from agentops.common.config import Environment
from agentops.common.db import Database
from agentops.common.events import InMemoryEventBus
from agentops.contracts.topics import AUDIT_EVENTS, DEMO_ORDERS
from agentops.demo.config import DemoSettings
from agentops.demo.faults import FaultInjector
from agentops.demo.main import DemoContainer, build_container, create_demo_app
from agentops.demo.models import Order, Product, Reservation
from tests.conftest import DATABASE_URL, TEST_JWT_SECRET, bearer

ROLES = ("user", "order", "payment", "inventory")


class RoutingASGITransport(httpx.AsyncBaseTransport):
    """Routes requests by host name to in-process ASGI apps; unknown hosts behave like a dead peer."""

    def __init__(self, apps: dict[str, FastAPI]) -> None:
        self.apps = apps
        self.offline: set[str] = set()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host in self.offline or host not in self.apps:
            raise httpx.ConnectError(f"[Errno 111] Connection refused: {host}", request=request)
        return await httpx.ASGITransport(app=self.apps[host]).handle_async_request(request)


@dataclass
class DemoEnv:
    apps: dict[str, FastAPI]
    clients: dict[str, httpx.AsyncClient]
    buses: dict[str, InMemoryEventBus]
    transport: RoutingASGITransport
    exits: list[int]
    logs: list[dict[str, Any]] = field(default_factory=list)

    def container(self, service: str) -> DemoContainer:
        container: DemoContainer = self.apps[service].state.container
        return container

    async def deliver_orders(self) -> None:
        """Forward order events like Kafka would (asynchronously, after the order transaction)."""
        order_bus, inventory_bus = self.buses["order-service"], self.buses["inventory-service"]
        for message in list(order_bus.messages):
            if message.topic == DEMO_ORDERS:
                await inventory_bus.publish_raw(DEMO_ORDERS, message.value, key=message.key)
        order_bus.messages.clear()

    def log_messages(self, service: str | None = None) -> list[str]:
        return [str(e.get("event")) for e in self.logs if service is None or e.get("service") == service]


class Capture(logging.Handler):
    def __init__(self, sink: list[dict[str, Any]]) -> None:
        super().__init__()
        self.sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        if isinstance(record.msg, dict):
            self.sink.append({**record.msg, "logger": record.name})


@pytest.fixture
async def demo(database: Database, redis: Redis) -> AsyncIterator[DemoEnv]:
    apps: dict[str, FastAPI] = {}
    transport = RoutingASGITransport(apps)
    buses = {f"{role}-service": InMemoryEventBus(f"{role}-service") for role in ROLES}
    exits: list[int] = []

    for role in ROLES:
        name = f"{role}-service"
        settings = DemoSettings(
            environment=Environment.TEST,
            service_name=name,
            demo_role=role,
            database_url=DATABASE_URL,
            kafka_enabled=False,
            log_shipping_enabled=False,
            jwt_secret=SecretStr(TEST_JWT_SECRET),
            log_json=False,
            log_level="INFO",
            user_service_url="http://user-service",
            inventory_service_url="http://inventory-service",
            payment_service_url="http://payment-service",
            payment_decline_above_cents=60_000,
            payment_random_decline_rate=0.0,
            seed_users=5,
            seed_products=6,
        )

        def factory(s: DemoSettings, name: str = name, role: str = role) -> DemoContainer:
            return build_container(
                s,
                redis=redis,
                bus=buses[name],
                database=database,
                peer_transport=transport if role == "order" else None,
                faults=FaultInjector(service=name, role=role, exit_fn=exits.append),
            )

        apps[name] = create_demo_app(settings, container_factory=factory)

    env = DemoEnv(apps=apps, clients={}, buses=buses, transport=transport, exits=exits)
    async with AsyncExitStack() as stack:
        for name, app in apps.items():
            await stack.enter_async_context(LifespanManager(app))
            client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"http://{name}")
            env.clients[name] = await stack.enter_async_context(client)
        handler = Capture(env.logs)
        logging.getLogger().addHandler(handler)
        stack.callback(logging.getLogger().removeHandler, handler)
        yield env


async def catalog(demo: DemoEnv) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    users = (await demo.clients["user-service"].get("/api/users")).json()
    products = (await demo.clients["inventory-service"].get("/api/products")).json()
    return users, products


async def place_order(demo: DemoEnv, user_id: str, items: list[tuple[str, int]]) -> httpx.Response:
    return await demo.clients["order-service"].post(
        "/api/orders",
        json={"user_id": user_id, "items": [{"product_id": p, "quantity": q} for p, q in items]},
    )


class TestBusinessFlows:
    async def test_order_flow_captures_payment_and_reserves_stock(self, demo: DemoEnv) -> None:
        users, products = await catalog(demo)
        assert len(users) == 5 and len(products) == 6
        product = min(products, key=lambda p: p["price_cents"])
        response = await place_order(demo, users[0]["id"], [(product["id"], 2)])
        assert response.status_code == 201, response.text
        order = response.json()
        assert order["status"] == "confirmed"
        assert order["total_cents"] == product["price_cents"] * 2
        payment = (await demo.clients["payment-service"].get(f"/api/payments/{order['payment_id']}")).json()
        assert payment["status"] == "captured"

        await demo.deliver_orders()
        refreshed = (await demo.clients["inventory-service"].get(f"/api/products/{product['id']}")).json()
        assert refreshed["stock"] == product["stock"] - 2

        # Redelivery of the same event (at-least-once) does not reserve twice.
        envelope = demo.buses["inventory-service"].messages[-1]
        await demo.buses["inventory-service"].publish_raw(DEMO_ORDERS, envelope.value)
        again = (await demo.clients["inventory-service"].get(f"/api/products/{product['id']}")).json()
        assert again["stock"] == refreshed["stock"]

    async def test_trace_context_propagates_across_services(self, demo: DemoEnv) -> None:
        users, products = await catalog(demo)
        response = await place_order(demo, users[0]["id"], [(products[0]["id"], 1)])
        trace_id = response.headers["traceparent"].split("-")[1]
        payment_logs = [e for e in demo.logs if e.get("event") == "Payment captured"]
        assert payment_logs[-1]["trace_id"] == trace_id

    async def test_rejections(self, demo: DemoEnv, database: Database) -> None:
        users, products = await catalog(demo)
        unknown = await place_order(demo, "00000000-0000-0000-0000-000000000000", [(products[0]["id"], 1)])
        assert unknown.status_code == 422
        async with database.session() as session:
            low = await session.get(Product, uuid.UUID(products[0]["id"]))
            assert low is not None
            low.stock = 1
        too_many = await place_order(demo, users[0]["id"], [(products[0]["id"], 2)])
        assert too_many.status_code == 409
        assert too_many.json()["unavailable"][0]["reason"] == "insufficient_stock"
        expensive = max(products, key=lambda p: p["price_cents"])
        declined = await place_order(demo, users[1]["id"], [(expensive["id"], 3)])
        assert declined.status_code == 402
        async with database.session() as session:
            statuses = set((await session.execute(select(Order.status))).scalars())
        assert "payment_failed" in statuses

    async def test_peer_outage_returns_502_and_logs_the_failure(self, demo: DemoEnv) -> None:
        users, products = await catalog(demo)
        demo.transport.offline.add("payment-service")
        response = await place_order(demo, users[0]["id"], [(products[0]["id"], 1)])
        assert response.status_code == 502
        assert "payment-service" in response.json()["detail"]
        assert any(m.startswith("Call to payment-service failed") for m in demo.log_messages())

    async def test_service_info_declares_dependencies(self, demo: DemoEnv) -> None:
        info = (await demo.clients["order-service"].get("/service-info")).json()
        assert info["kind"] == "demo"
        assert info["dependencies"] == [
            "user-service",
            "inventory-service",
            "payment-service",
            "postgres",
            "kafka",
        ]


class TestFaultInjection:
    async def test_fault_api_requires_permissions(self, demo: DemoEnv, make_token: Callable[..., str]) -> None:
        client = demo.clients["payment-service"]
        assert (await client.get("/admin/faults")).status_code == 401
        viewer = bearer(make_token(role="viewer"))
        assert (await client.get("/admin/faults", headers=viewer)).status_code == 200
        assert (await client.post("/admin/faults", headers=viewer, json={"type": "latency"})).status_code == 403
        engineer = bearer(make_token(role="engineer"))
        unsupported = await client.post("/admin/faults", headers=engineer, json={"type": "kafka_consumer_failure"})
        assert unsupported.status_code == 422
        state = (await client.get("/admin/faults", headers=viewer)).json()
        assert "kafka_consumer_failure" not in state["supported"]
        inventory = (await demo.clients["inventory-service"].get("/admin/faults", headers=viewer)).json()
        assert "kafka_consumer_failure" in inventory["supported"]

    async def test_injection_is_audited(self, demo: DemoEnv, make_token: Callable[..., str]) -> None:
        engineer = bearer(make_token(role="engineer"))
        await demo.clients["payment-service"].post("/admin/faults", headers=engineer, json={"type": "latency"})
        [audit] = demo.buses["payment-service"].envelopes(AUDIT_EVENTS)
        assert audit.data["action"] == "demo.fault.inject"
        assert audit.data["resource_id"] == "payment-service"

    async def test_http_500_fault_breaks_business_endpoints_only(
        self, demo: DemoEnv, make_token: Callable[..., str]
    ) -> None:
        client = demo.clients["user-service"]
        engineer = bearer(make_token(role="engineer"))
        created = await client.post("/admin/faults", headers=engineer, json={"type": "http_500", "error_rate": 1.0})
        assert created.status_code == 201
        assert created.json()["activated"]["params"] == {"error_rate": 1.0}
        response = await client.get("/api/users")
        assert response.status_code == 500
        assert (await client.get("/health/ready")).status_code == 200
        error = next(e for e in demo.logs if e.get("event") == "Unhandled exception while processing request")
        assert error["http_path"] == "/api/users"
        assert error["trace_id"]

        cleared = await client.delete("/admin/faults", headers=engineer, params={"type": "http_500"})
        assert cleared.json()["cleared"] == ["http_500"]
        assert (await client.get("/api/users")).status_code == 200

    async def test_db_failure_produces_genuine_connection_errors(
        self, demo: DemoEnv, make_token: Callable[..., str]
    ) -> None:
        client = demo.clients["payment-service"]
        await client.post("/admin/faults", headers=bearer(make_token()), json={"type": "db_failure"})
        response = await client.get("/api/payments/00000000-0000-0000-0000-000000000001")
        assert response.status_code == 503
        assert response.json()["code"] == "database_unavailable"
        ready = await client.get("/health/ready")
        assert ready.status_code == 503
        assert ready.json()["checks"]["database"].startswith("error")
        failure = next(m for m in demo.log_messages() if m.startswith("Database connection failed"))
        assert "Connect" in failure or "refused" in failure.lower()

    async def test_db_failure_on_payment_cascades_to_orders(
        self, demo: DemoEnv, make_token: Callable[..., str]
    ) -> None:
        users, products = await catalog(demo)
        await demo.clients["payment-service"].post(
            "/admin/faults", headers=bearer(make_token()), json={"type": "db_failure"}
        )
        response = await place_order(demo, users[0]["id"], [(products[0]["id"], 1)])
        assert response.status_code == 502
        assert any("payment-service returned HTTP 503" in m for m in demo.log_messages())

    async def test_latency_fault_slows_requests(self, demo: DemoEnv, make_token: Callable[..., str]) -> None:
        client = demo.clients["user-service"]
        await client.post("/admin/faults", headers=bearer(make_token()), json={"type": "latency", "latency_ms": 200})
        started = time.perf_counter()
        assert (await client.get("/api/users")).status_code == 200
        assert time.perf_counter() - started >= 0.15

    async def test_crash_fault_terminates_the_process(self, demo: DemoEnv, make_token: Callable[..., str]) -> None:
        response = await demo.clients["inventory-service"].post(
            "/admin/faults", headers=bearer(make_token()), json={"type": "crash"}
        )
        assert response.status_code == 201
        await asyncio.sleep(1.1)
        assert demo.exits == [1]
        assert "Fatal error: worker process is terminating unexpectedly" in demo.log_messages()

    async def test_kafka_consumer_failure_flag(self, demo: DemoEnv, make_token: Callable[..., str]) -> None:
        response = await demo.clients["inventory-service"].post(
            "/admin/faults",
            headers=bearer(make_token()),
            json={"type": "kafka_consumer_failure", "duration_seconds": 60},
        )
        assert response.status_code == 201
        assert response.json()["activated"]["expires_at"] is not None


async def test_reservation_handles_insufficient_stock(demo: DemoEnv, database: Database) -> None:
    users, products = await catalog(demo)
    product = products[0]
    response = await place_order(demo, users[0]["id"], [(product["id"], 1)])
    assert response.status_code == 201
    async with database.session() as session:
        row = await session.get(Product, uuid.UUID(product["id"]))
        assert row is not None
        row.stock = 0  # stock sold elsewhere before the event is consumed
    await demo.deliver_orders()
    async with database.session() as session:
        reservation = (await session.execute(select(Reservation))).scalar_one()
    assert reservation.status == "insufficient_stock"
    assert "Insufficient stock to reserve order" in demo.log_messages()

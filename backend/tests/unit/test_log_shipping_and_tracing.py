from __future__ import annotations

import logging
from collections.abc import Iterator

import httpx
import pytest
from fastapi import FastAPI

from agentops.common.events import InMemoryEventBus
from agentops.common.log_shipping import LogShipper
from agentops.common.logging import configure_logging, get_logger
from agentops.common.tracing import TraceContextMiddleware, parse_traceparent, propagation_headers
from agentops.contracts.events import LogLevel, LogRecorded
from agentops.contracts.topics import LOGS_RAW


@pytest.fixture
def structured_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    configure_logging("shipper-test", "INFO", json=True)
    yield
    root.handlers, root.level = handlers, level


async def test_shipper_publishes_structured_records(structured_logging: None) -> None:
    bus = InMemoryEventBus("shipper-test")
    shipper = LogShipper(bus, service="payment-service", host="pod-1", exclude_loggers=("agentops.demo.control",))
    shipper.install()
    try:
        log = get_logger("agentops.demo.repository")
        log.info("Payment captured", order_id="o-1", amount_cents=4200)
        try:
            raise ConnectionRefusedError("connect call failed")
        except ConnectionRefusedError:
            log.exception("Database connection failed")
        get_logger("agentops.demo.control").info("fault_activated")  # excluded
        get_logger("aiokafka.producer").warning("broker down")  # transport logs never shipped
        assert await shipper.flush() == 2
    finally:
        shipper.uninstall()

    info, error = (env.payload(LogRecorded) for env in bus.envelopes(LOGS_RAW))
    assert info.service == "payment-service"
    assert info.level == LogLevel.INFO
    assert info.message == "Payment captured"
    assert info.logger == "agentops.demo.repository"
    assert info.host == "pod-1"
    assert info.attributes == {"order_id": "o-1", "amount_cents": 4200}
    assert error.level == LogLevel.ERROR
    assert error.exception_type == "ConnectionRefusedError"
    assert error.stacktrace and "connect call failed" in error.stacktrace


def test_shipper_drops_instead_of_blocking(structured_logging: None) -> None:
    shipper = LogShipper(InMemoryEventBus(), service="s", max_queue=2)
    for i in range(5):
        shipper.enqueue(f'{{"message": "m{i}", "level": "info"}}', None)
    assert shipper._queue.qsize() == 2


def test_explicit_exception_type_and_level_mapping() -> None:
    shipper = LogShipper(InMemoryEventBus(), service="s")
    event = shipper.to_event(
        '{"message": "boom", "level": "critical", "exception_type": "FatalProcessError", '
        '"timestamp": "2026-01-01T00:00:00Z", "trace_id": "t1", "custom": 1}',
        None,
    )
    assert event.level == LogLevel.CRITICAL
    assert event.exception_type == "FatalProcessError"
    assert event.trace_id == "t1"
    assert event.attributes == {"custom": 1}


class TestTraceContext:
    def test_parse_traceparent(self) -> None:
        trace, span = "4bf92f3577b34da6a3ce929d0e0e4736", "00f067aa0ba902b7"
        assert parse_traceparent(f"00-{trace}-{span}-01") == (trace, span)
        assert parse_traceparent("garbage") is None
        assert parse_traceparent(f"00-{'0' * 32}-{span}-01") is None

    async def test_middleware_continues_incoming_trace_and_propagates(self) -> None:
        app = FastAPI()
        seen: list[dict[str, str]] = []

        @app.get("/")
        async def handler() -> dict[str, str]:
            seen.append(propagation_headers())
            return {}

        app.add_middleware(TraceContextMiddleware)
        trace = "4bf92f3577b34da6a3ce929d0e0e4736"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            response = await client.get("/", headers={"traceparent": f"00-{trace}-00f067aa0ba902b7-01"})
            fresh = await client.get("/")
        assert seen[0]["traceparent"].split("-")[1] == trace
        assert response.headers["traceparent"].split("-")[1] == trace
        assert response.headers["x-request-id"]
        assert fresh.headers["traceparent"].split("-")[1] != trace

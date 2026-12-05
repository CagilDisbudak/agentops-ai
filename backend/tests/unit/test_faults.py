from __future__ import annotations

import asyncio
import random
import time
from datetime import UTC, datetime, timedelta

import pytest

from agentops.common.errors import DomainValidationError
from agentops.demo.faults import CpuBurner, FaultInjector, FaultRequest, FaultType


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def make(role: str = "payment", **kwargs: object) -> FaultInjector:
    return FaultInjector(service=f"{role}-service", role=role, rng=random.Random(1), **kwargs)  # type: ignore[arg-type]


def test_activate_applies_defaults_and_clears() -> None:
    injector = make()
    fault = injector.activate(FaultRequest(type=FaultType.HTTP_500), actor="alice")
    assert fault.params == {"error_rate": 0.7}
    assert fault.activated_by == "alice"
    assert injector.is_active(FaultType.HTTP_500)
    assert injector.clear() == [FaultType.HTTP_500]
    assert injector.active() == []


def test_faults_expire_after_duration() -> None:
    clock = Clock()
    injector = make(clock=clock)
    injector.activate(FaultRequest(type=FaultType.LATENCY, duration_seconds=30, latency_ms=100))
    clock.now += timedelta(seconds=29)
    assert injector.is_active(FaultType.LATENCY)
    clock.now += timedelta(seconds=2)
    assert not injector.is_active(FaultType.LATENCY)
    assert injector.latency_seconds() == 0.0


def test_latency_and_error_effects() -> None:
    injector = make()
    injector.activate(FaultRequest(type=FaultType.LATENCY, latency_ms=1000))
    assert 0.8 <= injector.latency_seconds() <= 1.2
    injector.activate(FaultRequest(type=FaultType.HTTP_500, error_rate=1.0))
    assert all(injector.should_fail_request() for _ in range(20))
    injector.activate(FaultRequest(type=FaultType.HTTP_500, error_rate=0.5))
    outcomes = [injector.should_fail_request() for _ in range(400)]
    assert 120 < sum(outcomes) < 280


def test_kafka_consumer_failure_is_inventory_only() -> None:
    with pytest.raises(DomainValidationError):
        make("payment").activate(FaultRequest(type=FaultType.KAFKA_CONSUMER_FAILURE))
    assert make("inventory").activate(FaultRequest(type=FaultType.KAFKA_CONSUMER_FAILURE))


async def test_crash_terminates_process_after_a_grace_period() -> None:
    exits: list[int] = []
    injector = make(exit_fn=exits.append, crash_exit_code=3)
    injector.activate(FaultRequest(type=FaultType.CRASH))
    assert exits == []  # the HTTP response is sent first
    await asyncio.sleep(1.1)
    assert exits == [3]


def test_cpu_overload_burns_cpu_until_cleared() -> None:
    burner = CpuBurner()
    injector = make(cpu_burner=burner)
    injector.activate(FaultRequest(type=FaultType.CPU_OVERLOAD, cpu_threads=1))
    assert burner.running
    start_cpu = time.process_time()
    time.sleep(0.3)
    assert time.process_time() - start_cpu > 0.1  # the process is actually consuming CPU
    injector.clear(FaultType.CPU_OVERLOAD)
    assert not burner.running


def test_request_validation() -> None:
    with pytest.raises(ValueError, match="duration_seconds"):
        FaultRequest(type=FaultType.LATENCY, duration_seconds=1)
    with pytest.raises(ValueError, match="error_rate"):
        FaultRequest(type=FaultType.HTTP_500, error_rate=1.5)


def test_demo_settings_reject_malformed_peer_urls() -> None:
    from agentops.demo.config import DemoSettings

    with pytest.raises(ValueError, match="Invalid service URL"):
        DemoSettings(user_service_url="http://127.0.0.1:19001 INVENTORY_SERVICE_URL=http://x")
    with pytest.raises(ValueError, match="absolute"):
        DemoSettings(payment_service_url="payment-service:9003")
    assert DemoSettings(order_service_url="ignored", user_service_url="http://user-service:9001")

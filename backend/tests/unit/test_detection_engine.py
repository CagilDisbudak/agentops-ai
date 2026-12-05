from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis

from agentops.contracts.events import LogIngested, LogLevel, MetricsSnapshot
from agentops.incidents.detection import DetectionEngine, DetectionState
from agentops.incidents.domain import DEFAULT_RULES, RuleDefinition

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class Rules:
    def __init__(self, rules: list[RuleDefinition]) -> None:
        self.rules = rules

    async def enabled_rules(self) -> list[RuleDefinition]:
        return [r for r in self.rules if r.enabled]


def engine(redis: Redis, *rule_ids: str, cooldown: int = 120) -> tuple[DetectionEngine, Rules]:
    rules = Rules([replace(r, cooldown_seconds=cooldown) for r in DEFAULT_RULES if not rule_ids or r.id in rule_ids])
    return DetectionEngine(DetectionState(redis), rules), rules


def snap(seconds: int, **values: object) -> MetricsSnapshot:
    return MetricsSnapshot(
        service="order-service",
        timestamp=T0 + timedelta(seconds=seconds),
        **{"up": True, "request_rate": 5.0, **values},
    )  # type: ignore[arg-type]


def err(
    seconds: float, message: str, service: str = "payment-service", log_id: int = 1, **extra: object
) -> LogIngested:
    return LogIngested(
        id=log_id,
        timestamp=T0 + timedelta(seconds=seconds),
        service=service,
        level=LogLevel.ERROR,
        message=message,
        **extra,
    )  # type: ignore[arg-type]


async def test_metric_rule_needs_consecutive_breaches(redis: Redis) -> None:
    detector, _ = engine(redis, "http_5xx_rate")
    signals, _ = await detector.on_snapshot(snap(0, error_rate=0.4))
    assert signals == []
    signals, _ = await detector.on_snapshot(snap(15, error_rate=0.5))
    [signal] = signals
    assert signal.fingerprint == "http_5xx_rate:order-service"
    assert signal.title == "High HTTP 5xx error rate on order-service"
    assert "50.0%" in signal.description
    assert signal.first_observed_at == T0  # first breaching snapshot, used for MTTD
    [evidence] = signal.evidence
    assert evidence.kind == "metric" and evidence.data["value"] == 0.5 and evidence.data["consecutive"] == 2


async def test_cooldown_suppresses_repeats_and_recovery_resets(redis: Redis) -> None:
    detector, _ = engine(redis, "high_cpu")
    for i in range(3):
        signals, _ = await detector.on_snapshot(snap(i * 15, cpu_percent=99.0))
    assert len(signals) == 1
    signals, _ = await detector.on_snapshot(snap(60, cpu_percent=99.0))
    assert signals == []  # cooldown
    _, recoveries = await detector.on_snapshot(snap(75, cpu_percent=10.0))
    [recovery] = recoveries
    assert recovery.fingerprint == "high_cpu:order-service"
    # After recovery a new streak is required (and the cooldown was released).
    for i in range(2):
        signals, _ = await detector.on_snapshot(snap(90 + i * 15, cpu_percent=99.0))
        assert signals == []
    signals, _ = await detector.on_snapshot(snap(120, cpu_percent=99.0))
    assert len(signals) == 1


async def test_missing_metrics_neither_fire_nor_recover(redis: Redis) -> None:
    detector, _ = engine(redis, "high_latency")
    await detector.on_snapshot(snap(0, latency_p95_ms=5000.0))
    signals, recoveries = await detector.on_snapshot(snap(15, up=False))  # no latency data while down
    assert signals == [] and recoveries == []
    signals, _ = await detector.on_snapshot(snap(30, latency_p95_ms=5000.0))
    assert len(signals) == 1  # streak continued across the gap


async def test_db_connection_rule_counts_matching_logs_in_window(redis: Redis) -> None:
    detector, _ = engine(redis, "db_connection_failure")
    msg = "Database connection failed: ConnectionRefusedError: [Errno 111] Connection refused"
    assert await detector.on_log(err(0, msg, log_id=1)) == []
    assert await detector.on_log(err(1, "Payment declined", log_id=2)) == []
    assert await detector.on_log(err(70, msg, log_id=3)) == []  # first one fell out of the 60 s window
    assert await detector.on_log(err(71, msg, log_id=4)) == []
    [signal] = await detector.on_log(err(72, msg, log_id=5, trace_id="t-5"))
    assert signal.title == "Database connection failures in payment-service"
    assert [e.ref_id for e in signal.evidence] == ["3", "4", "5"]
    assert signal.evidence[-1].data["trace_id"] == "t-5"
    assert signal.first_observed_at == T0 + timedelta(seconds=70)


async def test_repeated_exceptions_are_grouped_by_fingerprint(redis: Redis) -> None:
    detector, rules = engine(redis, "repeated_exceptions")
    rules.rules = [replace(r, params={"count": 3, "window_seconds": 120}) for r in rules.rules]
    signals = []
    for i in range(3):
        signals += await detector.on_log(err(i, f"Order {i} lookup failed", log_id=10 + i, exception_type="KeyError"))
        signals += await detector.on_log(
            err(i, "Unhandled exception", log_id=20 + i, exception_type="RuntimeError", service="user-service")
        )
    assert sorted(s.service for s in signals) == ["payment-service", "user-service"]
    payment = next(s for s in signals if s.service == "payment-service")
    assert payment.fingerprint.startswith("repeated_exceptions:payment-service:")
    assert payment.title == "Repeated KeyError in payment-service"


async def test_disabled_rules_are_ignored(redis: Redis) -> None:
    detector, rules = engine(redis, "high_cpu")
    rules.rules = [replace(r, enabled=False) for r in rules.rules]
    for i in range(5):
        signals, _ = await detector.on_snapshot(snap(i * 15, cpu_percent=99.0))
        assert signals == []

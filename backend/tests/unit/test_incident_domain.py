from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from agentops.common.errors import ConflictError, DomainValidationError
from agentops.contracts.events import IncidentStatus, LogIngested, LogLevel, MetricsSnapshot, Severity
from agentops.incidents.domain import (
    DEFAULT_RULES,
    TRANSITIONS,
    RuleKind,
    describe,
    ensure_transition,
    exception_fingerprint,
    higher_severity,
    incident_key,
    is_db_connection_error,
    metric_breach,
    normalize_message,
    param_defaults,
    validate_params,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)
RULES = {r.id: r for r in DEFAULT_RULES}


def snapshot(**values: object) -> MetricsSnapshot:
    return MetricsSnapshot(service="order-service", timestamp=NOW, **{"up": True, **values})  # type: ignore[arg-type]


def log(message: str, level: LogLevel = LogLevel.ERROR, **extra: object) -> LogIngested:
    return LogIngested(id=1, timestamp=NOW, service="payment-service", level=level, message=message, **extra)  # type: ignore[arg-type]


class TestLifecycle:
    @pytest.mark.parametrize(
        ("current", "target"),
        [
            (IncidentStatus.OPEN, IncidentStatus.INVESTIGATING),
            (IncidentStatus.INVESTIGATING, IncidentStatus.AWAITING_APPROVAL),
            (IncidentStatus.AWAITING_APPROVAL, IncidentStatus.RESOLVING),
            (IncidentStatus.AWAITING_APPROVAL, IncidentStatus.OPEN),
            (IncidentStatus.RESOLVING, IncidentStatus.RESOLVED),
            (IncidentStatus.RESOLVING, IncidentStatus.FAILED),
            (IncidentStatus.FAILED, IncidentStatus.INVESTIGATING),
            (IncidentStatus.OPEN, IncidentStatus.RESOLVED),
        ],
    )
    def test_allowed(self, current: IncidentStatus, target: IncidentStatus) -> None:
        ensure_transition(current, target)

    @pytest.mark.parametrize(
        ("current", "target"),
        [
            (IncidentStatus.OPEN, IncidentStatus.RESOLVING),
            (IncidentStatus.OPEN, IncidentStatus.AWAITING_APPROVAL),
            (IncidentStatus.RESOLVED, IncidentStatus.OPEN),
            (IncidentStatus.RESOLVING, IncidentStatus.OPEN),
            (IncidentStatus.OPEN, IncidentStatus.OPEN),
        ],
    )
    def test_rejected(self, current: IncidentStatus, target: IncidentStatus) -> None:
        with pytest.raises(ConflictError):
            ensure_transition(current, target)

    def test_every_status_has_an_entry_and_resolved_is_terminal(self) -> None:
        assert set(TRANSITIONS) == set(IncidentStatus)
        assert TRANSITIONS[IncidentStatus.RESOLVED] == frozenset()

    def test_helpers(self) -> None:
        assert higher_severity(Severity.MEDIUM, Severity.CRITICAL) == Severity.CRITICAL
        assert higher_severity(Severity.HIGH, Severity.LOW) == Severity.HIGH
        assert incident_key(7) == "INC-0007"


class TestMetricBreach:
    def test_error_rate_requires_traffic(self) -> None:
        rule = RULES["http_5xx_rate"]
        assert metric_breach(rule, snapshot(error_rate=0.3, request_rate=2.0)) == (True, 0.3)
        assert metric_breach(rule, snapshot(error_rate=0.3, request_rate=0.01))[0] is False
        assert metric_breach(rule, snapshot(error_rate=0.01, request_rate=5.0))[0] is False

    def test_latency_needs_enough_traffic(self) -> None:
        rule = RULES["high_latency"]
        assert metric_breach(rule, snapshot(latency_p95_ms=2500.0, request_rate=1.5)) == (True, 2500.0)
        # One slow call on a quiet service (e.g. the MCP server executing an approved restart) is not a trend.
        assert metric_breach(rule, snapshot(latency_p95_ms=1825.0, request_rate=0.2))[0] is False

    def test_rules_stored_before_a_parameter_existed_get_its_default(self) -> None:
        assert param_defaults(RuleKind.LATENCY) == {"consecutive": 2, "min_request_rate": 0.5}
        assert param_defaults(RuleKind.DB_CONNECTION) == {}

    def test_missing_data_is_not_a_breach_or_recovery(self) -> None:
        assert metric_breach(RULES["high_cpu"], snapshot()) == (None, None)

    def test_threshold_rules(self) -> None:
        assert metric_breach(RULES["high_cpu"], snapshot(cpu_percent=97.0)) == (True, 97.0)
        assert metric_breach(RULES["high_latency"], snapshot(latency_p95_ms=900.0))[0] is False
        assert metric_breach(RULES["kafka_consumer_lag"], snapshot(consumer_lag=500))[0] is True

    def test_service_down(self) -> None:
        assert metric_breach(RULES["service_unavailable"], snapshot(up=False))[0] is True
        assert metric_breach(RULES["service_unavailable"], snapshot(up=True))[0] is False


class TestLogMatchers:
    @pytest.mark.parametrize(
        "message",
        [
            "Database connection failed: ConnectionRefusedError: [Errno 111] Connection refused",
            'could not connect to server: Connection refused. Is the server running on host "db"?',
            "connection to server at 10.0.0.5, port 5432 failed: timeout expired",
            "Connection pool exhausted after 30s",
        ],
    )
    def test_db_connection_errors(self, message: str) -> None:
        assert is_db_connection_error(log(message))

    def test_non_matches(self) -> None:
        assert not is_db_connection_error(log("Database connection failed", level=LogLevel.INFO))
        assert not is_db_connection_error(log("Payment declined"))
        assert not is_db_connection_error(log("Call to payment-service failed", exception_type="ConnectError"))

    def test_driver_exceptions_with_db_context(self) -> None:
        assert is_db_connection_error(log("query failed", exception_type="OperationalError"))
        assert is_db_connection_error(
            log("pool error", exception_type="ConnectionRefusedError", attributes={"db_system": "postgresql"})
        )

    def test_exception_fingerprint_ignores_volatile_tokens(self) -> None:
        a = log("Order 3f2b1c9e-1111-4a2b-9c3d-123456789abc failed after 1532 ms", exception_type="TimeoutError")
        b = log("Order 9a8b7c6d-2222-4a2b-9c3d-abcdefabcdef failed after 87 ms", exception_type="TimeoutError")
        c = log("Order 9a8b7c6d-2222-4a2b-9c3d-abcdefabcdef failed after 87 ms", exception_type="KeyError")
        assert exception_fingerprint(a) == exception_fingerprint(b) != exception_fingerprint(c)
        assert exception_fingerprint(log("no exception")) is None
        assert exception_fingerprint(log("boom", level=LogLevel.WARNING, exception_type="X")) is None
        assert normalize_message("id deadbeefdeadbeef 42") == "id <hex> <n>"


class TestRuleParams:
    def test_validation(self) -> None:
        assert validate_params(RuleKind.CPU, {"threshold": 90, "consecutive": 4}) == {
            "threshold": 90.0,
            "consecutive": 4,
        }
        with pytest.raises(DomainValidationError):
            validate_params(RuleKind.ERROR_RATE, {"threshold": 2.0, "consecutive": 2, "min_request_rate": 0})
        with pytest.raises(DomainValidationError):
            validate_params(RuleKind.DB_CONNECTION, {"count": 3, "window_seconds": 60, "unknown": 1})

    def test_defaults_are_valid(self) -> None:
        for rule in DEFAULT_RULES:
            validate_params(rule.kind, rule.params)
        assert {r.kind for r in DEFAULT_RULES} == set(RuleKind)

    @pytest.mark.parametrize("rule", DEFAULT_RULES, ids=lambda r: r.id)
    def test_every_rule_has_a_description(self, rule: object) -> None:
        title, description = describe(replace(rule), "svc", 12.0, {"count": 4, "exception_type": "KeyError"})  # type: ignore[type-var]
        assert "svc" in title and description

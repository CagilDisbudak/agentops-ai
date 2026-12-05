"""Incident domain: lifecycle state machine, detection rule definitions and signal evaluation.

Everything here is pure (no I/O) so the rules that decide when an incident exists are unit-testable.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agentops.common.errors import ConflictError, DomainValidationError
from agentops.contracts.events import (
    SEVERITY_RANK,
    IncidentStatus,
    LogIngested,
    LogLevel,
    MetricsSnapshot,
    Severity,
)

# ---------------------------------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------------------------------
#: Incidents in these states represent an unresolved problem: new signals attach to them.
ACTIVE_STATUSES: frozenset[IncidentStatus] = frozenset(
    {
        IncidentStatus.OPEN,
        IncidentStatus.INVESTIGATING,
        IncidentStatus.AWAITING_APPROVAL,
        IncidentStatus.RESOLVING,
        IncidentStatus.FAILED,
    }
)

TRANSITIONS: dict[IncidentStatus, frozenset[IncidentStatus]] = {
    IncidentStatus.OPEN: frozenset({IncidentStatus.INVESTIGATING, IncidentStatus.RESOLVED}),
    IncidentStatus.INVESTIGATING: frozenset(
        {
            IncidentStatus.AWAITING_APPROVAL,
            IncidentStatus.RESOLVED,
            IncidentStatus.FAILED,
            IncidentStatus.OPEN,
        }
    ),
    IncidentStatus.AWAITING_APPROVAL: frozenset(
        {IncidentStatus.RESOLVING, IncidentStatus.OPEN, IncidentStatus.RESOLVED}
    ),
    IncidentStatus.RESOLVING: frozenset({IncidentStatus.RESOLVED, IncidentStatus.FAILED}),
    IncidentStatus.FAILED: frozenset({IncidentStatus.INVESTIGATING, IncidentStatus.OPEN, IncidentStatus.RESOLVED}),
    IncidentStatus.RESOLVED: frozenset(),
}


def ensure_transition(current: IncidentStatus, target: IncidentStatus) -> None:
    if target == current:
        raise ConflictError(f"Incident is already {current.value}")
    if target not in TRANSITIONS[current]:
        allowed = ", ".join(sorted(s.value for s in TRANSITIONS[current])) or "none"
        raise ConflictError(f"Cannot move incident from {current.value} to {target.value} (allowed: {allowed})")


def higher_severity(a: Severity, b: Severity) -> Severity:
    return a if SEVERITY_RANK[a] >= SEVERITY_RANK[b] else b


def incident_key(number: int) -> str:
    return f"INC-{number:04d}"


# ---------------------------------------------------------------------------------------------------
# Detection rules
# ---------------------------------------------------------------------------------------------------
class RuleKind(StrEnum):
    ERROR_RATE = "error_rate"
    SERVICE_DOWN = "service_down"
    DB_CONNECTION = "db_connection_failure"
    CPU = "cpu"
    MEMORY = "memory"
    LATENCY = "latency"
    CONSUMER_LAG = "consumer_lag"
    REPEATED_EXCEPTIONS = "repeated_exceptions"


METRIC_KINDS = frozenset(
    {
        RuleKind.ERROR_RATE,
        RuleKind.SERVICE_DOWN,
        RuleKind.CPU,
        RuleKind.MEMORY,
        RuleKind.LATENCY,
        RuleKind.CONSUMER_LAG,
    }
)
LOG_KINDS = frozenset({RuleKind.DB_CONNECTION, RuleKind.REPEATED_EXCEPTIONS})

METRIC_FIELD: dict[RuleKind, str] = {
    RuleKind.ERROR_RATE: "error_rate",
    RuleKind.CPU: "cpu_percent",
    RuleKind.MEMORY: "memory_mb",
    RuleKind.LATENCY: "latency_p95_ms",
    RuleKind.CONSUMER_LAG: "consumer_lag",
}


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ThresholdParams(_Params):
    threshold: float = Field(gt=0)
    consecutive: int = Field(default=2, ge=1, le=20, description="Consecutive breaching snapshots required")


class ErrorRateParams(ThresholdParams):
    threshold: float = Field(gt=0, le=1, description="Share of requests answered with 5xx")
    min_request_rate: float = Field(default=0.1, ge=0, description="Ignore services with less traffic (req/s)")


class LatencyParams(ThresholdParams):
    threshold: float = Field(gt=0, description="p95 latency in milliseconds")
    #: A p95 over a handful of requests is one slow call, not a trend: for example a low-traffic service whose
    #: only slow request was an approved restart it was asked to perform.
    min_request_rate: float = Field(default=0.5, ge=0, description="Ignore services with less traffic (req/s)")


class ServiceDownParams(_Params):
    consecutive: int = Field(default=2, ge=1, le=20)


class LogWindowParams(_Params):
    count: int = Field(ge=1, le=10_000, description="Matching log records required")
    window_seconds: int = Field(ge=10, le=3600, description="Sliding window length")


PARAMS_MODEL: dict[RuleKind, type[_Params]] = {
    RuleKind.ERROR_RATE: ErrorRateParams,
    RuleKind.SERVICE_DOWN: ServiceDownParams,
    RuleKind.DB_CONNECTION: LogWindowParams,
    RuleKind.CPU: ThresholdParams,
    RuleKind.MEMORY: ThresholdParams,
    RuleKind.LATENCY: LatencyParams,
    RuleKind.CONSUMER_LAG: ThresholdParams,
    RuleKind.REPEATED_EXCEPTIONS: LogWindowParams,
}


def param_defaults(kind: RuleKind) -> dict[str, Any]:
    """Defaults of a rule kind's optional parameters (fills in rules stored before a parameter existed)."""
    return {name: f.default for name, f in PARAMS_MODEL[kind].model_fields.items() if not f.is_required()}


def validate_params(kind: RuleKind, params: dict[str, Any]) -> dict[str, Any]:
    try:
        return PARAMS_MODEL[kind].model_validate(params).model_dump()
    except ValueError as exc:
        raise DomainValidationError(f"Invalid parameters for {kind.value} rule: {exc}") from exc


@dataclass(frozen=True, slots=True)
class RuleDefinition:
    id: str
    name: str
    kind: RuleKind
    params: dict[str, Any]
    severity: Severity
    enabled: bool = True
    cooldown_seconds: int = 120
    description: str = ""

    def param(self, name: str) -> Any:
        return self.params[name]


DEFAULT_RULES: tuple[RuleDefinition, ...] = (
    RuleDefinition(
        "http_5xx_rate",
        "High HTTP 5xx error rate",
        RuleKind.ERROR_RATE,
        {"threshold": 0.05, "consecutive": 2, "min_request_rate": 0.1},
        Severity.HIGH,
        description="Share of 5xx responses above the threshold.",
    ),
    RuleDefinition(
        "service_unavailable",
        "Service unavailable",
        RuleKind.SERVICE_DOWN,
        {"consecutive": 2},
        Severity.CRITICAL,
        description="Readiness probe unreachable.",
    ),
    RuleDefinition(
        "db_connection_failure",
        "Database connection failures",
        RuleKind.DB_CONNECTION,
        {"count": 3, "window_seconds": 60},
        Severity.HIGH,
        description="Repeated database connectivity errors in application logs.",
    ),
    RuleDefinition(
        "high_cpu",
        "High CPU usage",
        RuleKind.CPU,
        {"threshold": 85.0, "consecutive": 3},
        Severity.MEDIUM,
        description="Process CPU above the threshold (percent of one core).",
    ),
    RuleDefinition(
        "high_memory",
        "High memory usage",
        RuleKind.MEMORY,
        {"threshold": 220.0, "consecutive": 3},
        Severity.MEDIUM,
        description="Resident memory above the threshold (MB).",
    ),
    RuleDefinition(
        "high_latency",
        "Excessive response latency",
        RuleKind.LATENCY,
        {"threshold": 1500.0, "consecutive": 2, "min_request_rate": 0.5},
        Severity.MEDIUM,
        description="p95 latency above the threshold (ms).",
    ),
    RuleDefinition(
        "kafka_consumer_lag",
        "Kafka consumer lag",
        RuleKind.CONSUMER_LAG,
        {"threshold": 100.0, "consecutive": 2},
        Severity.MEDIUM,
        description="Consumer group behind the end of its topic (messages).",
    ),
    RuleDefinition(
        "repeated_exceptions",
        "Repeated application exceptions",
        RuleKind.REPEATED_EXCEPTIONS,
        {"count": 5, "window_seconds": 120},
        Severity.MEDIUM,
        description="The same exception raised repeatedly.",
    ),
)


# ---------------------------------------------------------------------------------------------------
# Signals
# ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class EvidenceItem:
    kind: str  # "log" | "metric"
    service: str
    observed_at: datetime
    summary: str
    ref_id: str | None = None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Signal:
    """A rule firing for a service. Turned into a new, deduplicated or correlated incident."""

    rule: RuleDefinition
    service: str
    fingerprint: str
    title: str
    description: str
    observed_at: datetime
    first_observed_at: datetime
    evidence: tuple[EvidenceItem, ...] = ()

    @property
    def severity(self) -> Severity:
        return self.rule.severity


@dataclass(frozen=True, slots=True)
class Recovery:
    """A metric condition that was breaching has returned to normal."""

    rule_id: str
    service: str
    fingerprint: str
    observed_at: datetime


def fingerprint_for(rule: RuleDefinition, service: str, discriminator: str | None = None) -> str:
    return f"{rule.id}:{service}" + (f":{discriminator}" if discriminator else "")


def metric_breach(rule: RuleDefinition, snapshot: MetricsSnapshot) -> tuple[bool | None, float | None]:
    """Return ``(breached, observed_value)``; ``breached`` is None when there is no data to judge."""
    if rule.kind == RuleKind.SERVICE_DOWN:
        return (not snapshot.up), None
    value = getattr(snapshot, METRIC_FIELD[rule.kind])
    if value is None:
        return None, None
    value = float(value)
    breached = value > float(rule.param("threshold"))
    if rule.kind in (RuleKind.ERROR_RATE, RuleKind.LATENCY):
        breached = breached and float(snapshot.request_rate or 0.0) >= float(rule.param("min_request_rate"))
    return breached, value


_DB_MESSAGE = re.compile(
    r"database connection|could not connect to (the )?(server|database)|connection to server .* failed"
    r"|too many (db |database )?connections|connection pool .*(exhausted|timed? ?out)",
    re.IGNORECASE,
)
_DB_EXCEPTIONS = frozenset(
    {
        "OperationalError",
        "InterfaceError",
        "CannotConnectNowError",
        "ConnectionDoesNotExistError",
        "TooManyConnectionsError",
        "PoolTimeout",
    }
)
_SEVERE = frozenset({LogLevel.ERROR, LogLevel.CRITICAL})


def is_db_connection_error(log: LogIngested) -> bool:
    if log.level not in _SEVERE:
        return False
    if _DB_MESSAGE.search(log.message):
        return True
    return log.exception_type in _DB_EXCEPTIONS or (
        "db_system" in log.attributes and log.exception_type in {"ConnectionRefusedError", "TimeoutError", "OSError"}
    )


_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)
_HEX = re.compile(r"\b[0-9a-f]{12,}\b", re.IGNORECASE)
_NUMBER = re.compile(r"\d+")


def normalize_message(message: str) -> str:
    """Strip volatile tokens so the same failure maps to one fingerprint."""
    text = _UUID.sub("<uuid>", message)
    text = _HEX.sub("<hex>", text)
    return _NUMBER.sub("<n>", text)[:300]


def exception_fingerprint(log: LogIngested) -> str | None:
    if log.level not in _SEVERE or not log.exception_type:
        return None
    raw = f"{log.service}|{log.exception_type}|{normalize_message(log.message)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def describe(
    rule: RuleDefinition, service: str, observed: float | None, extra: dict[str, Any] | None = None
) -> tuple[str, str]:
    """Human-readable title and description for a signal."""
    extra = extra or {}
    p = rule.params
    value = observed or 0.0
    streak = f"for {p.get('consecutive')} consecutive checks"
    count, window = extra.get("count", p.get("count")), p.get("window_seconds")
    templates: dict[RuleKind, tuple[str, str]] = {
        RuleKind.ERROR_RATE: (
            f"High HTTP 5xx error rate on {service}",
            f"5xx error rate {value:.1%} exceeded {p.get('threshold', 0):.1%} {streak}.",
        ),
        RuleKind.SERVICE_DOWN: (f"{service} is unavailable", f"Readiness probe failed {streak}."),
        RuleKind.DB_CONNECTION: (
            f"Database connection failures in {service}",
            f"{count} database connection errors within {window}s.",
        ),
        RuleKind.CPU: (
            f"High CPU usage on {service}",
            f"CPU {value:.0f}% above {p.get('threshold', 0):.0f}% {streak}.",
        ),
        RuleKind.MEMORY: (
            f"High memory usage on {service}",
            f"Resident memory {value:.0f} MB above {p.get('threshold', 0):.0f} MB {streak}.",
        ),
        RuleKind.LATENCY: (
            f"Excessive response latency on {service}",
            f"p95 latency {value:.0f} ms above {p.get('threshold', 0):.0f} ms {streak}.",
        ),
        RuleKind.CONSUMER_LAG: (
            f"Kafka consumer lag on {service}",
            f"Consumer is {value:.0f} messages behind (threshold {p.get('threshold', 0):.0f}).",
        ),
        RuleKind.REPEATED_EXCEPTIONS: (
            f"Repeated {extra.get('exception_type', 'exception')} in {service}",
            f"{count} occurrences within {window}s: {str(extra.get('message', ''))[:200]}",
        ),
    }
    return templates[rule.kind]

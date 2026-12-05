"""Versioned Kafka event payloads (v1). These models are the source of truth for docs/events.md.

Rules:
* Payload models are immutable and forbid unknown fields at the producer side.
* Consumers parse with ``model_validate`` and treat validation errors as non-retryable (-> DLQ).
* Breaking changes require a new ``event_version``; consumers accept the current and previous version.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class EventPayload(BaseModel):
    """Base class: each subclass declares the ``event_type`` and ``event_version`` it represents."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    EVENT_TYPE: ClassVar[str]
    EVENT_VERSION: ClassVar[int] = 1


# ---------------------------------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------------------------------
class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class LogRecorded(EventPayload):
    EVENT_TYPE: ClassVar[str] = "log.recorded"

    timestamp: datetime
    service: str = Field(min_length=1, max_length=100)
    level: LogLevel
    message: str = Field(max_length=10_000)
    logger: str | None = Field(default=None, max_length=200)
    request_id: str | None = Field(default=None, max_length=128)
    trace_id: str | None = Field(default=None, max_length=128)
    span_id: str | None = Field(default=None, max_length=128)
    exception_type: str | None = Field(default=None, max_length=200)
    stacktrace: str | None = Field(default=None, max_length=20_000)
    host: str | None = Field(default=None, max_length=200)
    attributes: dict[str, Any] = Field(default_factory=dict)


class LogIngested(LogRecorded):
    EVENT_TYPE: ClassVar[str] = "log.ingested"

    id: int


# ---------------------------------------------------------------------------------------------------
# Metrics and health
# ---------------------------------------------------------------------------------------------------
class ServiceStatus(StrEnum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    DOWN = "down"
    UNKNOWN = "unknown"


class MetricsSnapshot(EventPayload):
    EVENT_TYPE: ClassVar[str] = "metrics.snapshot"

    service: str
    timestamp: datetime
    up: bool
    cpu_percent: float | None = None
    memory_mb: float | None = None
    latency_p95_ms: float | None = None
    request_rate: float | None = None
    error_rate: float | None = None
    consumer_lag: int | None = None


class ServiceHealthChanged(EventPayload):
    EVENT_TYPE: ClassVar[str] = "service.health_changed"

    service: str
    previous_status: ServiceStatus
    status: ServiceStatus
    reason: str | None = None
    changed_at: datetime


# ---------------------------------------------------------------------------------------------------
# Incidents
# ---------------------------------------------------------------------------------------------------
class IncidentStatus(StrEnum):
    OPEN = "OPEN"
    INVESTIGATING = "INVESTIGATING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    RESOLVING = "RESOLVING"
    RESOLVED = "RESOLVED"
    FAILED = "FAILED"


class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


#: Ordering used for escalation and thresholds (shared so services agree on it).
SEVERITY_RANK: dict[Severity, int] = {
    Severity.LOW: 0,
    Severity.MEDIUM: 1,
    Severity.HIGH: 2,
    Severity.CRITICAL: 3,
}


class _IncidentEventBase(EventPayload):
    incident_id: UUID
    number: int
    title: str
    severity: Severity
    status: IncidentStatus
    previous_status: IncidentStatus | None = None
    #: Set when the severity changed with this event (escalation or manual change).
    previous_severity: Severity | None = None
    affected_services: list[str]
    rule_id: str | None = None
    fingerprint: str | None = None
    created_at: datetime
    resolved_at: datetime | None = None


class IncidentCreated(_IncidentEventBase):
    EVENT_TYPE: ClassVar[str] = "incident.created"


class IncidentUpdated(_IncidentEventBase):
    EVENT_TYPE: ClassVar[str] = "incident.updated"


class IncidentStatusChanged(_IncidentEventBase):
    EVENT_TYPE: ClassVar[str] = "incident.status_changed"


class IncidentResolved(_IncidentEventBase):
    EVENT_TYPE: ClassVar[str] = "incident.resolved"


# ---------------------------------------------------------------------------------------------------
# Approvals
# ---------------------------------------------------------------------------------------------------
class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    #: Claimed by the MCP server for one execution (single use); ends as ``executed`` or ``failed``.
    EXECUTING = "executing"
    EXECUTED = "executed"
    FAILED = "failed"


#: State-changing actions that always need a human approval (FR-HITL-1). The MCP server refuses to run
#: the matching write tools without an approved, unexpired, unused approval whose parameters match.
APPROVAL_REQUIRED_ACTIONS: tuple[str, ...] = ("restart_demo_service", "scale_deployment", "create_github_issue")


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class _ApprovalEventBase(EventPayload):
    approval_id: UUID
    incident_id: UUID
    agent_run_id: UUID | None = None
    action: str
    parameters: dict[str, Any]
    risk_level: RiskLevel
    status: ApprovalStatus


class ApprovalRequested(_ApprovalEventBase):
    EVENT_TYPE: ClassVar[str] = "approval.requested"

    reasoning: str
    expected_impact: str


class ApprovalDecided(_ApprovalEventBase):
    EVENT_TYPE: ClassVar[str] = "approval.decided"

    decided_by: str
    comment: str | None = None


class ApprovalExecuted(_ApprovalEventBase):
    EVENT_TYPE: ClassVar[str] = "approval.executed"

    executed_by: str
    success: bool
    result: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------------------------------
# Agent and remediation
# ---------------------------------------------------------------------------------------------------
class TokenUsage(BaseModel):
    model_config = ConfigDict(frozen=True)

    prompt: int = 0
    completion: int = 0

    @property
    def total(self) -> int:
        return self.prompt + self.completion


class _AgentEventBase(EventPayload):
    run_id: UUID
    incident_id: UUID


class AgentRunStarted(_AgentEventBase):
    EVENT_TYPE: ClassVar[str] = "agent.run_started"

    provider: str
    model: str


class AgentStepCompleted(_AgentEventBase):
    EVENT_TYPE: ClassVar[str] = "agent.step_completed"

    node: str
    status: Literal["completed", "failed", "skipped"]
    summary: str
    tokens: TokenUsage = Field(default_factory=TokenUsage)


class AgentAnalysisCompleted(_AgentEventBase):
    EVENT_TYPE: ClassVar[str] = "agent.analysis_completed"

    analysis: dict[str, Any]
    remediation: dict[str, Any] | None = None


class AgentRunFinished(_AgentEventBase):
    EVENT_TYPE: ClassVar[str] = "agent.run_finished"

    status: Literal["completed", "failed", "timed_out", "awaiting_approval", "cancelled"]
    error: str | None = None
    tokens: TokenUsage = Field(default_factory=TokenUsage)


class RemediationExecuted(EventPayload):
    EVENT_TYPE: ClassVar[str] = "remediation.executed"

    incident_id: UUID
    approval_id: UUID
    action: str
    parameters: dict[str, Any]
    success: bool
    details: dict[str, Any] = Field(default_factory=dict)


class RemediationVerified(EventPayload):
    EVENT_TYPE: ClassVar[str] = "remediation.verified"

    incident_id: UUID
    approval_id: UUID | None = None
    verified: bool
    details: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------------------------------
# Notifications and audit
# ---------------------------------------------------------------------------------------------------
class NotificationCreated(EventPayload):
    EVENT_TYPE: ClassVar[str] = "notification.created"

    notification_id: UUID
    user_id: UUID | None = None
    audience_role: str | None = None
    type: str
    severity: str
    title: str
    body: str
    incident_id: UUID | None = None
    link: str | None = None
    created_at: datetime


class AuditOutcome(StrEnum):
    SUCCESS = "success"
    FAILURE = "failure"
    DENIED = "denied"


class AuditRecorded(EventPayload):
    EVENT_TYPE: ClassVar[str] = "audit.recorded"

    occurred_at: datetime
    actor_type: Literal["user", "service", "agent", "system"]
    actor_id: str | None = None
    actor_name: str | None = None
    action: str = Field(min_length=1, max_length=100)
    resource_type: str | None = Field(default=None, max_length=100)
    resource_id: str | None = Field(default=None, max_length=200)
    outcome: AuditOutcome
    details: dict[str, Any] = Field(default_factory=dict)
    ip_address: str | None = None
    source_service: str


# ---------------------------------------------------------------------------------------------------
# Demo business events
# ---------------------------------------------------------------------------------------------------
class OrderItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    product_id: UUID
    quantity: int = Field(gt=0)


class OrderCreated(EventPayload):
    EVENT_TYPE: ClassVar[str] = "order.created"

    order_id: UUID
    user_id: UUID
    items: list[OrderItem]
    total_cents: int
    created_at: datetime


#: Registry used by consumers to resolve ``event_type`` -> payload model.
EVENT_REGISTRY: dict[str, type[EventPayload]] = {
    model.EVENT_TYPE: model
    for model in (
        LogRecorded,
        LogIngested,
        MetricsSnapshot,
        ServiceHealthChanged,
        IncidentCreated,
        IncidentUpdated,
        IncidentStatusChanged,
        IncidentResolved,
        ApprovalRequested,
        ApprovalDecided,
        AgentRunStarted,
        AgentStepCompleted,
        AgentAnalysisCompleted,
        AgentRunFinished,
        RemediationExecuted,
        RemediationVerified,
        NotificationCreated,
        AuditRecorded,
        OrderCreated,
    )
}

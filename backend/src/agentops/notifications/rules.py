"""Which platform events notify whom (FR-NOT-1): incidents created, escalated, failed and resolved; approvals
requested and decided; remediation results."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

from agentops.common.events.envelope import EventEnvelope
from agentops.contracts.events import (
    SEVERITY_RANK,
    ApprovalDecided,
    ApprovalExecuted,
    ApprovalRequested,
    IncidentCreated,
    IncidentResolved,
    IncidentStatusChanged,
    IncidentUpdated,
    Severity,
)
from agentops.incidents.domain import incident_key

SEVERITIES = ("low", "medium", "high", "critical")
ENGINEERS = "engineer"  # approval and remediation notifications go to those who can act (engineers and admins)


@dataclass(frozen=True)
class NotificationSpec:
    type: str
    severity: str
    title: str
    body: str
    incident_id: uuid.UUID | None
    audience_role: str | None = None


def _params(parameters: dict[str, object]) -> str:
    return json.dumps(parameters, sort_keys=True)


def notification_for(envelope: EventEnvelope) -> NotificationSpec | None:
    event_type = envelope.event_type
    if event_type in (
        IncidentCreated.EVENT_TYPE,
        IncidentUpdated.EVENT_TYPE,
        IncidentStatusChanged.EVENT_TYPE,
        IncidentResolved.EVENT_TYPE,
    ):
        cls = {
            IncidentCreated.EVENT_TYPE: IncidentCreated,
            IncidentUpdated.EVENT_TYPE: IncidentUpdated,
            IncidentStatusChanged.EVENT_TYPE: IncidentStatusChanged,
            IncidentResolved.EVENT_TYPE: IncidentResolved,
        }[event_type]
        incident = envelope.payload(cls)
        key = incident_key(incident.number)
        services = ", ".join(incident.affected_services) or "no service"
        if event_type == IncidentCreated.EVENT_TYPE:
            return NotificationSpec(
                "incident.created",
                incident.severity.value,
                f"{key} opened: {incident.title}",
                f"{incident.severity.value.capitalize()} incident affecting {services}"
                f" (rule {incident.rule_id or 'manual'}).",
                incident.incident_id,
            )
        if event_type == IncidentUpdated.EVENT_TYPE:
            previous = incident.previous_severity
            if previous is None or SEVERITY_RANK[incident.severity] <= SEVERITY_RANK[Severity(previous)]:
                return None
            return NotificationSpec(
                "incident.escalated",
                incident.severity.value,
                f"{key} escalated to {incident.severity.value}: {incident.title}",
                f"Severity raised from {previous.value} to {incident.severity.value}; affected: {services}.",
                incident.incident_id,
            )
        if event_type == IncidentStatusChanged.EVENT_TYPE:
            if incident.status.value != "FAILED":
                return None
            return NotificationSpec(
                "incident.failed",
                "high",
                f"{key} needs attention: {incident.title}",
                "Automated investigation or remediation failed; the incident is back with the on-call engineers.",
                incident.incident_id,
            )
        return NotificationSpec(
            "incident.resolved",
            "low",
            f"{key} resolved: {incident.title}",
            f"Resolved; affected: {services}.",
            incident.incident_id,
        )
    if event_type == ApprovalRequested.EVENT_TYPE:
        approval = envelope.payload(ApprovalRequested)
        return NotificationSpec(
            "approval.requested",
            approval.risk_level.value,
            f"Approval needed: {approval.action} {_params(approval.parameters)}",
            f"{approval.reasoning[:600]}\nExpected impact: {approval.expected_impact[:300]}\n"
            f"Risk: {approval.risk_level.value}.",
            approval.incident_id,
            ENGINEERS,
        )
    if event_type == ApprovalDecided.EVENT_TYPE:
        decided = envelope.payload(ApprovalDecided)
        return NotificationSpec(
            "approval.decided",
            "low",
            f"Approval {decided.status.value}: {decided.action} {_params(decided.parameters)}",
            f"Decided by {decided.decided_by}" + (f": {decided.comment}" if decided.comment else "."),
            decided.incident_id,
            ENGINEERS,
        )
    if event_type == ApprovalExecuted.EVENT_TYPE:
        executed = envelope.payload(ApprovalExecuted)
        outcome = "succeeded" if executed.success else "failed"
        detail = "" if executed.success else f": {str(executed.result.get('error', ''))[:300]}"
        return NotificationSpec(
            "remediation.executed" if executed.success else "remediation.failed",
            "low" if executed.success else "high",
            f"Remediation {outcome}: {executed.action} {_params(executed.parameters)}",
            f"Executed by {executed.executed_by}{detail}.",
            executed.incident_id,
            ENGINEERS,
        )
    return None


def severity_at_least(severity: str, minimum: str) -> bool:
    return SEVERITIES.index(severity if severity in SEVERITIES else "low") >= SEVERITIES.index(minimum)

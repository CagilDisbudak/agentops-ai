"""The report's "How it was fixed" section is written from recorded decisions and executions only."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from agentops.incidents.models import ApprovalRequest, Incident
from agentops.incidents.reports import fix_steps

AT = datetime(2026, 12, 5, 20, 46, 17, tzinfo=UTC)


def approval(status: str, **extra: object) -> ApprovalRequest:
    return ApprovalRequest(
        id=uuid.uuid4(),
        action="restart_demo_service",
        parameters={"service": "payment-service"},
        status=status,
        decided_by="admin@agentops.local",
        **extra,
    )


def test_an_executed_fix_and_the_verified_recovery() -> None:
    incident = Incident(
        status="RESOLVED",
        resolution_summary='Resolved by the AI agent after human approval: restart_demo_service {"service": '
        '"payment-service"} succeeded (approved by admin@agentops.local). Recovery verified: payment-service healthy.',
    )
    steps = fix_steps(
        incident, [approval("rejected", decision_comment="Not now"), approval("executed", executed_at=AT)]
    )
    assert steps == [
        'Restart payment-service: rejected by admin@agentops.local ("Not now"); not executed.',
        "Restart payment-service: approved by admin@agentops.local, executed 2026-12-05T20:46:17+00:00, succeeded.",
        "Recovery verified: payment-service healthy.",
    ]


def test_a_failed_fix_reports_the_error() -> None:
    incident = Incident(status="FAILED", resolution_summary=None)
    [step] = fix_steps(
        incident, [approval("failed", executed_at=AT, execution_result={"error": "container not found"})]
    )
    assert step.endswith("failed: container not found.")

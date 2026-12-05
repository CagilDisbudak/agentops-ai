"""Human approvals for state-changing actions (FR-HITL-1..3).

Lifecycle: ``pending`` -> ``approved`` | ``rejected`` | ``expired``; an approved request is claimed exactly once
by the MCP server (``validate`` -> ``executing``) and finished with ``complete`` (``executed`` | ``failed``).
``validate`` compares the action and the canonical JSON of the parameters, so an approval for
``restart payment-service`` can never be used to restart anything else.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from prometheus_client import Counter
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agentops.common.audit import AuditEmitter
from agentops.common.db import utcnow
from agentops.common.errors import ConflictError, DomainValidationError, NotFoundError
from agentops.common.events.bus import EventBus
from agentops.common.logging import get_logger
from agentops.common.security.principal import Principal
from agentops.contracts.events import (
    APPROVAL_REQUIRED_ACTIONS,
    ApprovalDecided,
    ApprovalExecuted,
    ApprovalRequested,
    ApprovalStatus,
    AuditOutcome,
    IncidentStatus,
    RiskLevel,
)
from agentops.contracts.topics import APPROVALS_EVENTS
from agentops.incidents.models import ApprovalRequest
from agentops.incidents.service import IncidentService

logger = get_logger(__name__)
APPROVAL_OUTCOMES = Counter(
    "agentops_approval_outcomes_total", "Approval decisions and executions", ["action", "status"]
)

# Known label combinations start at 0, so increase()/rate() also count the first event after a restart.
for _action in APPROVAL_REQUIRED_ACTIONS:
    for _status in (
        ApprovalStatus.APPROVED,
        ApprovalStatus.REJECTED,
        ApprovalStatus.EXPIRED,
        ApprovalStatus.EXECUTED,
        ApprovalStatus.FAILED,
    ):
        APPROVAL_OUTCOMES.labels(_action, _status.value)

_OPEN = (ApprovalStatus.PENDING.value, ApprovalStatus.APPROVED.value)


def canonical(parameters: dict[str, Any]) -> str:
    """Order-independent, whitespace-free JSON used for the exact-match check."""
    return json.dumps(parameters, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _event_base(approval: ApprovalRequest) -> dict[str, Any]:
    return {
        "approval_id": approval.id,
        "incident_id": approval.incident_id,
        "agent_run_id": approval.agent_run_id,
        "action": approval.action,
        "parameters": approval.parameters,
        "risk_level": RiskLevel(approval.risk_level),
        "status": ApprovalStatus(approval.status),
    }


class ApprovalService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        bus: EventBus,
        audit: AuditEmitter,
        ttl_seconds: int,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._session = session
        self._bus = bus
        self._audit = audit
        self._ttl = ttl_seconds
        self._clock = clock
        self._incidents = IncidentService(session, bus=bus, audit=audit, clock=clock)
        self._pending: list[ApprovalRequested | ApprovalDecided | ApprovalExecuted] = []

    async def flush_events(self) -> None:
        """Publish events collected during the request (call after the transaction commits)."""
        payloads, self._pending = self._pending, []
        for payload in payloads:
            try:
                await self._bus.publish(APPROVALS_EVENTS, payload, key=str(payload.incident_id))
            except Exception as exc:
                logger.error("approval_event_publish_failed", event_type=payload.EVENT_TYPE, error=str(exc))

    # -- queries -----------------------------------------------------------------------------------
    async def get(self, approval_id: uuid.UUID) -> ApprovalRequest:
        approval = await self._session.get(ApprovalRequest, approval_id)
        if approval is None:
            raise NotFoundError("Approval request not found")
        self._expire_if_due(approval)
        return approval

    async def list_approvals(
        self, *, status: str | None, incident_id: uuid.UUID | None, limit: int, offset: int
    ) -> tuple[list[ApprovalRequest], int]:
        await self._expire_due()
        conditions = []
        if status:
            conditions.append(ApprovalRequest.status == status)
        if incident_id:
            conditions.append(ApprovalRequest.incident_id == incident_id)
        total = int(
            await self._session.scalar(select(func.count()).select_from(ApprovalRequest).where(*conditions)) or 0
        )
        rows = await self._session.execute(
            select(ApprovalRequest)
            .where(*conditions)
            .order_by(ApprovalRequest.requested_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(rows.scalars()), total

    # -- commands ----------------------------------------------------------------------------------
    async def request(
        self,
        actor: Principal,
        *,
        incident_ref: str,
        action: str,
        parameters: dict[str, Any],
        reasoning: str,
        expected_impact: str,
        risk_level: RiskLevel,
        evidence: list[dict[str, Any]],
        agent_run_id: uuid.UUID | None = None,
        ttl_seconds: int | None = None,
        translations: dict[str, dict[str, str]] | None = None,
    ) -> ApprovalRequest:
        if action not in APPROVAL_REQUIRED_ACTIONS:
            raise DomainValidationError(f"Action {action!r} does not take approvals")
        incident = await self._incidents.resolve(incident_ref)
        if incident.status == IncidentStatus.RESOLVED.value:
            raise ConflictError(f"Incident {incident.number} is already resolved")
        await self._expire_due(incident.id)
        for existing in await self._open_for(incident.id):
            if existing.action == action and canonical(existing.parameters) == canonical(parameters):
                raise ConflictError(
                    f"An open approval for this action already exists ({existing.id}, {existing.status})"
                )
        now = self._clock()
        approval = ApprovalRequest(
            incident_id=incident.id,
            agent_run_id=agent_run_id,
            action=action,
            parameters=parameters,
            reasoning=reasoning,
            expected_impact=expected_impact,
            risk_level=risk_level.value,
            evidence=evidence,
            translations=translations or {},
            status=ApprovalStatus.PENDING.value,
            requested_by=actor.display_name,
            requested_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds or self._ttl),
        )
        self._session.add(approval)
        await self._session.flush()
        self._incidents.repository.add_event(
            incident.id,
            "approval_requested",
            actor.display_name,
            f"Approval requested: {action} {canonical(parameters)}",
            {"approval_id": str(approval.id), "action": action, "risk_level": risk_level.value},
            occurred_at=now,
        )
        self._pending.append(
            ApprovalRequested(**_event_base(approval), reasoning=reasoning, expected_impact=expected_impact)
        )
        await self._audit.emit(
            "approval.request",
            principal=actor,
            resource_type="approval",
            resource_id=str(approval.id),
            details={"incident_id": str(incident.id), "action": action, "parameters": parameters},
        )
        return approval

    async def decide(
        self, actor: Principal, approval_id: uuid.UUID, *, approve: bool, comment: str | None
    ) -> ApprovalRequest:
        approval = await self.get(approval_id)
        if approval.status != ApprovalStatus.PENDING.value:
            await self._audit.emit(
                "approval.approve" if approve else "approval.reject",
                principal=actor,
                outcome=AuditOutcome.DENIED,
                resource_type="approval",
                resource_id=str(approval.id),
                details={"reason": f"status is {approval.status}"},
            )
            raise ConflictError(f"Approval is {approval.status}; only pending approvals can be decided")
        now = self._clock()
        approval.status = (ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED).value
        APPROVAL_OUTCOMES.labels(approval.action, approval.status).inc()
        approval.decided_at = now
        approval.decided_by = actor.display_name
        approval.decision_comment = comment
        verb = "approved" if approve else "rejected"
        self._incidents.repository.add_event(
            approval.incident_id,
            f"approval_{verb}",
            actor.display_name,
            f"{approval.action} {verb}" + (f": {comment}" if comment else ""),
            {"approval_id": str(approval.id)},
            occurred_at=now,
        )
        self._pending.append(ApprovalDecided(**_event_base(approval), decided_by=actor.display_name, comment=comment))
        await self._audit.emit(
            "approval.approve" if approve else "approval.reject",
            principal=actor,
            resource_type="approval",
            resource_id=str(approval.id),
            details={"action": approval.action, "parameters": approval.parameters, "comment": comment},
        )
        return approval

    async def validate(
        self, actor: Principal, approval_id: uuid.UUID, *, action: str, parameters: dict[str, Any]
    ) -> ApprovalRequest:
        """Claim an approved request for exactly one execution of exactly this action and these parameters."""
        approval = await self.get(approval_id)
        reason = None
        if approval.status != ApprovalStatus.APPROVED.value:
            reason = f"approval is {approval.status}"
        elif approval.action != action or canonical(approval.parameters) != canonical(parameters):
            reason = "approval does not match the requested action and parameters"
        if reason is None:
            # Conditional update: of two concurrent executors only one can move approved -> executing.
            claimed = await self._session.execute(
                update(ApprovalRequest)
                .where(ApprovalRequest.id == approval.id, ApprovalRequest.status == ApprovalStatus.APPROVED.value)
                .values(status=ApprovalStatus.EXECUTING.value, executed_by=actor.display_name)
                .execution_options(synchronize_session=False)
            )
            if getattr(claimed, "rowcount", 0) != 1:
                reason = "approval was already used"
        if reason is not None:
            await self._audit.emit(
                "approval.validate",
                principal=actor,
                outcome=AuditOutcome.DENIED,
                resource_type="approval",
                resource_id=str(approval.id),
                details={"reason": reason, "action": action, "parameters": parameters},
            )
            raise ConflictError(f"Approval cannot be used: {reason}")
        await self._session.refresh(approval)
        self._incidents.repository.add_event(
            approval.incident_id,
            "remediation_started",
            actor.display_name,
            f"Executing approved action {action} {canonical(parameters)}",
            {"approval_id": str(approval.id)},
            occurred_at=self._clock(),
        )
        await self._audit.emit(
            "approval.validate",
            principal=actor,
            resource_type="approval",
            resource_id=str(approval.id),
            details={"action": action, "parameters": parameters},
        )
        return approval

    async def complete(
        self, actor: Principal, approval_id: uuid.UUID, *, success: bool, result: dict[str, Any]
    ) -> ApprovalRequest:
        approval = await self.get(approval_id)
        if approval.status != ApprovalStatus.EXECUTING.value or approval.executed_by != actor.display_name:
            raise ConflictError("Only the executor of a claimed approval can complete it")
        now = self._clock()
        approval.status = (ApprovalStatus.EXECUTED if success else ApprovalStatus.FAILED).value
        APPROVAL_OUTCOMES.labels(approval.action, approval.status).inc()
        approval.executed_at = now
        approval.execution_result = result
        self._incidents.repository.add_event(
            approval.incident_id,
            "remediation_executed" if success else "remediation_failed",
            actor.display_name,
            f"{approval.action} {'succeeded' if success else 'failed'}"
            + ("" if success else f": {str(result.get('error', ''))[:300]}"),
            {"approval_id": str(approval.id), "result": result},
            occurred_at=now,
        )
        self._pending.append(
            ApprovalExecuted(**_event_base(approval), executed_by=actor.display_name, success=success, result=result)
        )
        await self._audit.emit(
            "remediation.execute",
            principal=actor,
            outcome=AuditOutcome.SUCCESS if success else AuditOutcome.FAILURE,
            resource_type="approval",
            resource_id=str(approval.id),
            details={"action": approval.action, "parameters": approval.parameters, "result": result},
        )
        return approval

    # -- expiry ------------------------------------------------------------------------------------
    def _expire_if_due(self, approval: ApprovalRequest) -> bool:
        if approval.status in _OPEN and self._clock() >= approval.expires_at:
            approval.status = ApprovalStatus.EXPIRED.value
            APPROVAL_OUTCOMES.labels(approval.action, approval.status).inc()
            approval.decided_at, approval.decided_by = self._clock(), "system"
            # Announced like a decision, so a waiting agent run resumes and notifications go out.
            self._pending.append(ApprovalDecided(**_event_base(approval), decided_by="system", comment="expired"))
            self._incidents.repository.add_event(
                approval.incident_id,
                "approval_expired",
                "system",
                f"Approval for {approval.action} expired without being used",
                {"approval_id": str(approval.id)},
                occurred_at=self._clock(),
            )
            return True
        return False

    async def expire_due(self) -> int:
        """Expire every open approval past its deadline (run periodically by the sweeper)."""
        return await self._expire_due()

    async def _expire_due(self, incident_id: uuid.UUID | None = None) -> int:
        conditions = [ApprovalRequest.status.in_(_OPEN), ApprovalRequest.expires_at <= self._clock()]
        if incident_id is not None:
            conditions.append(ApprovalRequest.incident_id == incident_id)
        rows = (await self._session.execute(select(ApprovalRequest).where(*conditions))).scalars()
        return sum(self._expire_if_due(approval) for approval in rows)

    async def _open_for(self, incident_id: uuid.UUID) -> list[ApprovalRequest]:
        rows = await self._session.execute(
            select(ApprovalRequest).where(ApprovalRequest.incident_id == incident_id, ApprovalRequest.status.in_(_OPEN))
        )
        return list(rows.scalars())

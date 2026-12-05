"""Incident application services: signal handling (dedup/correlation), lifecycle API use cases, rules."""

from __future__ import annotations

import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from statistics import mean
from typing import Any

from prometheus_client import Counter as PromCounter
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agentops.common.audit import AuditEmitter
from agentops.common.db import Database, utcnow
from agentops.common.errors import DomainValidationError, NotFoundError
from agentops.common.events import EventBus
from agentops.common.logging import get_logger
from agentops.common.redis import DistributedLock
from agentops.common.security.principal import Principal
from agentops.contracts.events import (
    SEVERITY_RANK,
    ApprovalDecided,
    ApprovalStatus,
    IncidentCreated,
    IncidentResolved,
    IncidentStatus,
    IncidentStatusChanged,
    IncidentUpdated,
    RiskLevel,
    Severity,
)
from agentops.contracts.topics import APPROVALS_EVENTS, INCIDENTS_EVENTS
from agentops.incidents.domain import (
    ACTIVE_STATUSES,
    DEFAULT_RULES,
    Recovery,
    RuleDefinition,
    RuleKind,
    Signal,
    ensure_transition,
    higher_severity,
    incident_key,
    validate_params,
)
from agentops.incidents.models import ApprovalRequest, Incident, IncidentEvidence
from agentops.incidents.repository import IncidentFilter, IncidentRepository, RuleRepository, to_definition
from agentops.incidents.topology import TopologyProvider

logger = get_logger(__name__)
Clock = Callable[[], datetime]
DETECTOR = "detector"

IncidentPayload = IncidentCreated | IncidentUpdated | IncidentStatusChanged | IncidentResolved


def event_payload(
    incident: Incident,
    cls: type[IncidentPayload],
    previous: IncidentStatus | None = None,
    previous_severity: Severity | None = None,
) -> IncidentPayload:
    return cls(
        incident_id=incident.id,
        number=incident.number,
        title=incident.title,
        severity=Severity(incident.severity),
        status=IncidentStatus(incident.status),
        previous_status=previous,
        previous_severity=previous_severity,
        affected_services=list(incident.affected_services),
        rule_id=incident.rule_id,
        fingerprint=incident.fingerprint,
        created_at=incident.created_at,
        resolved_at=incident.resolved_at,
    )


async def publish(bus: EventBus, payloads: list[IncidentPayload]) -> None:
    for payload in payloads:
        await bus.publish(INCIDENTS_EVENTS, payload, key=str(payload.incident_id))


# ---------------------------------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------------------------------
class CachedRuleProvider:
    """Enabled rules for the detection engine, cached briefly (edits propagate within the TTL)."""

    def __init__(self, db: Database, *, ttl_seconds: float = 15.0) -> None:
        self._db = db
        self._ttl = ttl_seconds
        self._rules: list[RuleDefinition] = []
        self._loaded_at = 0.0

    def invalidate(self) -> None:
        self._loaded_at = 0.0

    async def enabled_rules(self) -> list[RuleDefinition]:
        if not self._loaded_at or time.monotonic() - self._loaded_at > self._ttl:
            async with self._db.session() as session:
                self._rules = [to_definition(r) for r in await RuleRepository(session).all() if r.enabled]
            self._loaded_at = time.monotonic()
        return self._rules


class RuleService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        audit: AuditEmitter | None = None,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self._repo = RuleRepository(session)
        self._audit = audit
        self._on_change = on_change

    async def ensure_defaults(self) -> int:
        created = 0
        for rule in DEFAULT_RULES:
            created += int(await self._repo.ensure(rule))
        return created

    async def list(self) -> list[RuleDefinition]:
        return [to_definition(r) for r in await self._repo.all()]

    async def get(self, rule_id: str) -> RuleDefinition:
        record = await self._repo.get(rule_id)
        if record is None:
            raise NotFoundError(f"Unknown rule {rule_id}")
        return to_definition(record)

    async def update(
        self,
        actor: Principal,
        rule_id: str,
        *,
        params: dict[str, Any] | None,
        severity: Severity | None,
        enabled: bool | None,
        cooldown_seconds: int | None,
    ) -> RuleDefinition:
        record = await self._repo.get(rule_id)
        if record is None:
            raise NotFoundError(f"Unknown rule {rule_id}")
        before = to_definition(record)
        if params is not None:
            record.params = validate_params(RuleKind(record.kind), {**record.params, **params})
        if severity is not None:
            record.severity = severity.value
        if enabled is not None:
            record.enabled = enabled
        if cooldown_seconds is not None:
            if not 10 <= cooldown_seconds <= 24 * 3600:
                raise DomainValidationError("cooldown_seconds must be between 10 and 86400")
            record.cooldown_seconds = cooldown_seconds
        record.updated_by = actor.display_name
        record.updated_at = utcnow()
        after = to_definition(record)
        if self._on_change:
            self._on_change()
        if self._audit:
            await self._audit.emit(
                "rule.update",
                principal=actor,
                resource_type="detection_rule",
                resource_id=rule_id,
                details={"before": _rule_state(before), "after": _rule_state(after)},
            )
        return after


def _rule_state(rule: RuleDefinition) -> dict[str, Any]:
    return {
        "params": rule.params,
        "severity": rule.severity.value,
        "enabled": rule.enabled,
        "cooldown_seconds": rule.cooldown_seconds,
    }


# ---------------------------------------------------------------------------------------------------
# Signals -> incidents
# ---------------------------------------------------------------------------------------------------
SIGNALS = PromCounter("agentops_incident_signals_total", "Detection signals by outcome", ["rule", "action"])
OPENED = PromCounter("agentops_incidents_opened_total", "Incidents opened", ["severity", "source"])
STATUS_CHANGES = PromCounter("agentops_incident_status_changes_total", "Incident status transitions", ["status"])


def _initialize_metrics() -> None:
    for severity in Severity:
        for source in ("detection", "manual"):
            OPENED.labels(severity.value, source)
    for status in IncidentStatus:
        STATUS_CHANGES.labels(status.value)
    for rule in DEFAULT_RULES:
        for action in SignalAction:
            SIGNALS.labels(rule.id, action.value)


class SignalAction(StrEnum):
    CREATED = "created"
    DEDUPLICATED = "deduplicated"
    CORRELATED = "correlated"
    #: Residual breach of a just-resolved incident (see ``IncidentManager`` settling): no new incident.
    SETTLING = "settling"


# Known label combinations start at 0, so increase()/rate() also count the first event after a restart.
_initialize_metrics()

#: Rules computed over a sliding rate window: they keep breaching for up to one window after the cause is fixed,
#: typically on the callers of the repaired service.
SETTLING_KINDS = frozenset({RuleKind.ERROR_RATE, RuleKind.LATENCY})


@dataclass(frozen=True, slots=True)
class SignalOutcome:
    action: SignalAction
    incident_id: uuid.UUID
    number: int


class IncidentManager:
    """Applies detection signals: create, deduplicate (same fingerprint) or correlate (related service)."""

    def __init__(
        self,
        *,
        db: Database,
        redis: Redis,
        bus: EventBus,
        topology: TopologyProvider,
        correlation_window_seconds: int = 600,
        settle_seconds: int = 120,
        max_evidence_per_incident: int = 100,
        clock: Clock = utcnow,
    ) -> None:
        self._db = db
        self._redis = redis
        self._bus = bus
        self._topology = topology
        self._window = timedelta(seconds=correlation_window_seconds)
        self._settle = timedelta(seconds=settle_seconds)
        self._max_evidence = max_evidence_per_incident
        self._clock = clock

    async def handle_signal(self, signal: Signal) -> SignalOutcome:
        related = await self._topology.related(signal.service)
        # Signals are rare (rate-limited by rule cooldowns), so one global lock keeps correlation exact.
        async with DistributedLock(self._redis, "incident-signals", ttl_ms=30_000).hold(timeout=30):
            for attempt in range(2):
                try:
                    async with self._db.session() as session:
                        outcome, payloads = await self._apply(IncidentRepository(session), signal, related)
                    break
                except IntegrityError:
                    # Another detector created it first (partial unique index): retry as a duplicate.
                    if attempt == 1:
                        raise
        await publish(self._bus, payloads)
        SIGNALS.labels(signal.rule.id, outcome.action.value).inc()
        if outcome.action == SignalAction.CREATED:
            OPENED.labels(signal.severity.value, "detection").inc()
        logger.info(
            "signal_applied",
            action=outcome.action.value,
            incident=incident_key(outcome.number),
            rule=signal.rule.id,
            service=signal.service,
        )
        return outcome

    async def _apply(
        self, repo: IncidentRepository, signal: Signal, related: set[str]
    ) -> tuple[SignalOutcome, list[IncidentPayload]]:
        now = self._clock()
        active = await repo.active()

        same = next(
            (
                i
                for i in active
                if signal.fingerprint == i.fingerprint or signal.fingerprint in (i.related_fingerprints or [])
            ),
            None,
        )
        if same is not None:
            payloads = await self._attach(repo, same, signal, now, correlated=False)
            return SignalOutcome(SignalAction.DEDUPLICATED, same.id, same.number), payloads

        recent = [i for i in active if i.last_occurrence_at >= now - self._window]
        target = next((i for i in recent if signal.service in i.affected_services), None)
        if target is None and related:
            target = next((i for i in recent if related & set(i.affected_services)), None)
        if target is not None:
            payloads = await self._attach(repo, target, signal, now, correlated=True)
            return SignalOutcome(SignalAction.CORRELATED, target.id, target.number), payloads

        settled = await self._settling(repo, signal, related, now)
        if settled is not None:
            return SignalOutcome(SignalAction.SETTLING, settled.id, settled.number), []

        incident = await repo.add(
            Incident(
                number=await repo.next_number(),
                title=signal.title,
                description=signal.description,
                severity=signal.severity.value,
                status=IncidentStatus.OPEN.value,
                source="detection",
                rule_id=signal.rule.id,
                fingerprint=signal.fingerprint,
                related_fingerprints=[],
                affected_services=[signal.service],
                occurrence_count=1,
                first_signal_at=signal.first_observed_at,
                created_at=now,
                last_occurrence_at=now,
                created_by=DETECTOR,
            )
        )
        repo.add_event(
            incident.id,
            "created",
            DETECTOR,
            f"Incident detected by rule {signal.rule.id}: {signal.description}",
            {
                "rule_id": signal.rule.id,
                "fingerprint": signal.fingerprint,
                "first_observed_at": signal.first_observed_at.isoformat(),
            },
            occurred_at=now,
        )
        await self._store_evidence(repo, incident, signal)
        return SignalOutcome(SignalAction.CREATED, incident.id, incident.number), [
            event_payload(incident, IncidentCreated)
        ]

    async def _settling(
        self, repo: IncidentRepository, signal: Signal, related: set[str], now: datetime
    ) -> Incident | None:
        """A just-resolved incident this breach belongs to, if it is only an after-effect of that incident.

        Only for windowed rules (error rate, latency) on the incident's services or their neighbours, and only during
        the settling period after the resolution. Two after-effects qualify:

        * the tail of the rate window: the breach started before the incident was resolved;
        * the expected impact of the fix: the incident was resolved by an executed action (a restart fails or slows
          the requests in flight), and the breach started after it.

        The rule is re-armed while settling, so a breach that is still there when the period ends opens an incident:
        a real problem is delayed by at most the settling period, never hidden. After a resolution without an executed
        action (a person fixed it) a breach that starts afterwards opens an incident right away.
        """
        if signal.rule.kind not in SETTLING_KINDS or self._settle.total_seconds() <= 0:
            return None
        for incident in await repo.resolved_since(now - self._settle):
            services = set(incident.affected_services)
            if incident.resolved_at is None or not (signal.service in services or related & services):
                continue
            if signal.first_observed_at <= incident.resolved_at or await repo.remediated(incident.id):
                return incident
        return None

    async def _attach(
        self, repo: IncidentRepository, incident: Incident, signal: Signal, now: datetime, *, correlated: bool
    ) -> list[IncidentPayload]:
        incident.occurrence_count += 1
        incident.last_occurrence_at = now
        changes: dict[str, Any] = {
            "rule_id": signal.rule.id,
            "fingerprint": signal.fingerprint,
            "service": signal.service,
        }
        if correlated:
            if signal.fingerprint not in incident.related_fingerprints:
                incident.related_fingerprints = [*incident.related_fingerprints, signal.fingerprint]
            if signal.service not in incident.affected_services:
                incident.affected_services = [*incident.affected_services, signal.service]
                changes["service_added"] = True
            repo.add_event(
                incident.id,
                "signal_correlated",
                DETECTOR,
                f"Related signal correlated: {signal.title}",
                changes,
                occurred_at=now,
            )
        else:
            repo.add_event(
                incident.id,
                "signal_repeated",
                DETECTOR,
                f"Signal repeated ({incident.occurrence_count} occurrences): {signal.description}",
                changes,
                occurred_at=now,
            )
        current = Severity(incident.severity)
        escalated = higher_severity(current, signal.severity)
        if escalated != current:
            incident.severity = escalated.value
            repo.add_event(
                incident.id,
                "severity_changed",
                DETECTOR,
                f"Severity escalated from {current.value} to {escalated.value}",
                {"from": current.value, "to": escalated.value, "rule_id": signal.rule.id},
                occurred_at=now,
            )
        await self._store_evidence(repo, incident, signal)
        return [event_payload(incident, IncidentUpdated, previous_severity=current if escalated != current else None)]

    async def _store_evidence(self, repo: IncidentRepository, incident: Incident, signal: Signal) -> None:
        room = self._max_evidence - await repo.evidence_count(incident.id)
        # Related signals often cite the same log lines; each stored record is attached once.
        seen = await repo.evidence_refs(incident.id)
        fresh = []
        for item in signal.evidence:
            key = (item.kind, str(item.ref_id)) if item.ref_id is not None else None
            if key is not None:
                if key in seen:
                    continue
                seen.add(key)
            fresh.append(item)
        for item in fresh[: max(0, room)]:
            repo.add_evidence(
                IncidentEvidence(
                    incident_id=incident.id,
                    kind=item.kind,
                    ref_id=item.ref_id,
                    service=item.service,
                    observed_at=item.observed_at,
                    summary=item.summary,
                    data=item.data,
                )
            )

    async def handle_recovery(self, recovery: Recovery) -> bool:
        """Record that a breaching condition cleared (input for verification and MTTR analysis)."""
        async with self._db.session() as session:
            repo = IncidentRepository(session)
            incident = next(
                (
                    i
                    for i in await repo.active()
                    if recovery.fingerprint == i.fingerprint or recovery.fingerprint in (i.related_fingerprints or [])
                ),
                None,
            )
            if incident is None:
                return False
            repo.add_event(
                incident.id,
                "condition_cleared",
                DETECTOR,
                f"Condition {recovery.rule_id} on {recovery.service} returned to normal",
                {"rule_id": recovery.rule_id, "service": recovery.service},
                occurred_at=recovery.observed_at,
            )
            return True


# ---------------------------------------------------------------------------------------------------
# API use cases
# ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class IncidentStats:
    window_hours: int
    active_total: int
    active_by_severity: dict[str, int]
    active_by_status: dict[str, int]
    created_in_window: int
    resolved_in_window: int
    mttd_seconds: float | None
    mttr_seconds: float | None
    top_services: list[dict[str, Any]]


class IncidentService:
    def __init__(self, session: AsyncSession, *, bus: EventBus, audit: AuditEmitter, clock: Clock = utcnow) -> None:
        self._repo = IncidentRepository(session)
        self._bus = bus
        self._audit = audit
        self._clock = clock
        self._pending: list[IncidentPayload] = []
        self._approval_events: list[ApprovalDecided] = []

    @property
    def repository(self) -> IncidentRepository:
        return self._repo

    async def flush_events(self) -> None:
        """Publish events collected during the request (call after the transaction commits)."""
        payloads, self._pending = self._pending, []
        await publish(self._bus, payloads)
        approvals, self._approval_events = self._approval_events, []
        for event in approvals:
            await self._bus.publish(APPROVALS_EVENTS, event, key=str(event.incident_id))

    async def resolve(self, reference: str) -> Incident:
        incident: Incident | None
        key = reference.upper().removeprefix("INC-")
        if key.isdigit():
            incident = await self._repo.get_by_number(int(key))
        else:
            try:
                incident = await self._repo.get(uuid.UUID(reference))
            except ValueError:
                incident = None
        if incident is None:
            raise NotFoundError(f"Incident {reference} not found")
        return incident

    async def search(self, filters: IncidentFilter, *, limit: int, offset: int) -> tuple[list[Incident], int]:
        return await self._repo.search(filters, limit=limit, offset=offset)

    async def create_manual(
        self, actor: Principal, *, title: str, description: str, severity: Severity, services: list[str]
    ) -> Incident:
        now = self._clock()
        OPENED.labels(severity.value, "manual").inc()
        incident = await self._repo.add(
            Incident(
                number=await self._repo.next_number(),
                title=title,
                description=description,
                severity=severity.value,
                status=IncidentStatus.OPEN.value,
                source="manual",
                affected_services=sorted(set(services)),
                related_fingerprints=[],
                occurrence_count=1,
                created_at=now,
                last_occurrence_at=now,
                created_by=actor.display_name,
            )
        )
        self._repo.add_event(
            incident.id,
            "created",
            actor.display_name,
            f"Incident reported manually: {title}",
            occurred_at=now,
        )
        self._pending.append(event_payload(incident, IncidentCreated))
        await self._audit.emit(
            "incident.create",
            principal=actor,
            resource_type="incident",
            resource_id=str(incident.id),
            details={"title": title, "severity": severity.value},
        )
        return incident

    async def update(
        self,
        actor: Principal,
        reference: str,
        *,
        status: IncidentStatus | None,
        severity: Severity | None,
        resolution_summary: str | None,
        comment: str | None,
    ) -> Incident:
        incident = await self.resolve(reference)
        now = self._clock()
        changed = False
        previous_severity: Severity | None = None
        if severity is not None and severity.value != incident.severity:
            previous_severity = Severity(incident.severity)
            self._repo.add_event(
                incident.id,
                "severity_changed",
                actor.display_name,
                f"Severity changed from {incident.severity} to {severity.value}",
                {"from": incident.severity, "to": severity.value},
                occurred_at=now,
            )
            incident.severity = severity.value
            changed = True
        if resolution_summary is not None:
            incident.resolution_summary = resolution_summary
            changed = True
        if status is not None:
            previous = IncidentStatus(incident.status)
            ensure_transition(previous, status)
            incident.status = status.value
            STATUS_CHANGES.labels(status.value).inc()
            if status == IncidentStatus.RESOLVED:
                incident.resolved_at = now
            message = f"Status changed from {previous.value} to {status.value}" + (f": {comment}" if comment else "")
            self._repo.add_event(
                incident.id,
                "status_changed",
                actor.display_name,
                message,
                {"from": previous.value, "to": status.value},
                occurred_at=now,
            )
            cls = IncidentResolved if status == IncidentStatus.RESOLVED else IncidentStatusChanged
            self._pending.append(event_payload(incident, cls, previous))
            if status == IncidentStatus.RESOLVED:
                await self._close_open_approvals(incident, now)
            await self._audit.emit(
                "incident.status_change",
                principal=actor,
                resource_type="incident",
                resource_id=str(incident.id),
                details={"from": previous.value, "to": status.value},
            )
        elif comment:
            self._repo.add_event(incident.id, "comment", actor.display_name, comment, occurred_at=now)
        if changed and status is None:
            self._pending.append(event_payload(incident, IncidentUpdated, previous_severity=previous_severity))
        incident.updated_at = now
        if status == IncidentStatus.RESOLVED:
            # FR-RPT: every resolution produces a report version from the stored facts.
            from agentops.incidents.reports import ReportService  # local import: reports builds on this module

            await ReportService(self._repo.session, bus=self._bus, audit=self._audit, clock=self._clock).generate(
                actor, str(incident.id)
            )
        return incident

    async def _close_open_approvals(self, incident: Incident, now: datetime) -> None:
        """A resolved incident needs no remediation: open approvals are rejected so nobody can still execute them."""
        rows = await self._repo.session.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.incident_id == incident.id,
                ApprovalRequest.status.in_((ApprovalStatus.PENDING.value, ApprovalStatus.APPROVED.value)),
            )
        )
        for approval in rows.scalars():
            approval.status = ApprovalStatus.REJECTED.value
            approval.decided_at, approval.decided_by = now, "system"
            approval.decision_comment = "Incident resolved before the action was executed"
            self._repo.add_event(
                incident.id,
                "approval_cancelled",
                "system",
                f"Open approval for {approval.action} cancelled: incident resolved",
                {"approval_id": str(approval.id)},
                occurred_at=now,
            )
            self._approval_events.append(
                ApprovalDecided(
                    approval_id=approval.id,
                    incident_id=incident.id,
                    agent_run_id=approval.agent_run_id,
                    action=approval.action,
                    parameters=approval.parameters,
                    risk_level=RiskLevel(approval.risk_level),
                    status=ApprovalStatus.REJECTED,
                    decided_by="system",
                    comment=approval.decision_comment,
                )
            )

    async def attach_analysis(
        self,
        actor: Principal,
        reference: str,
        *,
        ai_analysis: dict[str, Any],
        suggested_remediation: dict[str, Any] | None,
        summary: str,
    ) -> Incident:
        """Store the agent's root cause analysis and remediation proposal on the incident."""
        incident = await self.resolve(reference)
        incident.ai_analysis = ai_analysis
        incident.suggested_remediation = suggested_remediation
        incident.updated_at = self._clock()
        actions = (suggested_remediation or {}).get("actions", [])
        self._repo.add_event(
            incident.id,
            "analysis_ready",
            actor.display_name,
            summary,
            {
                "confidence": ai_analysis.get("confidence"),
                "run_id": ai_analysis.get("run_id"),
                "actions": [a.get("action") for a in actions],
            },
            occurred_at=self._clock(),
        )
        self._pending.append(event_payload(incident, IncidentUpdated))
        return incident

    async def comment(self, actor: Principal, reference: str, message: str) -> None:
        incident = await self.resolve(reference)
        self._repo.add_event(incident.id, "comment", actor.display_name, message, occurred_at=self._clock())

    async def timeline(self, reference: str) -> list[Any]:
        incident = await self.resolve(reference)
        return await self._repo.timeline(incident.id)

    async def evidence(self, reference: str, kind: str | None) -> list[IncidentEvidence]:
        incident = await self.resolve(reference)
        return await self._repo.evidence(incident.id, kind=kind)

    async def stats(self, window_hours: int) -> IncidentStats:
        now = self._clock()
        since = now - timedelta(hours=window_hours)
        active = await self._repo.active()
        recent = await self._repo.created_or_resolved_since(since)
        created = [i for i in recent if i.created_at >= since]
        resolved = [i for i in recent if i.resolved_at is not None and i.resolved_at >= since]
        detect = [(i.created_at - i.first_signal_at).total_seconds() for i in created if i.first_signal_at]
        repair = [(i.resolved_at - i.created_at).total_seconds() for i in resolved if i.resolved_at]
        services = Counter(s for i in created for s in i.affected_services)
        severity_order = sorted(Severity, key=lambda s: -SEVERITY_RANK[s])
        return IncidentStats(
            window_hours=window_hours,
            active_total=len(active),
            active_by_severity={s.value: sum(1 for i in active if i.severity == s.value) for s in severity_order},
            active_by_status={
                s.value: sum(1 for i in active if i.status == s.value) for s in IncidentStatus if s in ACTIVE_STATUSES
            },
            created_in_window=len(created),
            resolved_in_window=len(resolved),
            mttd_seconds=round(mean(detect), 1) if detect else None,
            mttr_seconds=round(mean(repair), 1) if repair else None,
            top_services=[{"service": s, "incidents": n} for s, n in services.most_common(5)],
        )

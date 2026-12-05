"""Incident persistence."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, Text, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentops.common.db import utcnow
from agentops.contracts.events import ApprovalStatus, IncidentStatus, Severity
from agentops.incidents.domain import ACTIVE_STATUSES, RuleDefinition, RuleKind, param_defaults
from agentops.incidents.models import (
    INCIDENT_NUMBER_SEQUENCE,
    ApprovalRequest,
    DetectionRuleRecord,
    Incident,
    IncidentEvent,
    IncidentEvidence,
)

_ACTIVE_VALUES = [s.value for s in ACTIVE_STATUSES]


@dataclass(frozen=True, slots=True)
class IncidentFilter:
    statuses: list[str] = field(default_factory=list)
    severities: list[str] = field(default_factory=list)
    service: str | None = None
    q: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    active_only: bool = False
    #: "created" (newest first, the default) or "resolved" (most recently resolved first).
    sort: str = "created"


class IncidentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self._last_event_at: dict[uuid.UUID, datetime] = {}

    async def next_number(self) -> int:
        if self.session.get_bind().dialect.name == "postgresql":
            return int(await self.session.scalar(INCIDENT_NUMBER_SEQUENCE.next_value()))
        current = await self.session.scalar(select(func.max(Incident.number)))
        return int(current or 0) + 1

    async def get(self, incident_id: uuid.UUID) -> Incident | None:
        return await self.session.get(Incident, incident_id)

    async def get_by_number(self, number: int) -> Incident | None:
        result = await self.session.execute(select(Incident).where(Incident.number == number))
        return result.scalar_one_or_none()

    async def active(self) -> list[Incident]:
        result = await self.session.execute(
            select(Incident).where(Incident.status.in_(_ACTIVE_VALUES)).order_by(Incident.created_at)
        )
        return list(result.scalars())

    async def add(self, incident: Incident) -> Incident:
        self.session.add(incident)
        await self.session.flush()
        return incident

    def add_event(
        self,
        incident_id: uuid.UUID,
        type_: str,
        actor: str,
        message: str,
        data: dict[str, object] | None = None,
        occurred_at: datetime | None = None,
    ) -> IncidentEvent:
        """Append a timeline event. Events written in one unit of work keep their insertion order."""
        at = occurred_at or utcnow()
        previous = self._last_event_at.get(incident_id)
        if previous is not None and at <= previous:
            at = previous + timedelta(microseconds=1)
        self._last_event_at[incident_id] = at
        event = IncidentEvent(
            incident_id=incident_id, type=type_, actor=actor, message=message, data=data or {}, occurred_at=at
        )
        self.session.add(event)
        return event

    def add_evidence(self, evidence: IncidentEvidence) -> None:
        self.session.add(evidence)

    async def evidence_count(self, incident_id: uuid.UUID) -> int:
        stmt = select(func.count()).select_from(IncidentEvidence).where(IncidentEvidence.incident_id == incident_id)
        return int(await self.session.scalar(stmt) or 0)

    async def evidence_refs(self, incident_id: uuid.UUID) -> set[tuple[str, str]]:
        """(kind, ref_id) of the evidence already attached, for items that point at a stored record."""
        stmt = select(IncidentEvidence.kind, IncidentEvidence.ref_id).where(
            IncidentEvidence.incident_id == incident_id, IncidentEvidence.ref_id.is_not(None)
        )
        return {(kind, str(ref)) for kind, ref in (await self.session.execute(stmt)).all()}

    def _conditions(self, f: IncidentFilter) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = []
        if f.active_only:
            conditions.append(Incident.status.in_(_ACTIVE_VALUES))
        if f.statuses:
            conditions.append(Incident.status.in_(f.statuses))
        if f.severities:
            conditions.append(Incident.severity.in_(f.severities))
        if f.q:
            pattern = f"%{f.q}%"
            conditions.append(or_(Incident.title.ilike(pattern), Incident.description.ilike(pattern)))
        if f.service:
            # JSON containment differs per dialect; a textual match on the serialized list is portable.
            conditions.append(func.cast(Incident.affected_services, type_=Text()).like(f'%"{f.service}"%'))
        if f.start:
            conditions.append(Incident.created_at >= f.start)
        if f.end:
            conditions.append(Incident.created_at <= f.end)
        return conditions

    async def search(self, f: IncidentFilter, *, limit: int, offset: int) -> tuple[list[Incident], int]:
        conditions = self._conditions(f)
        total = int(await self.session.scalar(select(func.count()).select_from(Incident).where(*conditions)) or 0)
        order = (
            (Incident.resolved_at.desc().nulls_last(), Incident.created_at.desc())
            if f.sort == "resolved"
            else (Incident.created_at.desc(),)
        )
        stmt = select(Incident).where(*conditions).order_by(*order).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).scalars()), total

    async def remediated(self, incident_id: uuid.UUID) -> bool:
        """Whether an approved action was executed successfully for the incident."""
        stmt = (
            select(ApprovalRequest.id)
            .where(ApprovalRequest.incident_id == incident_id, ApprovalRequest.status == ApprovalStatus.EXECUTED.value)
            .limit(1)
        )
        return (await self.session.scalar(stmt)) is not None

    async def resolved_since(self, since: datetime) -> list[Incident]:
        stmt = (
            select(Incident)
            .where(Incident.status == IncidentStatus.RESOLVED.value, Incident.resolved_at >= since)
            .order_by(Incident.resolved_at.desc())
            .limit(50)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def created_or_resolved_since(self, since: datetime) -> list[Incident]:
        stmt = select(Incident).where(or_(Incident.created_at >= since, Incident.resolved_at >= since)).limit(5000)
        return list((await self.session.execute(stmt)).scalars())

    async def timeline(self, incident_id: uuid.UUID) -> list[IncidentEvent]:
        stmt = (
            select(IncidentEvent)
            .where(IncidentEvent.incident_id == incident_id)
            .order_by(IncidentEvent.occurred_at, IncidentEvent.id)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def evidence(self, incident_id: uuid.UUID, *, kind: str | None = None) -> list[IncidentEvidence]:
        stmt = select(IncidentEvidence).where(IncidentEvidence.incident_id == incident_id)
        if kind:
            stmt = stmt.where(IncidentEvidence.kind == kind)
        return list((await self.session.execute(stmt.order_by(IncidentEvidence.observed_at))).scalars())


class RuleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def all(self) -> list[DetectionRuleRecord]:
        result = await self.session.execute(select(DetectionRuleRecord).order_by(DetectionRuleRecord.id))
        return list(result.scalars())

    async def get(self, rule_id: str) -> DetectionRuleRecord | None:
        return await self.session.get(DetectionRuleRecord, rule_id)

    async def ensure(self, rule: RuleDefinition) -> bool:
        if await self.session.get(DetectionRuleRecord, rule.id) is not None:
            return False
        self.session.add(
            DetectionRuleRecord(
                id=rule.id,
                name=rule.name,
                kind=rule.kind.value,
                description=rule.description,
                params=dict(rule.params),
                severity=rule.severity.value,
                enabled=rule.enabled,
                cooldown_seconds=rule.cooldown_seconds,
            )
        )
        return True


def to_definition(record: DetectionRuleRecord) -> RuleDefinition:
    return RuleDefinition(
        id=record.id,
        name=record.name,
        kind=RuleKind(record.kind),
        params={**param_defaults(RuleKind(record.kind)), **record.params},
        severity=Severity(record.severity),
        enabled=record.enabled,
        cooldown_seconds=record.cooldown_seconds,
        description=record.description,
    )


def is_active(status: str) -> bool:
    return IncidentStatus(status) in ACTIVE_STATUSES

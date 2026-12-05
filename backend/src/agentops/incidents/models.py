"""Incident storage (schema ``incidents``)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, Integer, Sequence, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from agentops.common.db import Base, JSONType, utcnow

#: Human-readable incident numbers (INC-0042). PostgreSQL only; SQLite falls back to max()+1.
INCIDENT_NUMBER_SEQUENCE = Sequence("incident_number_seq", schema="incidents", metadata=Base.metadata)

_ACTIVE = "status <> 'RESOLVED'"


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        # At most one unresolved incident per fingerprint, even with concurrent detectors.
        Index(
            "uq_incidents_active_fingerprint",
            "fingerprint",
            unique=True,
            postgresql_where=text(_ACTIVE),
            sqlite_where=text(_ACTIVE),
        ),
        Index("ix_incidents_status", "status"),
        Index("ix_incidents_created_at", "created_at"),
        {"schema": "incidents"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    number: Mapped[int] = mapped_column(Integer, unique=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(30))
    source: Mapped[str] = mapped_column(String(20), default="detection")
    rule_id: Mapped[str | None] = mapped_column(String(100), default=None)
    fingerprint: Mapped[str | None] = mapped_column(String(300), default=None)
    related_fingerprints: Mapped[list[str]] = mapped_column(JSONType, default=list)
    affected_services: Mapped[list[str]] = mapped_column(JSONType, default=list)
    occurrence_count: Mapped[int] = mapped_column(default=1)
    first_signal_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    last_occurrence_at: Mapped[datetime] = mapped_column(default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)
    created_by: Mapped[str | None] = mapped_column(String(320), default=None)
    ai_analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONType, default=None)
    suggested_remediation: Mapped[dict[str, Any] | None] = mapped_column(JSONType, default=None)
    resolution_summary: Mapped[str | None] = mapped_column(Text, default=None)


class IncidentEvent(Base):
    __tablename__ = "incident_events"
    __table_args__ = (
        Index("ix_incident_events_incident", "incident_id", "occurred_at"),
        {"schema": "incidents"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.incidents.id", ondelete="CASCADE"))
    occurred_at: Mapped[datetime] = mapped_column(default=utcnow)
    type: Mapped[str] = mapped_column(String(50))
    actor: Mapped[str] = mapped_column(String(320))
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


class IncidentEvidence(Base):
    __tablename__ = "incident_evidence"
    __table_args__ = (
        Index("ix_incident_evidence_incident", "incident_id", "observed_at"),
        {"schema": "incidents"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.incidents.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    ref_id: Mapped[str | None] = mapped_column(String(100), default=None)
    service: Mapped[str] = mapped_column(String(100))
    observed_at: Mapped[datetime]
    summary: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class DetectionRuleRecord(Base):
    __tablename__ = "detection_rules"
    __table_args__ = {"schema": "incidents"}

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(50))
    description: Mapped[str] = mapped_column(Text, default="")
    params: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    severity: Mapped[str] = mapped_column(String(20))
    enabled: Mapped[bool] = mapped_column(default=True)
    cooldown_seconds: Mapped[int] = mapped_column(default=120)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(320), default=None)


class ApprovalRequest(Base):
    """A state-changing action waiting for (or holding) a human decision. Single use once approved."""

    __tablename__ = "approval_requests"
    __table_args__ = (
        Index("ix_approval_requests_incident", "incident_id", "requested_at"),
        Index("ix_approval_requests_status", "status"),
        {"schema": "incidents"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.incidents.id", ondelete="CASCADE"))
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    action: Mapped[str] = mapped_column(String(100))
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    reasoning: Mapped[str] = mapped_column(Text)
    expected_impact: Mapped[str] = mapped_column(Text)
    risk_level: Mapped[str] = mapped_column(String(10))
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    #: ``{language: {"reasoning": ..., "expected_impact": ...}}`` written by the agent; English stays canonical.
    translations: Mapped[dict[str, dict[str, str]]] = mapped_column(JSONType, default=dict, server_default="{}")
    status: Mapped[str] = mapped_column(String(20))
    requested_by: Mapped[str] = mapped_column(String(320))
    requested_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decided_by: Mapped[str | None] = mapped_column(String(320), default=None)
    decision_comment: Mapped[str | None] = mapped_column(Text, default=None)
    executed_at: Mapped[datetime | None] = mapped_column(default=None)
    executed_by: Mapped[str | None] = mapped_column(String(320), default=None)
    execution_result: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


class IncidentReport(Base):
    """A versioned incident report composed from stored facts (incident, timeline, evidence, analysis)."""

    __tablename__ = "incident_reports"
    __table_args__ = (
        UniqueConstraint("incident_id", "version", name="uq_incident_reports_incident_version"),
        {"schema": "incidents"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.incidents.id", ondelete="CASCADE"))
    version: Mapped[int]
    content_markdown: Mapped[str] = mapped_column(Text)
    structured: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    generated_at: Mapped[datetime] = mapped_column(default=utcnow)
    generated_by: Mapped[str] = mapped_column(String(320))

"""HTTP API: incidents, timeline, evidence, statistics and detection rules."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, computed_field

from agentops.common.security.principal import Principal, require_permissions
from agentops.common.security.rbac import Permission
from agentops.contracts.events import ApprovalStatus, IncidentStatus, RiskLevel, Severity
from agentops.incidents import report_tr
from agentops.incidents.approvals import ApprovalService
from agentops.incidents.domain import RuleDefinition, incident_key
from agentops.incidents.reports import ReportService, render_markdown_view, render_pdf, render_pdf_view
from agentops.incidents.repository import IncidentFilter
from agentops.incidents.service import IncidentService, RuleService
from agentops.llm.languages import LANGUAGE_NAMES

incidents_router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])
rules_router = APIRouter(prefix="/api/v1/rules", tags=["detection rules"])

ReadIncidents = Depends(require_permissions(Permission.INCIDENTS_READ))
WriteIncidents = Depends(require_permissions(Permission.INCIDENTS_WRITE))


async def incident_service(request: Request) -> AsyncIterator[IncidentService]:
    container = request.app.state.container
    async with container.db.session() as session:
        service = IncidentService(session, bus=container.bus, audit=container.audit)
        yield service
    await service.flush_events()  # only after the transaction committed


ServiceDep = Annotated[IncidentService, Depends(incident_service)]


async def rule_service(request: Request) -> AsyncIterator[RuleService]:
    container = request.app.state.container
    async with container.db.session() as session:
        yield RuleService(session, audit=container.audit, on_change=container.rules.invalidate)


# -- schemas -----------------------------------------------------------------------------------------
class IncidentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    number: int
    title: str
    description: str
    severity: Severity
    status: IncidentStatus
    source: str
    rule_id: str | None
    fingerprint: str | None
    related_fingerprints: list[str]
    affected_services: list[str]
    occurrence_count: int
    first_signal_at: datetime | None
    created_at: datetime
    updated_at: datetime
    last_occurrence_at: datetime
    resolved_at: datetime | None
    created_by: str | None
    ai_analysis: dict[str, Any] | None
    suggested_remediation: dict[str, Any] | None
    resolution_summary: str | None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def key(self) -> str:
        return incident_key(self.number)


class IncidentPage(BaseModel):
    items: list[IncidentOut]
    total: int
    limit: int
    offset: int


class IncidentCreate(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    description: str = Field(default="", max_length=10_000)
    severity: Severity = Severity.MEDIUM
    affected_services: list[str] = Field(default_factory=list, max_length=50)


class IncidentPatch(BaseModel):
    status: IncidentStatus | None = None
    severity: Severity | None = None
    resolution_summary: str | None = Field(default=None, max_length=10_000)
    comment: str | None = Field(default=None, max_length=5_000)


class AnalysisIn(BaseModel):
    ai_analysis: dict[str, Any]
    suggested_remediation: dict[str, Any] | None = None
    summary: str = Field(min_length=3, max_length=500)


class CommentIn(BaseModel):
    message: str = Field(min_length=1, max_length=5_000)


class TimelineEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    occurred_at: datetime
    type: str
    actor: str
    message: str
    data: dict[str, Any]


class EvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    ref_id: str | None
    service: str
    observed_at: datetime
    summary: str
    data: dict[str, Any]


class StatsOut(BaseModel):
    window_hours: int
    active_total: int
    active_by_severity: dict[str, int]
    active_by_status: dict[str, int]
    created_in_window: int
    resolved_in_window: int
    mttd_seconds: float | None
    mttr_seconds: float | None
    top_services: list[dict[str, Any]]


class RuleOut(BaseModel):
    id: str
    name: str
    kind: str
    description: str
    params: dict[str, Any]
    severity: Severity
    enabled: bool
    cooldown_seconds: int

    @classmethod
    def of(cls, rule: RuleDefinition) -> RuleOut:
        return cls(
            id=rule.id,
            name=rule.name,
            kind=rule.kind.value,
            description=rule.description,
            params=rule.params,
            severity=rule.severity,
            enabled=rule.enabled,
            cooldown_seconds=rule.cooldown_seconds,
        )


class RuleUpdate(BaseModel):
    params: dict[str, float | int] | None = None
    severity: Severity | None = None
    enabled: bool | None = None
    cooldown_seconds: int | None = None


# -- incidents ---------------------------------------------------------------------------------------
@incidents_router.get("", response_model=IncidentPage, summary="Search incidents (newest first)")
async def list_incidents(
    service: ServiceDep,
    status_: list[IncidentStatus] = Query(default_factory=list, alias="status"),
    severity: list[Severity] = Query(default_factory=list),
    affected_service: str | None = Query(None, alias="service", max_length=100),
    q: str | None = Query(None, max_length=200),
    active: bool = False,
    start: datetime | None = None,
    end: datetime | None = None,
    sort: Literal["created", "resolved"] = Query(
        "created", description="Newest first, or most recently resolved first"
    ),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: Principal = ReadIncidents,
) -> IncidentPage:
    filters = IncidentFilter(
        statuses=[s.value for s in status_],
        severities=[s.value for s in severity],
        service=affected_service,
        q=q,
        start=start,
        end=end,
        active_only=active,
        sort=sort,
    )
    items, total = await service.search(filters, limit=limit, offset=offset)
    return IncidentPage(items=[IncidentOut.model_validate(i) for i in items], total=total, limit=limit, offset=offset)


@incidents_router.post(
    "", response_model=IncidentOut, status_code=status.HTTP_201_CREATED, summary="Report an incident manually"
)
async def create_incident(body: IncidentCreate, service: ServiceDep, actor: Principal = WriteIncidents) -> IncidentOut:
    incident = await service.create_manual(
        actor,
        title=body.title,
        description=body.description,
        severity=body.severity,
        services=body.affected_services,
    )
    return IncidentOut.model_validate(incident)


@incidents_router.get("/stats", response_model=StatsOut, summary="Active incidents, MTTD and MTTR")
async def incident_stats(
    service: ServiceDep, window_hours: int = Query(24, ge=1, le=24 * 90), _: Principal = ReadIncidents
) -> StatsOut:
    return StatsOut(**asdict(await service.stats(window_hours)))


@incidents_router.get("/{reference}", response_model=IncidentOut, summary="Incident by UUID, number or INC-key")
async def get_incident(reference: str, service: ServiceDep, _: Principal = ReadIncidents) -> IncidentOut:
    return IncidentOut.model_validate(await service.resolve(reference))


@incidents_router.patch(
    "/{reference}",
    response_model=IncidentOut,
    summary="Change status (validated state machine), severity or resolution summary",
)
async def update_incident(
    reference: str, body: IncidentPatch, service: ServiceDep, actor: Principal = WriteIncidents
) -> IncidentOut:
    incident = await service.update(
        actor,
        reference,
        status=body.status,
        severity=body.severity,
        resolution_summary=body.resolution_summary,
        comment=body.comment,
    )
    return IncidentOut.model_validate(incident)


@incidents_router.put(
    "/{reference}/analysis",
    response_model=IncidentOut,
    summary="Attach the AI root cause analysis and remediation proposal",
)
async def attach_analysis(
    reference: str, body: AnalysisIn, service: ServiceDep, actor: Principal = WriteIncidents
) -> IncidentOut:
    incident = await service.attach_analysis(
        actor,
        reference,
        ai_analysis=body.ai_analysis,
        suggested_remediation=body.suggested_remediation,
        summary=body.summary,
    )
    return IncidentOut.model_validate(incident)


@incidents_router.post("/{reference}/comments", status_code=status.HTTP_204_NO_CONTENT)
async def add_comment(
    reference: str, body: CommentIn, service: ServiceDep, actor: Principal = WriteIncidents
) -> Response:
    await service.comment(actor, reference, body.message)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@incidents_router.get("/{reference}/timeline", response_model=list[TimelineEventOut])
async def incident_timeline(
    reference: str, service: ServiceDep, _: Principal = ReadIncidents
) -> list[TimelineEventOut]:
    return [TimelineEventOut.model_validate(e) for e in await service.timeline(reference)]


@incidents_router.get("/{reference}/evidence", response_model=list[EvidenceOut], summary="Related logs and metrics")
async def incident_evidence(
    reference: str,
    service: ServiceDep,
    kind: Literal["log", "metric"] | None = None,
    _: Principal = ReadIncidents,
) -> list[EvidenceOut]:
    return [EvidenceOut.model_validate(e) for e in await service.evidence(reference, kind)]


# -- rules -------------------------------------------------------------------------------------------
@rules_router.get("", response_model=list[RuleOut], summary="Detection rules")
async def list_rules(service: RuleService = Depends(rule_service), _: Principal = ReadIncidents) -> list[RuleOut]:
    return [RuleOut.of(r) for r in await service.list()]


@rules_router.get("/{rule_id}", response_model=RuleOut)
async def get_rule(rule_id: str, service: RuleService = Depends(rule_service), _: Principal = ReadIncidents) -> RuleOut:
    return RuleOut.of(await service.get(rule_id))


@rules_router.put("/{rule_id}", response_model=RuleOut, summary="Tune thresholds, severity, cooldown or disable")
async def update_rule(
    rule_id: str,
    body: RuleUpdate,
    service: RuleService = Depends(rule_service),
    actor: Principal = Depends(require_permissions(Permission.SETTINGS_WRITE)),
) -> RuleOut:
    rule = await service.update(
        actor,
        rule_id,
        params=body.params,
        severity=body.severity,
        enabled=body.enabled,
        cooldown_seconds=body.cooldown_seconds,
    )
    return RuleOut.of(rule)


# -- approvals ---------------------------------------------------------------------------------------
approvals_router = APIRouter(prefix="/api/v1/approvals", tags=["approvals"])
reports_router = APIRouter(prefix="/api/v1/reports", tags=["incident reports"])
ValidateApprovals = Depends(require_permissions(Permission.APPROVALS_VALIDATE))
DecideApprovals = Depends(require_permissions(Permission.APPROVALS_DECIDE))


async def approval_service(request: Request) -> AsyncIterator[ApprovalService]:
    container = request.app.state.container
    async with container.db.session() as session:
        service = ApprovalService(
            session, bus=container.bus, audit=container.audit, ttl_seconds=container.settings.approval_ttl_seconds
        )
        yield service
    await service.flush_events()


async def report_service(request: Request) -> AsyncIterator[ReportService]:
    container = request.app.state.container
    async with container.db.session() as session:
        yield ReportService(session, bus=container.bus, audit=container.audit)


ApprovalDep = Annotated[ApprovalService, Depends(approval_service)]
ReportDep = Annotated[ReportService, Depends(report_service)]
Scalar = str | int | bool


class ApprovalText(BaseModel):
    """The approval's reasoning and expected impact in another language (written by the agent)."""

    model_config = ConfigDict(extra="forbid")

    reasoning: str = Field(min_length=3, max_length=4000)
    expected_impact: str = Field(min_length=3, max_length=2000)


def _known_language(code: str) -> str:
    if code not in LANGUAGE_NAMES:
        raise ValueError(f"unsupported translation language {code!r}; expected one of {sorted(LANGUAGE_NAMES)}")
    return code


#: A dashboard language other than English (English is the canonical text, never a translation).
TranslationLanguage = Annotated[str, AfterValidator(_known_language)]


class ApprovalIn(BaseModel):
    incident: str = Field(min_length=1, max_length=100, description="Incident UUID, number or INC-key")
    action: Literal["restart_demo_service", "scale_deployment", "create_github_issue"]
    parameters: dict[str, Scalar] = Field(max_length=10)
    reasoning: str = Field(min_length=3, max_length=4000)
    expected_impact: str = Field(min_length=3, max_length=2000)
    risk_level: RiskLevel
    evidence: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    agent_run_id: uuid.UUID | None = None
    ttl_seconds: int | None = Field(default=None, ge=60, le=24 * 3600)
    translations: dict[TranslationLanguage, ApprovalText] = Field(default_factory=dict, max_length=5)


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    incident_id: uuid.UUID
    agent_run_id: uuid.UUID | None
    action: str
    parameters: dict[str, Any]
    reasoning: str
    expected_impact: str
    translations: dict[str, dict[str, str]] = Field(default_factory=dict)
    risk_level: RiskLevel
    evidence: list[dict[str, Any]]
    status: ApprovalStatus
    requested_by: str
    requested_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    decided_by: str | None
    decision_comment: str | None
    executed_at: datetime | None
    executed_by: str | None
    execution_result: dict[str, Any]


class ApprovalPage(BaseModel):
    items: list[ApprovalOut]
    total: int
    limit: int
    offset: int


class DecisionIn(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)


class RejectionIn(BaseModel):
    comment: str = Field(min_length=1, max_length=2000)


class ValidationIn(BaseModel):
    action: str = Field(min_length=1, max_length=100)
    parameters: dict[str, Scalar] = Field(max_length=10)


class CompletionIn(BaseModel):
    success: bool
    result: dict[str, Any] = Field(default_factory=dict)


@approvals_router.post(
    "",
    response_model=ApprovalOut,
    status_code=status.HTTP_201_CREATED,
    summary="Request approval for a state-changing action",
)
async def request_approval(body: ApprovalIn, service: ApprovalDep, actor: Principal = WriteIncidents) -> ApprovalOut:
    approval = await service.request(
        actor,
        incident_ref=body.incident,
        action=body.action,
        parameters=body.parameters,
        reasoning=body.reasoning,
        expected_impact=body.expected_impact,
        risk_level=body.risk_level,
        evidence=body.evidence,
        agent_run_id=body.agent_run_id,
        ttl_seconds=body.ttl_seconds,
        translations={lang: text.model_dump() for lang, text in body.translations.items()},
    )
    return ApprovalOut.model_validate(approval)


@approvals_router.get("", response_model=ApprovalPage, summary="Approval requests (newest first)")
async def list_approvals(
    service: ApprovalDep,
    status_: ApprovalStatus | None = Query(None, alias="status"),
    incident_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: Principal = ReadIncidents,
) -> ApprovalPage:
    items, total = await service.list_approvals(
        status=status_.value if status_ else None, incident_id=incident_id, limit=limit, offset=offset
    )
    return ApprovalPage(items=[ApprovalOut.model_validate(a) for a in items], total=total, limit=limit, offset=offset)


@approvals_router.get("/{approval_id}", response_model=ApprovalOut)
async def get_approval(approval_id: uuid.UUID, service: ApprovalDep, _: Principal = ReadIncidents) -> ApprovalOut:
    return ApprovalOut.model_validate(await service.get(approval_id))


@approvals_router.post("/{approval_id}/approve", response_model=ApprovalOut)
async def approve(
    approval_id: uuid.UUID, body: DecisionIn, service: ApprovalDep, actor: Principal = DecideApprovals
) -> ApprovalOut:
    return ApprovalOut.model_validate(await service.decide(actor, approval_id, approve=True, comment=body.comment))


@approvals_router.post("/{approval_id}/reject", response_model=ApprovalOut)
async def reject(
    approval_id: uuid.UUID, body: RejectionIn, service: ApprovalDep, actor: Principal = DecideApprovals
) -> ApprovalOut:
    return ApprovalOut.model_validate(await service.decide(actor, approval_id, approve=False, comment=body.comment))


@approvals_router.post(
    "/{approval_id}/validate",
    response_model=ApprovalOut,
    summary="Claim an approved request for one execution (service scope approvals:validate)",
)
async def validate_approval(
    approval_id: uuid.UUID, body: ValidationIn, service: ApprovalDep, actor: Principal = ValidateApprovals
) -> ApprovalOut:
    approval = await service.validate(actor, approval_id, action=body.action, parameters=body.parameters)
    return ApprovalOut.model_validate(approval)


@approvals_router.post("/{approval_id}/complete", response_model=ApprovalOut, summary="Record the execution result")
async def complete_approval(
    approval_id: uuid.UUID, body: CompletionIn, service: ApprovalDep, actor: Principal = ValidateApprovals
) -> ApprovalOut:
    approval = await service.complete(actor, approval_id, success=body.success, result=body.result)
    return ApprovalOut.model_validate(approval)


# -- reports -----------------------------------------------------------------------------------------
class ReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    incident_id: uuid.UUID
    version: int
    generated_at: datetime
    generated_by: str
    content_markdown: str
    structured: dict[str, Any]


class ReportSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version: int
    generated_at: datetime
    generated_by: str


@reports_router.post(
    "/{reference}",
    response_model=ReportOut,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a new report version from the stored incident data",
)
async def generate_report(reference: str, service: ReportDep, actor: Principal = WriteIncidents) -> ReportOut:
    return ReportOut.model_validate(await service.generate(actor, reference))


@reports_router.get("/{reference}", response_model=ReportOut, summary="Latest report of an incident")
async def latest_report(reference: str, service: ReportDep, _: Principal = ReadIncidents) -> ReportOut:
    return ReportOut.model_validate(await service.get(reference))


@reports_router.get("/{reference}/versions", response_model=list[ReportSummary])
async def report_versions(reference: str, service: ReportDep, _: Principal = ReadIncidents) -> list[ReportSummary]:
    return [ReportSummary.model_validate(r) for r in await service.versions(reference)]


@reports_router.get("/{reference}/export", summary="Download a report as Markdown or PDF")
async def export_report(
    reference: str,
    service: ReportDep,
    format_: Literal["md", "pdf"] = Query("md", alias="format"),
    version: int | None = Query(None, ge=1),
    language: Literal["en", "tr"] = Query("en", description="en: the stored English record; tr: written in Turkish"),
    _: Principal = ReadIncidents,
) -> Response:
    report = await service.get(reference, version)
    key = report.structured.get("key", "incident")
    suffix = "" if language == "en" else f"-{language}"
    disposition = {"Content-Disposition": f'attachment; filename="{key}-report-v{report.version}{suffix}.{format_}"'}
    if language == "tr":
        localized = report_tr.view(
            report.structured,
            await service.analysis(reference),
            version=report.version,
            generated_at=report.generated_at,
            generated_by=report.generated_by,
        )
        if format_ == "pdf":
            return Response(render_pdf_view(localized), media_type="application/pdf", headers=disposition)
        return Response(render_markdown_view(localized), media_type="text/markdown; charset=utf-8", headers=disposition)
    if format_ == "pdf":
        content = render_pdf(
            report.structured,
            version=report.version,
            generated_at=report.generated_at,
            generated_by=report.generated_by,
        )
        return Response(content, media_type="application/pdf", headers=disposition)
    return Response(report.content_markdown, media_type="text/markdown; charset=utf-8", headers=disposition)

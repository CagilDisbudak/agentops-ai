"""HTTP API of the agent service: runs, execution timeline, usage, provider settings."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, computed_field

from agentops.agent.provider_settings import ProviderSettingsStore, ProviderUpdate, ResolvedConfig, build_provider_from
from agentops.agent.runs import RunService
from agentops.common.audit import AuditEmitter
from agentops.common.errors import ConflictError, DependencyUnavailableError, DomainValidationError
from agentops.common.security.principal import Principal, require_permissions
from agentops.common.security.rbac import Permission
from agentops.contracts.events import AuditOutcome
from agentops.llm.base import LLMProvider

router = APIRouter(prefix="/api/v1/agent", tags=["agent"])
ReadAgent = Depends(require_permissions(Permission.AGENT_READ))


def runs(request: Request) -> RunService:
    service: RunService = request.app.state.container.runs
    return service


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    incident_id: uuid.UUID
    incident_key: str | None
    trigger: str
    triggered_by: str | None
    status: str
    provider: str
    model: str
    iterations: int
    tool_calls: int
    prompt_tokens: int
    completion_tokens: int
    tokens_estimated: bool
    started_at: datetime
    finished_at: datetime | None
    error: str | None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @computed_field  # type: ignore[prop-decorator]
    @property
    def duration_seconds(self) -> float | None:
        return round((self.finished_at - self.started_at).total_seconds(), 2) if self.finished_at else None


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    node: str
    kind: str
    name: str
    status: str
    started_at: datetime
    finished_at: datetime
    duration_ms: int
    input: dict[str, Any]
    output: dict[str, Any]
    prompt_tokens: int
    completion_tokens: int
    error: str | None


class RunDetail(RunOut):
    result: dict[str, Any]
    steps: list[StepOut]


class RunPage(BaseModel):
    items: list[RunOut]
    total: int
    limit: int
    offset: int


class StartRun(BaseModel):
    incident: str = Field(min_length=1, max_length=100, description="Incident UUID, number or INC-key")


@router.post(
    "/runs",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start an AI investigation for an incident",
)
async def start_run(
    body: StartRun,
    request: Request,
    principal: Principal = Depends(require_permissions(Permission.AGENT_RUN)),
    service: RunService = Depends(runs),
) -> RunOut:
    incident = await request.app.state.container.incidents.get(body.incident)
    run = await service.start(incident, trigger="manual", actor=principal.display_name)
    return RunOut.model_validate(run)


@router.get("/runs", response_model=RunPage)
async def list_runs(
    incident_id: uuid.UUID | None = None,
    status_: str | None = Query(
        None, alias="status", pattern="^(running|awaiting_approval|completed|failed|timed_out|cancelled)$"
    ),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: Principal = ReadAgent,
    service: RunService = Depends(runs),
) -> RunPage:
    items, total = await service.list_runs(incident_id=incident_id, status=status_, limit=limit, offset=offset)
    return RunPage(items=[RunOut.model_validate(r) for r in items], total=total, limit=limit, offset=offset)


@router.get("/runs/{run_id}", response_model=RunDetail, summary="Run with its execution timeline")
async def get_run(run_id: uuid.UUID, _: Principal = ReadAgent, service: RunService = Depends(runs)) -> RunDetail:
    run, steps = await service.get(run_id)
    return RunDetail(
        **RunOut.model_validate(run).model_dump(exclude={"total_tokens", "duration_seconds"}),
        result=run.result,
        steps=[StepOut.model_validate(s) for s in steps],
    )


@router.get("/usage", summary="Token consumption and run statistics")
async def usage(
    days: int = Query(7, ge=1, le=90), _: Principal = ReadAgent, service: RunService = Depends(runs)
) -> dict[str, Any]:
    return await service.usage(days)


def _store(request: Request) -> ProviderSettingsStore:
    store: ProviderSettingsStore | None = request.app.state.container.provider_settings
    if store is None:
        raise ConflictError("Runtime provider settings are not available in this deployment")
    return store


WriteSettings = Depends(require_permissions(Permission.SETTINGS_WRITE))


@router.get("/settings", summary="Active LLM provider and agent limits (secrets omitted)")
async def get_settings(request: Request, _: Principal = ReadAgent) -> dict[str, Any]:
    s = request.app.state.settings
    container = request.app.state.container
    store: ProviderSettingsStore | None = container.provider_settings
    provider: dict[str, Any] = (
        store.describe()
        if store is not None
        else {
            "provider": container.llm.name,
            "model": container.llm.model,
            "base_url": s.llm_base_url if s.llm_provider != "mock" else None,
            "api_key_configured": s.llm_api_key is not None,
            "structured_method": s.llm_structured_method,
            "source": "environment",
        }
    )
    return {
        **provider,
        "auto_investigate": s.auto_investigate,
        "auto_investigate_min_severity": s.auto_investigate_min_severity,
        "max_iterations": s.max_iterations,
        "max_tool_calls_per_iteration": s.max_tool_calls_per_iteration,
        "confidence_threshold": s.confidence_threshold,
        "run_timeout_seconds": s.run_timeout_seconds,
        "max_context_tokens": s.max_context_tokens,
        "remediation_allowlist": sorted(s.allowlist),
    }


def _audit_details(config: ResolvedConfig) -> dict[str, Any]:
    return {
        "provider": config.provider,
        "base_url": config.base_url,
        "model": config.model,
        "structured_method": config.structured_method,
        "temperature": config.temperature,
        "key_configured": config.api_key is not None,
    }


@router.put("/settings", summary="Change the LLM provider at runtime (admin; the API key is stored encrypted)")
async def put_settings(request: Request, body: ProviderUpdate, actor: Principal = WriteSettings) -> dict[str, Any]:
    store = _store(request)
    audit = AuditEmitter(request.app.state.container.bus, source_service=request.app.state.settings.service_name)
    try:
        config = await store.update(body, actor=actor.display_name)
    except DomainValidationError as exc:
        await audit.emit(
            "agent.settings.update",
            outcome=AuditOutcome.FAILURE,
            principal=actor,
            resource_type="llm_settings",
            details={"provider": body.provider, "base_url": body.base_url, "reason": exc.detail},
        )
        raise
    await audit.emit(
        "agent.settings.update",
        principal=actor,
        resource_type="llm_settings",
        resource_id=str(store.version),
        details={**_audit_details(config), "key_changed": body.api_key is not None or body.clear_api_key},
    )
    return await get_settings(request, actor)


@router.delete("/settings", summary="Return to the provider configured by environment variables (admin)")
async def reset_settings(request: Request, actor: Principal = WriteSettings) -> dict[str, Any]:
    store = _store(request)
    await store.reset(actor=actor.display_name)
    await AuditEmitter(request.app.state.container.bus, source_service=request.app.state.settings.service_name).emit(
        "agent.settings.reset", principal=actor, resource_type="llm_settings", resource_id=str(store.version)
    )
    return await get_settings(request, actor)


@router.post(
    "/settings/test",
    summary="Check connectivity to the active LLM provider, or to a candidate configuration before saving it",
)
async def check_provider(
    request: Request, body: ProviderUpdate | None = None, _: Principal = WriteSettings
) -> dict[str, Any]:
    llm: LLMProvider = request.app.state.container.llm
    if body is not None:
        config = await _store(request).resolve(body)
        llm = build_provider_from(config, request.app.state.settings)
    try:
        result: dict[str, Any] = await llm.health()
    except Exception as exc:
        raise DependencyUnavailableError(f"LLM provider check failed: {type(exc).__name__}: {exc}") from exc
    return {"ok": True, **result}

"""HTTP API of the log collection service."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from agentops.common.db import utcnow
from agentops.common.errors import DomainValidationError, NotFoundError
from agentops.common.security.principal import Principal, require_permissions
from agentops.common.security.rbac import Permission
from agentops.contracts.events import LogLevel, LogRecorded
from agentops.logs.repository import LogQuery, LogRepository

router = APIRouter(prefix="/api/v1/logs", tags=["logs"])
ReadLogs = Depends(require_permissions(Permission.LOGS_READ))


class LogEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    timestamp: datetime
    ingested_at: datetime
    service: str
    level: LogLevel
    message: str
    logger: str | None
    request_id: str | None
    trace_id: str | None
    span_id: str | None
    exception_type: str | None
    stacktrace: str | None
    host: str | None
    attributes: dict[str, Any]


class LogPage(BaseModel):
    items: list[LogEntryOut]
    next_cursor: str | None
    limit: int


class IngestRequest(BaseModel):
    records: list[LogRecorded] = Field(min_length=1)


class IngestResponse(BaseModel):
    accepted: int


class LogStats(BaseModel):
    window_minutes: int
    since: datetime
    by_level: dict[str, int]
    by_service: dict[str, dict[str, int]]
    series: list[dict[str, Any]]


@router.get("", response_model=LogPage, summary="Search logs (newest first, cursor pagination)")
async def search_logs(
    request: Request,
    q: str | None = Query(None, max_length=200, description="Full-text search in message / exception type"),
    service: list[str] = Query(default_factory=list),
    level: list[LogLevel] = Query(default_factory=list),
    trace_id: str | None = Query(None, max_length=128),
    request_id: str | None = Query(None, max_length=128),
    exception_type: str | None = Query(None, max_length=200),
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = Query(100, ge=1, le=500),
    cursor: str | None = Query(None, max_length=200),
    _: Principal = ReadLogs,
) -> LogPage:
    query = LogQuery(
        q=q,
        services=service,
        levels=[lvl.value for lvl in level],
        trace_id=trace_id,
        request_id=request_id,
        exception_type=exception_type,
        start=start,
        end=end,
        limit=limit,
        cursor=cursor,
    )
    async with request.app.state.container.db.session() as session:
        items, next_cursor = await LogRepository(session).search(query)
        return LogPage(items=[LogEntryOut.model_validate(i) for i in items], next_cursor=next_cursor, limit=limit)


@router.get("/stats", response_model=LogStats, summary="Log volume per level, service and minute")
async def log_stats(
    request: Request,
    window_minutes: int = Query(60, ge=1, le=7 * 24 * 60),
    service: list[str] = Query(default_factory=list),
    _: Principal = ReadLogs,
) -> LogStats:
    since = utcnow() - timedelta(minutes=window_minutes)
    async with request.app.state.container.db.session() as session:
        counts = await LogRepository(session).counts(since, service)
    return LogStats(window_minutes=window_minutes, since=since, **counts)


@router.get("/{entry_id}", response_model=LogEntryOut)
async def get_log(entry_id: int, request: Request, _: Principal = ReadLogs) -> LogEntryOut:
    async with request.app.state.container.db.session() as session:
        entry = await LogRepository(session).get(entry_id)
        if entry is None:
            raise NotFoundError("Log entry not found")
        return LogEntryOut.model_validate(entry)


@router.post(
    "/ingest",
    response_model=IngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest structured logs from external producers",
)
async def ingest(
    body: IngestRequest,
    request: Request,
    _: Principal = Depends(require_permissions(Permission.LOGS_INGEST)),
) -> IngestResponse:
    container = request.app.state.container
    if len(body.records) > container.settings.max_ingest_batch:
        raise DomainValidationError(f"At most {container.settings.max_ingest_batch} records per request")
    return IngestResponse(accepted=await container.ingest.accept(body.records))

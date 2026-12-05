"""Read-only platform tools backed by the AgentOps service APIs.

Every call forwards the *caller's* bearer token, so the owning service applies the caller's own RBAC and audit.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from agentops.common.http import ServiceClient
from agentops.mcp.catalog import McpTool, ToolContext
from agentops.tools.registry import ToolAccess, ToolExecutionError

Metric = Literal["error_rate", "request_rate", "latency_p95_ms", "cpu_percent", "memory_mb", "consumer_lag", "up"]
Level = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
_SEVERE_LEVELS: list[Level] = ["ERROR", "CRITICAL"]
#: Service names and incident references are used in URL paths: restrict them to safe characters.
SERVICE_NAME = r"^[a-z0-9][a-z0-9-]{0,99}$"
INCIDENT_REF = r"^[A-Za-z0-9-]{1,100}$"


@dataclass
class PlatformClients:
    logs: ServiceClient
    metrics: ServiceClient
    incidents: ServiceClient
    knowledge: ServiceClient

    async def aclose(self) -> None:
        for client in (self.logs, self.metrics, self.incidents, self.knowledge):
            await client.aclose()


class ServiceStatusInput(BaseModel):
    service: str = Field(pattern=SERVICE_NAME, description="Service name, e.g. payment-service")


class LogSearchInput(BaseModel):
    service: str | None = Field(default=None, pattern=SERVICE_NAME)
    levels: list[Level] = Field(default_factory=lambda: list(_SEVERE_LEVELS), max_length=5)
    query: str | None = Field(default=None, max_length=200, description="Full-text search in messages")
    minutes: int = Field(default=30, ge=1, le=1440, description="Look-back window")
    limit: int = Field(default=30, ge=1, le=100)


class MetricsInput(BaseModel):
    service: str = Field(pattern=SERVICE_NAME)
    metric: Metric = "error_rate"
    minutes: int = Field(default=30, ge=5, le=1440)


class HistoryInput(BaseModel):
    service: str | None = Field(default=None, pattern=SERVICE_NAME)
    query: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=5, ge=1, le=20)


class KnowledgeInput(BaseModel):
    query: str = Field(min_length=3, max_length=500)
    source_types: list[Literal["runbook", "architecture", "incident", "markdown", "pdf", "github", "text"]] = Field(
        default_factory=list
    )
    services: list[str] = Field(default_factory=list, max_length=10)
    top_k: int = Field(default=4, ge=1, le=10)


class IncidentInput(BaseModel):
    incident: str = Field(pattern=INCIDENT_REF, description="Incident UUID, number or INC-key")


async def _get(client: ServiceClient, ctx: ToolContext, url: str, **params: Any) -> Any:
    response = await client.request(
        "GET", url, bearer_token=ctx.bearer, params={k: v for k, v in params.items() if v not in (None, [], "")}
    )
    if response.status_code in (401, 403):
        raise ToolExecutionError(f"{url}: the caller is not allowed to read this (HTTP {response.status_code})")
    if response.status_code == 404:
        raise ToolExecutionError(f"Not found: {url}")
    if response.status_code >= 400:
        raise ToolExecutionError(f"{url} returned HTTP {response.status_code}")
    return response.json()


def build_platform_tools(clients: PlatformClients) -> list[McpTool]:
    async def get_service_status(args: ServiceStatusInput, ctx: ToolContext) -> dict[str, Any]:
        service = await _get(clients.metrics, ctx, f"/api/v1/services/{args.service}")
        return {
            key: service.get(key)
            for key in (
                "name",
                "status",
                "status_reason",
                "kind",
                "dependencies",
                "latest_metrics",
                "latest_metrics_at",
                "last_seen_at",
                "last_status_change_at",
            )
        }

    async def search_application_logs(args: LogSearchInput, ctx: ToolContext) -> dict[str, Any]:
        start = (datetime.now(UTC) - timedelta(minutes=args.minutes)).isoformat()
        page = await _get(
            clients.logs,
            ctx,
            "/api/v1/logs",
            service=args.service,
            level=args.levels,
            q=args.query,
            start=start,
            limit=args.limit,
        )
        entries = [
            {
                k: e.get(k)
                for k in (
                    "id",
                    "timestamp",
                    "service",
                    "level",
                    "message",
                    "exception_type",
                    "trace_id",
                    "logger",
                )
            }
            for e in page.get("items", [])
        ]
        return {"count": len(entries), "entries": entries}

    async def get_service_metrics(args: MetricsInput, ctx: ToolContext) -> dict[str, Any]:
        series = await _get(
            clients.metrics,
            ctx,
            f"/api/v1/metrics/{args.service}",
            metric=args.metric,
            minutes=args.minutes,
            step_seconds=60,
        )
        points = series.get("points", [])[-30:]
        values = [p["value"] for p in points]
        return {
            "service": args.service,
            "metric": args.metric,
            "points": points,
            "latest": values[-1] if values else None,
            "max": max(values) if values else None,
            "min": min(values) if values else None,
        }

    async def search_historical_incidents(args: HistoryInput, ctx: ToolContext) -> dict[str, Any]:
        page = await _get(
            clients.incidents,
            ctx,
            "/api/v1/incidents",
            status="RESOLVED",
            service=args.service,
            q=args.query,
            limit=args.limit,
        )
        incidents = [
            {
                "key": i.get("key"),
                "title": i.get("title"),
                "severity": i.get("severity"),
                "rule_id": i.get("rule_id"),
                "affected_services": i.get("affected_services"),
                "resolution_summary": i.get("resolution_summary"),
                "root_cause": (i.get("ai_analysis") or {}).get("summary"),
                "resolved_at": i.get("resolved_at"),
            }
            for i in page.get("items", [])
        ]
        return {"count": len(incidents), "incidents": incidents}

    async def search_knowledge_base(args: KnowledgeInput, ctx: ToolContext) -> dict[str, Any]:
        response = await clients.knowledge.request(
            "POST",
            "/api/v1/knowledge/search",
            bearer_token=ctx.bearer,
            json={
                "query": args.query,
                "top_k": args.top_k,
                "filters": {"source_types": args.source_types, "services": args.services},
            },
        )
        if response.status_code >= 400:
            raise ToolExecutionError(f"Knowledge search returned HTTP {response.status_code}")
        hits = [
            {
                "document_id": h["citation"]["document_id"],
                "title": h["citation"]["title"],
                "section": h["citation"]["section"],
                "score": h["citation"]["score"],
                "source_type": h["source_type"],
                "text": h["text"],
            }
            for h in response.json()
        ]
        return {"count": len(hits), "results": hits}

    async def get_incident(args: IncidentInput, ctx: ToolContext) -> dict[str, Any]:
        incident = await _get(clients.incidents, ctx, f"/api/v1/incidents/{args.incident}")
        evidence = await _get(clients.incidents, ctx, f"/api/v1/incidents/{incident['id']}/evidence")
        return {"incident": incident, "evidence": evidence}

    read = ToolAccess.READ
    return [
        McpTool(
            "get_service_status",
            "Service status",
            "Current health status, status reason, dependencies and latest metrics of a service.",
            ServiceStatusInput,
            read,
            get_service_status,
        ),
        McpTool(
            "search_application_logs",
            "Search application logs",
            "Search stored application logs by service, level, text and time window (newest first).",
            LogSearchInput,
            read,
            search_application_logs,
        ),
        McpTool(
            "get_service_metrics",
            "Service metrics",
            "Recent time series (with latest, min and max) for one metric of a service.",
            MetricsInput,
            read,
            get_service_metrics,
        ),
        McpTool(
            "search_historical_incidents",
            "Search past incidents",
            "Resolved incidents similar by service or text, with their root cause and resolution.",
            HistoryInput,
            read,
            search_historical_incidents,
        ),
        McpTool(
            "search_knowledge_base",
            "Search knowledge base",
            "Similarity search over runbooks, architecture documents, uploaded docs and past incident write-ups.",
            KnowledgeInput,
            read,
            search_knowledge_base,
        ),
        McpTool(
            "get_incident",
            "Incident details",
            "Incident details with the log and metric evidence collected by detection.",
            IncidentInput,
            read,
            get_incident,
        ),
    ]

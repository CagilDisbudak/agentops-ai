"""HTTP API: service registry, topology, metric series and platform summary."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from agentops.common.db import utcnow
from agentops.common.errors import NotFoundError
from agentops.common.security.principal import Principal, require_permissions
from agentops.common.security.rbac import Permission
from agentops.metrics.models import MetricSample, ServiceRecord

services_router = APIRouter(prefix="/api/v1/services", tags=["services"])
metrics_router = APIRouter(prefix="/api/v1/metrics", tags=["metrics"])

MetricName = Literal["cpu_percent", "memory_mb", "latency_p95_ms", "request_rate", "error_rate", "consumer_lag", "up"]


class ServiceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    display_name: str
    base_url: str
    kind: str
    version: str | None
    dependencies: list[str]
    status: str
    status_reason: str | None
    last_seen_at: datetime | None
    last_status_change_at: datetime | None
    latest_metrics: dict[str, Any]
    latest_metrics_at: datetime | None


class TopologyNode(BaseModel):
    id: str
    label: str
    kind: str
    status: str


class TopologyEdge(BaseModel):
    source: str
    target: str


class Topology(BaseModel):
    nodes: list[TopologyNode]
    edges: list[TopologyEdge]


class SeriesPoint(BaseModel):
    timestamp: datetime
    value: float


class MetricSeries(BaseModel):
    service: str
    metric: str
    step_seconds: int
    points: list[SeriesPoint]


class PlatformSummary(BaseModel):
    services_total: int
    healthy: int
    degraded: int
    down: int
    unknown: int
    request_rate: float
    error_rate: float | None
    avg_latency_p95_ms: float | None
    updated_at: datetime | None


async def _services(request: Request) -> list[ServiceRecord]:
    async with request.app.state.container.db.session() as session:
        result = await session.execute(select(ServiceRecord).order_by(ServiceRecord.kind, ServiceRecord.name))
        return list(result.scalars())


@services_router.get("", response_model=list[ServiceOut], summary="Monitored services with latest metrics")
async def list_services(
    request: Request, _: Principal = Depends(require_permissions(Permission.SERVICES_READ))
) -> list[ServiceOut]:
    return [ServiceOut.model_validate(s) for s in await _services(request)]


@services_router.get("/topology", response_model=Topology, summary="Service dependency graph")
async def topology(request: Request, _: Principal = Depends(require_permissions(Permission.SERVICES_READ))) -> Topology:
    services = await _services(request)
    known = {s.name for s in services}
    nodes = [TopologyNode(id=s.name, label=s.display_name, kind=s.kind, status=s.status) for s in services]
    edges: list[TopologyEdge] = []
    infra: set[str] = set()
    for service in services:
        for dependency in service.dependencies:
            edges.append(TopologyEdge(source=service.name, target=dependency))
            if dependency not in known:
                infra.add(dependency)
    nodes += [TopologyNode(id=name, label=name, kind="infrastructure", status="unknown") for name in sorted(infra)]
    return Topology(nodes=nodes, edges=edges)


@services_router.get("/{name}", response_model=ServiceOut)
async def get_service(
    name: str, request: Request, _: Principal = Depends(require_permissions(Permission.SERVICES_READ))
) -> ServiceOut:
    async with request.app.state.container.db.session() as session:
        record = await session.get(ServiceRecord, name)
        if record is None:
            raise NotFoundError(f"Unknown service {name}")
        return ServiceOut.model_validate(record)


@metrics_router.get("/summary", response_model=PlatformSummary, summary="Platform-wide health and traffic")
async def summary(
    request: Request, _: Principal = Depends(require_permissions(Permission.METRICS_READ))
) -> PlatformSummary:
    services = await _services(request)
    counts = {
        status: sum(1 for s in services if s.status == status) for status in ("healthy", "degraded", "down", "unknown")
    }
    total_rate = 0.0
    weighted_errors = 0.0
    weighted_latency = 0.0
    latency_weight = 0.0
    for service in services:
        metrics = service.latest_metrics or {}
        rate = float(metrics.get("request_rate") or 0.0)
        total_rate += rate
        if metrics.get("error_rate") is not None:
            weighted_errors += float(metrics["error_rate"]) * rate
        if metrics.get("latency_p95_ms") is not None and rate > 0:
            weighted_latency += float(metrics["latency_p95_ms"]) * rate
            latency_weight += rate
    updated = [s.latest_metrics_at for s in services if s.latest_metrics_at is not None]
    return PlatformSummary(
        services_total=len(services),
        request_rate=round(total_rate, 4),
        error_rate=round(weighted_errors / total_rate, 6) if total_rate > 0 else None,
        avg_latency_p95_ms=round(weighted_latency / latency_weight, 2) if latency_weight > 0 else None,
        updated_at=max(updated) if updated else None,
        **counts,
    )


@metrics_router.get("/{service}", response_model=MetricSeries, summary="Time series for one service metric")
async def series(
    service: str,
    request: Request,
    metric: MetricName = Query("request_rate"),
    minutes: int = Query(60, ge=1, le=72 * 60),
    step_seconds: int = Query(60, ge=10, le=3600),
    _: Principal = Depends(require_permissions(Permission.METRICS_READ)),
) -> MetricSeries:
    since = utcnow() - timedelta(minutes=minutes)
    async with request.app.state.container.db.session() as session:
        if await session.get(ServiceRecord, service) is None:
            raise NotFoundError(f"Unknown service {service}")
        rows = await session.execute(
            select(MetricSample.timestamp, MetricSample.value)
            .where(
                MetricSample.service == service,
                MetricSample.metric == metric,
                MetricSample.timestamp >= since,
            )
            .order_by(MetricSample.timestamp)
        )
        buckets: dict[int, list[float]] = {}
        for timestamp, value in rows:
            key = int(timestamp.timestamp()) // step_seconds * step_seconds
            buckets.setdefault(key, []).append(value)
    points = [
        SeriesPoint(timestamp=datetime.fromtimestamp(key, tz=since.tzinfo), value=round(sum(v) / len(v), 4))
        for key, v in sorted(buckets.items())
    ]
    return MetricSeries(service=service, metric=metric, step_seconds=step_seconds, points=points)

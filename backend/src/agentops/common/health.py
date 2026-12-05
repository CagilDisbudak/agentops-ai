"""Liveness, readiness and Prometheus endpoints shared by every service."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

HealthCheck = Callable[[], Awaitable[object]]

router = APIRouter(tags=["health"])


@router.get("/health/live", summary="Liveness probe")
async def live(request: Request) -> dict[str, str]:
    return {"status": "ok", "service": request.app.state.settings.service_name}


@router.get("/health/ready", summary="Readiness probe (checks dependencies)")
async def ready(request: Request) -> JSONResponse:
    checks: dict[str, HealthCheck] = getattr(request.app.state, "health_checks", {})
    if getattr(request.app.state, "shutting_down", False):
        return JSONResponse({"status": "shutting_down", "checks": {}}, status_code=503)

    async def run(name: str, check: HealthCheck) -> tuple[str, str]:
        try:
            await asyncio.wait_for(check(), timeout=2.0)
            return name, "ok"
        except TimeoutError:
            return name, "timeout"
        except Exception as exc:
            return name, f"error: {type(exc).__name__}: {str(exc)[:200]}"

    results = dict(await asyncio.gather(*(run(n, c) for n, c in checks.items())))
    healthy = all(v == "ok" for v in results.values())
    return JSONResponse(
        {
            "status": "ok" if healthy else "degraded",
            "service": request.app.state.settings.service_name,
            "checks": results,
        },
        status_code=200 if healthy else 503,
    )


@router.get("/service-info", summary="Service identity and declared dependencies")
async def service_info(request: Request) -> dict[str, object]:
    settings = request.app.state.settings
    info: dict[str, object] = {
        "name": settings.service_name,
        "version": request.app.version,
        "environment": settings.environment.value,
        "kind": "platform",
        "dependencies": [],
    }
    info.update(getattr(request.app.state, "service_info", {}))
    return info


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

"""Fault-injection admin API (reached through the gateway at ``/api/v1/demo/{service}/faults``)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status

from agentops.common.audit import AuditEmitter
from agentops.common.net import client_ip
from agentops.common.security.principal import Principal, require_permissions
from agentops.common.security.rbac import Permission
from agentops.demo.faults import ROLE_RESTRICTED, FaultInjector, FaultRequest, FaultType

router = APIRouter(prefix="/admin", tags=["fault-injection"])


def _supported(injector: FaultInjector) -> list[str]:
    return [f.value for f in FaultType if f not in ROLE_RESTRICTED or injector.role in ROLE_RESTRICTED[f]]


def _state(request: Request) -> dict[str, Any]:
    injector: FaultInjector = request.app.state.container.faults
    return {
        "service": injector.service,
        "role": injector.role,
        "faults": [f.to_dict() for f in injector.active()],
        "supported": _supported(injector),
    }


@router.get("/faults", summary="Active and supported faults")
async def list_faults(
    request: Request, _: Principal = Depends(require_permissions(Permission.SERVICES_READ))
) -> dict[str, Any]:
    return _state(request)


@router.post("/faults", status_code=status.HTTP_201_CREATED, summary="Inject a fault")
async def inject_fault(
    body: FaultRequest,
    request: Request,
    principal: Principal = Depends(require_permissions(Permission.DEMO_FAULTS)),
) -> dict[str, Any]:
    container = request.app.state.container
    fault = container.faults.activate(body, actor=principal.display_name)
    audit: AuditEmitter = container.audit
    await audit.emit(
        "demo.fault.inject",
        principal=principal,
        resource_type="demo_service",
        resource_id=container.faults.service,
        details={"fault": fault.to_dict()},
        ip_address=client_ip(request, trusted_proxy_hops=request.app.state.settings.trusted_proxy_hops),
    )
    return {**_state(request), "activated": fault.to_dict()}


@router.delete("/faults", summary="Clear one fault type or all faults")
async def clear_faults(
    request: Request,
    fault_type: FaultType | None = Query(None, alias="type"),
    principal: Principal = Depends(require_permissions(Permission.DEMO_FAULTS)),
) -> dict[str, Any]:
    container = request.app.state.container
    cleared = container.faults.clear(fault_type)
    await container.audit.emit(
        "demo.fault.clear",
        principal=principal,
        resource_type="demo_service",
        resource_id=container.faults.service,
        details={"cleared": [c.value for c in cleared]},
    )
    return {**_state(request), "cleared": [c.value for c in cleared]}

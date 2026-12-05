"""Fault injection for the demo environment.

Faults produce *real* failure behaviour (genuine connection errors, unhandled exceptions, slow
responses, CPU saturation, a stalled Kafka consumer, process exit) so that detection, investigation
and remediation work on authentic signals.
"""

from __future__ import annotations

import asyncio
import os
import random
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from prometheus_client import Gauge
from pydantic import BaseModel, Field
from starlette.types import ASGIApp, Receive, Scope, Send

from agentops.common.db import utcnow
from agentops.common.errors import DomainValidationError, problem_response
from agentops.common.logging import get_logger

logger = get_logger("agentops.demo.runtime")
#: Simulator control-plane events. Not shipped to the log pipeline: the platform must diagnose faults
#: from their symptoms, not from the simulator announcing them.
CONTROL_LOGGER = "agentops.demo.control"
control_logger = get_logger(CONTROL_LOGGER)

FAULT_ACTIVE = Gauge("demo_fault_active", "1 while a fault is active", ["service", "type"])


class FaultType(StrEnum):
    DB_FAILURE = "db_failure"
    HTTP_500 = "http_500"
    LATENCY = "latency"
    CRASH = "crash"
    CPU_OVERLOAD = "cpu_overload"
    KAFKA_CONSUMER_FAILURE = "kafka_consumer_failure"


#: Faults that only make sense for some roles.
ROLE_RESTRICTED: dict[FaultType, set[str]] = {FaultType.KAFKA_CONSUMER_FAILURE: {"inventory"}}

DEFAULT_ERROR_RATE = 0.7
DEFAULT_LATENCY_MS = 2500


class FaultRequest(BaseModel):
    type: FaultType
    duration_seconds: int | None = Field(
        default=None,
        ge=5,
        le=3600,
        description="Auto-clear after N seconds; omit to keep until cleared/restart",
    )
    error_rate: float | None = Field(default=None, gt=0, le=1, description="http_500: share of failing requests")
    latency_ms: int | None = Field(default=None, ge=50, le=30_000, description="latency: added delay")
    cpu_threads: int | None = Field(default=None, ge=1, le=8, description="cpu_overload: busy threads")


@dataclass
class ActiveFault:
    type: FaultType
    activated_at: datetime
    expires_at: datetime | None
    params: dict[str, Any] = field(default_factory=dict)
    activated_by: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type.value,
            "activated_at": self.activated_at.isoformat(),
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "params": self.params,
            "activated_by": self.activated_by,
        }


class CpuBurner:
    """Saturates CPU with busy threads inside this process (visible in process CPU metrics)."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    @property
    def running(self) -> bool:
        return any(t.is_alive() for t in self._threads)

    def start(self, threads: int) -> None:
        self.stop()
        self._stop = threading.Event()
        stop = self._stop

        def burn() -> None:
            value = 0
            while not stop.is_set():
                for i in range(20_000):
                    value = (value * 31 + i) % 1_000_003

        self._threads = [threading.Thread(target=burn, name=f"cpu-burner-{i}", daemon=True) for i in range(threads)]
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=2)
        self._threads = []


class FaultInjector:
    def __init__(
        self,
        *,
        service: str,
        role: str,
        clock: Callable[[], datetime] = utcnow,
        cpu_burner: CpuBurner | None = None,
        exit_fn: Callable[[int], None] = os._exit,
        crash_exit_code: int = 1,
        rng: random.Random | None = None,
    ) -> None:
        self.service = service
        self.role = role
        self._clock = clock
        self._faults: dict[FaultType, ActiveFault] = {}
        self._cpu = cpu_burner or CpuBurner()
        self._exit = exit_fn
        self._crash_exit_code = crash_exit_code
        self._rng = rng or random.Random()  # noqa: S311 - not security sensitive

    # -- state -------------------------------------------------------------------------------------
    def active(self) -> list[ActiveFault]:
        self._expire()
        return list(self._faults.values())

    def is_active(self, fault: FaultType) -> bool:
        self._expire()
        return fault in self._faults

    def get(self, fault: FaultType) -> ActiveFault | None:
        self._expire()
        return self._faults.get(fault)

    def _expire(self) -> None:
        now = self._clock()
        for fault in [f for f in self._faults.values() if f.expires_at is not None and f.expires_at <= now]:
            self._deactivate(fault.type, reason="expired")

    # -- mutations ---------------------------------------------------------------------------------
    def activate(self, request: FaultRequest, *, actor: str | None = None) -> ActiveFault:
        allowed_roles = ROLE_RESTRICTED.get(request.type)
        if allowed_roles is not None and self.role not in allowed_roles:
            raise DomainValidationError(f"Fault {request.type.value} is not supported by {self.service}")
        now = self._clock()
        params: dict[str, Any] = {}
        if request.type == FaultType.HTTP_500:
            params["error_rate"] = request.error_rate or DEFAULT_ERROR_RATE
        elif request.type == FaultType.LATENCY:
            params["latency_ms"] = request.latency_ms or DEFAULT_LATENCY_MS
        elif request.type == FaultType.CPU_OVERLOAD:
            params["cpu_threads"] = request.cpu_threads or 2
        fault = ActiveFault(
            type=request.type,
            activated_at=now,
            expires_at=now + timedelta(seconds=request.duration_seconds) if request.duration_seconds else None,
            params=params,
            activated_by=actor,
        )
        self._faults[request.type] = fault
        FAULT_ACTIVE.labels(self.service, request.type.value).set(1)
        control_logger.info("fault_activated", fault=request.type.value, params=params, actor=actor)
        if request.type == FaultType.CPU_OVERLOAD:
            self._cpu.start(params["cpu_threads"])
        elif request.type == FaultType.CRASH:
            self._schedule_crash()
        return fault

    def clear(self, fault: FaultType | None = None) -> list[FaultType]:
        targets = [fault] if fault is not None else list(self._faults)
        cleared = [t for t in targets if t in self._faults]
        for fault_type in cleared:
            self._deactivate(fault_type, reason="cleared")
        return cleared

    def _deactivate(self, fault: FaultType, *, reason: str) -> None:
        self._faults.pop(fault, None)
        FAULT_ACTIVE.labels(self.service, fault.value).set(0)
        if fault == FaultType.CPU_OVERLOAD:
            self._cpu.stop()
        control_logger.info("fault_deactivated", fault=fault.value, reason=reason)

    def _schedule_crash(self) -> None:
        logger.critical(
            "Fatal error: worker process is terminating unexpectedly",
            exception_type="FatalProcessError",
            exit_code=self._crash_exit_code,
        )
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._exit(self._crash_exit_code)
            return
        # Give the HTTP response and log shipper a moment, then terminate without cleanup.
        loop.call_later(1.0, self._exit, self._crash_exit_code)

    # -- request effects ---------------------------------------------------------------------------
    def latency_seconds(self) -> float:
        fault = self.get(FaultType.LATENCY)
        if fault is None:
            return 0.0
        base = float(fault.params["latency_ms"]) / 1000
        return base * self._rng.uniform(0.8, 1.2)

    def should_fail_request(self) -> bool:
        fault = self.get(FaultType.HTTP_500)
        return fault is not None and self._rng.random() < float(fault.params["error_rate"])

    def shutdown(self) -> None:
        self._cpu.stop()


class ServiceProcessingError(RuntimeError):
    """Unhandled application error raised while the http_500 fault is active."""


class FaultMiddleware:
    """Applies latency and HTTP 500 faults to business endpoints (``/api/*``) only."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    @staticmethod
    def _injector(scope: Scope) -> FaultInjector | None:
        container = getattr(getattr(scope.get("app"), "state", None), "container", None)
        injector = getattr(container, "faults", None)
        return injector if isinstance(injector, FaultInjector) else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        injector = self._injector(scope)
        if scope["type"] != "http" or injector is None or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        delay = injector.latency_seconds()
        if delay:
            await asyncio.sleep(delay)
        if injector.should_fail_request():
            method, path = scope.get("method", "GET"), scope.get("path", "")
            try:
                raise ServiceProcessingError(f"Unhandled error while processing {method} {path}")
            except ServiceProcessingError:
                logger.exception(
                    "Unhandled exception while processing request",
                    http_method=method,
                    http_path=path,
                    http_status_code=500,
                )
            response = problem_response(
                status=500,
                title="Internal Server Error",
                detail="An unexpected error occurred",
                code="internal_error",
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)

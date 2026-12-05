"""Ships a service's own structured logs to Kafka (``logs.raw``) without blocking the application.

A logging handler renders each record with the same JSON processor chain as stdout, parks it in a
bounded thread-safe queue (logging may happen from worker threads), and an asyncio task drains the
queue and publishes ``log.recorded`` events. When the queue is full, records are dropped and counted
instead of applying back-pressure to request handling.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import queue
import socket
from datetime import UTC, datetime
from typing import Any

from prometheus_client import Counter
from pydantic import ValidationError

from agentops.common.events.bus import EventBus
from agentops.common.logging import get_logger, structured_json_formatter
from agentops.contracts.events import LogLevel, LogRecorded
from agentops.contracts.topics import LOGS_RAW

logger = get_logger(__name__)

LOGS_SHIPPED = Counter("agentops_logs_shipped_total", "Log records published to Kafka", ["service"])
LOGS_DROPPED = Counter("agentops_logs_dropped_total", "Log records dropped by the shipper", ["service", "reason"])

#: Never ship our own transport logs (avoids feedback loops when Kafka is unhealthy).
_EXCLUDED_LOGGERS = ("agentops.common.log_shipping", "agentops.common.events", "aiokafka", "kafka")
_RESERVED = frozenset(
    {
        "timestamp",
        "level",
        "message",
        "event",
        "logger",
        "service",
        "request_id",
        "trace_id",
        "span_id",
        "exception",
        "exception_type",
        "stack",
    }
)
_LEVELS = {
    "debug": LogLevel.DEBUG,
    "info": LogLevel.INFO,
    "warning": LogLevel.WARNING,
    "warn": LogLevel.WARNING,
    "error": LogLevel.ERROR,
    "exception": LogLevel.ERROR,
    "critical": LogLevel.CRITICAL,
    "fatal": LogLevel.CRITICAL,
}


class _ShippingHandler(logging.Handler):
    def __init__(self, shipper: LogShipper, level: int, exclude: tuple[str, ...]) -> None:
        super().__init__(level=level)
        self._shipper = shipper
        self._exclude = _EXCLUDED_LOGGERS + exclude
        self.setFormatter(structured_json_formatter())

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.name.startswith(self._exclude)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
        except Exception:  # pragma: no cover - formatting must never break the app
            self.handleError(record)
            return
        exc_type = record.exc_info[0].__name__ if record.exc_info and record.exc_info[0] else None
        self._shipper.enqueue(line, exc_type)


class LogShipper:
    def __init__(
        self,
        bus: EventBus,
        *,
        service: str,
        level: int = logging.INFO,
        max_queue: int = 10_000,
        batch_size: int = 200,
        host: str | None = None,
        exclude_loggers: tuple[str, ...] = (),
    ) -> None:
        self._bus = bus
        self.service = service
        self._queue: queue.Queue[tuple[str, str | None]] = queue.Queue(maxsize=max_queue)
        self._batch_size = batch_size
        self._host = host or socket.gethostname()
        self.handler = _ShippingHandler(self, level, exclude_loggers)
        self._task: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()

    # -- producer side (any thread) ---------------------------------------------------------------
    def enqueue(self, line: str, exception_type: str | None) -> None:
        try:
            self._queue.put_nowait((line, exception_type))
        except queue.Full:
            LOGS_DROPPED.labels(self.service, "queue_full").inc()

    # -- conversion --------------------------------------------------------------------------------
    def to_event(self, line: str, exception_type: str | None) -> LogRecorded:
        data: dict[str, Any] = json.loads(line)
        message = str(data.get("message") or data.get("event") or "")
        level = _LEVELS.get(str(data.get("level", "info")).lower(), LogLevel.INFO)
        raw_ts = data.get("timestamp")
        timestamp = datetime.fromisoformat(raw_ts.replace("Z", "+00:00")) if raw_ts else datetime.now(UTC)
        attributes = {k: v for k, v in data.items() if k not in _RESERVED}
        stack = data.get("exception")
        return LogRecorded(
            timestamp=timestamp,
            service=self.service,
            level=level,
            message=message[:10_000],
            logger=(data.get("logger") or None),
            request_id=data.get("request_id"),
            trace_id=data.get("trace_id"),
            span_id=data.get("span_id"),
            exception_type=data.get("exception_type") or exception_type,
            stacktrace=stack[:20_000] if isinstance(stack, str) else None,
            host=self._host,
            attributes=attributes,
        )

    # -- consumer side (event loop) ----------------------------------------------------------------
    def install(self) -> None:
        logging.getLogger().addHandler(self.handler)

    def uninstall(self) -> None:
        logging.getLogger().removeHandler(self.handler)

    async def start(self) -> None:
        self.install()
        self._task = asyncio.create_task(self._run(), name=f"log-shipper-{self.service}")

    async def flush(self) -> int:
        """Publish everything currently queued. Returns the number of records shipped."""
        shipped = 0
        while True:
            try:
                line, exc_type = self._queue.get_nowait()
            except queue.Empty:
                return shipped
            try:
                event = self.to_event(line, exc_type)
            except (ValueError, ValidationError):
                LOGS_DROPPED.labels(self.service, "invalid").inc()
                continue
            try:
                await self._bus.publish(LOGS_RAW, event, key=self.service)
            except Exception:
                LOGS_DROPPED.labels(self.service, "publish_failed").inc()
                continue
            LOGS_SHIPPED.labels(self.service).inc()
            shipped += 1
            if shipped % self._batch_size == 0:
                await asyncio.sleep(0)  # let the app breathe during large backlogs

    async def _run(self) -> None:
        while not self._stopping.is_set():
            await self.flush()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), timeout=0.2)

    async def stop(self, timeout: float = 5.0) -> None:
        self.uninstall()
        self._stopping.set()
        if self._task is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._task, timeout)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self.flush(), timeout)

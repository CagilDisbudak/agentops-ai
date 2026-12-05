"""Graceful startup/shutdown orchestration for service resources and background workers."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from agentops.common.logging import get_logger

logger = get_logger(__name__)

Closer = Callable[[], Awaitable[object]]


@dataclass
class ResourceStack:
    """Registers async closers and runs them in reverse order with a shared grace period."""

    grace_seconds: float = 10.0
    _closers: list[tuple[str, Closer]] = field(default_factory=list)
    _tasks: list[asyncio.Task[object]] = field(default_factory=list)

    def push(self, name: str, closer: Closer) -> None:
        self._closers.append((name, closer))

    def spawn(self, name: str, coro: Awaitable[object]) -> asyncio.Task[object]:
        task: asyncio.Task[object] = asyncio.ensure_future(coro)
        task.set_name(name)
        self._tasks.append(task)
        return task

    async def aclose(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        for name, closer in reversed(self._closers):
            try:
                await asyncio.wait_for(closer(), timeout=self.grace_seconds)
                logger.info("resource_closed", resource=name)
            except Exception as exc:
                logger.warning("resource_close_failed", resource=name, error=str(exc))
        self._closers.clear()
        self._tasks.clear()

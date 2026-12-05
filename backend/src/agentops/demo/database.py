"""Database access for demo services, aware of the ``db_failure`` fault."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from agentops.common.db import Database
from agentops.common.errors import DependencyUnavailableError
from agentops.common.logging import get_logger
from agentops.demo.faults import FaultInjector, FaultType

logger = get_logger("agentops.demo.repository")

CONNECTION_ERRORS = (OperationalError, InterfaceError, OSError, TimeoutError)


class DatabaseUnavailableError(DependencyUnavailableError):
    code = "database_unavailable"


class FaultAwareDatabase:
    """Routes sessions to an unreachable database while ``db_failure`` is active.

    The resulting errors are genuine driver errors (connection refused), logged with their real
    exception type, exactly as an outage would produce them.
    """

    def __init__(self, primary: Database, *, failure_url: str, faults: FaultInjector) -> None:
        self.primary = primary
        self._failure_url = failure_url
        self._faults = faults
        self._broken: Database | None = None

    def _current(self) -> Database:
        if not self._faults.is_active(FaultType.DB_FAILURE):
            return self.primary
        if self._broken is None:
            self._broken = Database(self._failure_url, pool_size=1, max_overflow=0)
        return self._broken

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        database = self._current()
        try:
            async with database.session() as session:
                yield session
        except CONNECTION_ERRORS as exc:
            root = exc.orig if isinstance(exc, OperationalError | InterfaceError) and exc.orig else exc
            logger.error(
                f"Database connection failed: {type(root).__name__}: {str(root)[:300]}",
                exception_type=type(root).__name__,
                db_system="postgresql",
            )
            raise DatabaseUnavailableError("Database is unavailable") from exc

    async def ping(self) -> None:
        await self._current().ping()

    async def dispose(self) -> None:
        await self.primary.dispose()
        if self._broken is not None:
            await self._broken.dispose()

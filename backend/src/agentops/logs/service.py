"""Log collection use cases."""

from __future__ import annotations

from datetime import timedelta

from pydantic import ValidationError

from agentops.common.backoff import NonRetryableError
from agentops.common.db import Database, utcnow
from agentops.common.events import EventBus, EventEnvelope
from agentops.common.logging import get_logger
from agentops.contracts.events import LogIngested, LogRecorded
from agentops.contracts.topics import LOGS_INGESTED, LOGS_RAW
from agentops.logs.repository import LogRepository

logger = get_logger(__name__)


class LogIngestService:
    def __init__(self, db: Database, bus: EventBus) -> None:
        self._db = db
        self._bus = bus

    async def handle_raw(self, envelope: EventEnvelope) -> int | None:
        """Consumer of ``logs.raw``: persist, then announce ``log.ingested`` (new rows only)."""
        if envelope.event_type != LogRecorded.EVENT_TYPE:
            raise NonRetryableError(f"Unexpected event type {envelope.event_type}")
        try:
            record = envelope.payload(LogRecorded)
        except ValidationError as exc:
            raise NonRetryableError(f"Invalid log record: {exc.errors()[:3]}") from exc
        async with self._db.session() as session:
            entry_id = await LogRepository(session).insert_if_new(envelope.event_id, record)
        if entry_id is None:
            return None
        ingested = LogIngested(id=entry_id, **record.model_dump())
        await self._bus.publish(LOGS_INGESTED, ingested, key=record.service)
        return entry_id

    async def accept(self, records: list[LogRecorded]) -> int:
        """HTTP ingestion path: records join the same pipeline as Kafka producers."""
        for record in records:
            await self._bus.publish(LOGS_RAW, record, key=record.service)
        return len(records)

    async def enforce_retention(self, days: int) -> int:
        cutoff = utcnow() - timedelta(days=days)
        async with self._db.session() as session:
            deleted = await LogRepository(session).delete_older_than(cutoff)
        if deleted:
            logger.info("log_retention_applied", deleted=deleted, cutoff=cutoff.isoformat())
        return deleted

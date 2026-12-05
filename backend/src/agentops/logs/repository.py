"""Log persistence and queries (dialect-aware: PostgreSQL in production, SQLite in fast tests)."""

from __future__ import annotations

import base64
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, delete, func, literal_column, or_, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from agentops.common.errors import BadRequestError
from agentops.contracts.events import LogRecorded
from agentops.logs.models import LogEntry


@dataclass(frozen=True, slots=True)
class LogQuery:
    q: str | None = None
    services: list[str] = field(default_factory=list)
    levels: list[str] = field(default_factory=list)
    trace_id: str | None = None
    request_id: str | None = None
    exception_type: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    limit: int = 100
    cursor: str | None = None


def encode_cursor(entry: LogEntry) -> str:
    raw = json.dumps([entry.timestamp.isoformat(), entry.id]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        timestamp, entry_id = json.loads(base64.urlsafe_b64decode(padded))
        return datetime.fromisoformat(timestamp), int(entry_id)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise BadRequestError("Invalid cursor") from exc


class LogRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @property
    def dialect(self) -> str:
        return self.session.get_bind().dialect.name

    async def insert_if_new(self, event_id: uuid.UUID, record: LogRecorded) -> int | None:
        """Insert idempotently on ``event_id``. Returns the new row ID, or None for duplicates."""
        values: dict[str, Any] = {
            "event_id": event_id,
            "timestamp": record.timestamp,
            "service": record.service,
            "level": record.level.value,
            "message": record.message,
            "logger": record.logger,
            "request_id": record.request_id,
            "trace_id": record.trace_id,
            "span_id": record.span_id,
            "exception_type": record.exception_type,
            "stacktrace": record.stacktrace,
            "host": record.host,
            "attributes": record.attributes,
        }
        insert = postgresql.insert if self.dialect == "postgresql" else sqlite.insert
        stmt = (
            insert(LogEntry).values(**values).on_conflict_do_nothing(index_elements=["event_id"]).returning(LogEntry.id)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get(self, entry_id: int) -> LogEntry | None:
        return await self.session.get(LogEntry, entry_id)

    def _text_match(self, q: str) -> ColumnElement[bool]:
        if self.dialect == "postgresql":
            vector = func.to_tsvector(literal_column("'simple'"), LogEntry.message)
            return or_(
                vector.op("@@")(func.plainto_tsquery(literal_column("'simple'"), q)),
                LogEntry.exception_type.ilike(f"%{q}%"),
            )
        pattern = f"%{q}%"
        return or_(LogEntry.message.ilike(pattern), LogEntry.exception_type.ilike(pattern))

    def _conditions(self, query: LogQuery) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = []
        if query.q:
            conditions.append(self._text_match(query.q))
        if query.services:
            conditions.append(LogEntry.service.in_(query.services))
        if query.levels:
            conditions.append(LogEntry.level.in_([level.upper() for level in query.levels]))
        if query.trace_id:
            conditions.append(LogEntry.trace_id == query.trace_id)
        if query.request_id:
            conditions.append(LogEntry.request_id == query.request_id)
        if query.exception_type:
            conditions.append(LogEntry.exception_type == query.exception_type)
        if query.start:
            conditions.append(LogEntry.timestamp >= query.start)
        if query.end:
            conditions.append(LogEntry.timestamp <= query.end)
        return conditions

    async def search(self, query: LogQuery) -> tuple[list[LogEntry], str | None]:
        conditions = self._conditions(query)
        if query.cursor:
            cursor_ts, cursor_id = decode_cursor(query.cursor)
            conditions.append(
                or_(
                    LogEntry.timestamp < cursor_ts,
                    and_(LogEntry.timestamp == cursor_ts, LogEntry.id < cursor_id),
                )
            )
        stmt = (
            select(LogEntry)
            .where(*conditions)
            .order_by(LogEntry.timestamp.desc(), LogEntry.id.desc())
            .limit(query.limit + 1)
        )
        rows = list((await self.session.execute(stmt)).scalars())
        next_cursor = encode_cursor(rows[query.limit - 1]) if len(rows) > query.limit else None
        return rows[: query.limit], next_cursor

    def _minute_bucket(self) -> ColumnElement[Any]:
        if self.dialect == "postgresql":
            return func.date_trunc("minute", LogEntry.timestamp)
        return func.strftime("%Y-%m-%dT%H:%M:00+00:00", LogEntry.timestamp)

    async def counts(self, since: datetime, services: list[str]) -> dict[str, Any]:
        base = [LogEntry.timestamp >= since]
        if services:
            base.append(LogEntry.service.in_(services))
        by_level = await self.session.execute(
            select(LogEntry.level, func.count()).where(*base).group_by(LogEntry.level)
        )
        by_service = await self.session.execute(
            select(LogEntry.service, LogEntry.level, func.count())
            .where(*base)
            .group_by(LogEntry.service, LogEntry.level)
        )
        bucket = self._minute_bucket().label("bucket")
        series = await self.session.execute(
            select(bucket, LogEntry.level, func.count()).where(*base).group_by(bucket, LogEntry.level).order_by(bucket)
        )
        services_out: dict[str, dict[str, int]] = {}
        for service, level, count in by_service:
            services_out.setdefault(service, {})[level] = count
        buckets: dict[str, dict[str, int]] = {}
        for bucket_value, level, count in series:
            key = bucket_value.isoformat() if isinstance(bucket_value, datetime) else str(bucket_value)
            buckets.setdefault(key, {})[level] = count
        return {
            "by_level": {level: count for level, count in by_level},
            "by_service": services_out,
            "series": [{"minute": minute, "counts": counts} for minute, counts in buckets.items()],
        }

    async def delete_older_than(self, cutoff: datetime) -> int:
        result = await self.session.execute(delete(LogEntry).where(LogEntry.timestamp < cutoff))
        return int(getattr(result, "rowcount", 0) or 0)

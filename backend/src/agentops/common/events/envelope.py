"""Event envelope shared by all Kafka messages."""

from __future__ import annotations

from datetime import datetime
from typing import Any, TypeVar
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from agentops.common.backoff import NonRetryableError
from agentops.common.context import get_correlation_id
from agentops.common.db import utcnow
from agentops.contracts.events import EventPayload

P = TypeVar("P", bound=EventPayload)


class EventEnvelope(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: UUID = Field(default_factory=uuid4)
    event_type: str = Field(min_length=1, max_length=100)
    event_version: int = Field(default=1, ge=1)
    occurred_at: datetime = Field(default_factory=utcnow)
    producer: str
    correlation_id: str | None = None
    key: str | None = None
    data: dict[str, Any]

    @classmethod
    def wrap(
        cls,
        payload: EventPayload,
        *,
        producer: str,
        key: str | None = None,
        correlation_id: str | None = None,
    ) -> EventEnvelope:
        return cls(
            event_type=payload.EVENT_TYPE,
            event_version=payload.EVENT_VERSION,
            producer=producer,
            key=key,
            correlation_id=correlation_id or get_correlation_id(),
            data=payload.model_dump(mode="json"),
        )

    def payload(self, model: type[P]) -> P:
        """Parse ``data`` into ``model``. Mismatches are not retryable (they go to the DLQ)."""
        if self.event_type != model.EVENT_TYPE:
            raise NonRetryableError(f"Expected {model.EVENT_TYPE}, got {self.event_type}")
        if self.event_version > model.EVENT_VERSION:
            raise NonRetryableError(
                f"Unsupported version {self.event_version} for {self.event_type} (max {model.EVENT_VERSION})"
            )
        return model.model_validate(self.data)

    def to_bytes(self) -> bytes:
        return self.model_dump_json().encode("utf-8")

    @classmethod
    def from_bytes(cls, raw: bytes) -> EventEnvelope:
        return cls.model_validate_json(raw)

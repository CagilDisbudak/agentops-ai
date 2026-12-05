"""Audit emission helper used by every service (persisted by the auth service)."""

from __future__ import annotations

from typing import Any, Literal

from agentops.common.db import utcnow
from agentops.common.events.bus import EventBus
from agentops.common.logging import get_logger
from agentops.common.security.principal import Principal
from agentops.contracts.events import AuditOutcome, AuditRecorded
from agentops.contracts.topics import AUDIT_EVENTS

logger = get_logger(__name__)

ActorType = Literal["user", "service", "agent", "system"]
_SENSITIVE_KEYS = frozenset({"password", "secret", "token", "api_key", "authorization", "client_secret"})


def redact(details: dict[str, Any]) -> dict[str, Any]:
    """Remove secrets from audit details (recursively)."""
    clean: dict[str, Any] = {}
    for key, value in details.items():
        if any(marker in key.lower() for marker in _SENSITIVE_KEYS):
            clean[key] = "***"
        elif isinstance(value, dict):
            clean[key] = redact(value)
        else:
            clean[key] = value
    return clean


class AuditEmitter:
    def __init__(self, bus: EventBus, *, source_service: str) -> None:
        self._bus = bus
        self._source = source_service

    async def emit(
        self,
        action: str,
        *,
        outcome: AuditOutcome = AuditOutcome.SUCCESS,
        principal: Principal | None = None,
        actor_type: ActorType | None = None,
        actor_id: str | None = None,
        actor_name: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> None:
        resolved_type: ActorType = actor_type or ("system" if principal is None else principal.actor_type)  # type: ignore[assignment]
        event = AuditRecorded(
            occurred_at=utcnow(),
            actor_type=resolved_type,
            actor_id=actor_id or (principal.subject if principal else None),
            actor_name=actor_name or (principal.display_name if principal else None),
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,
            details=redact(details or {}),
            ip_address=ip_address,
            source_service=self._source,
        )
        try:
            await self._bus.publish(AUDIT_EVENTS, event, key=event.actor_id or "system")
        except Exception as exc:
            # Audit must never break the request path, but losing it must be visible.
            logger.error("audit_emit_failed", action=action, error=str(exc))

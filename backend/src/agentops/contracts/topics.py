"""Kafka topic names. Keep in sync with docs/events.md and the kafka-init container."""

from __future__ import annotations

from typing import Final

LOGS_RAW: Final = "logs.raw"
LOGS_INGESTED: Final = "logs.ingested"
METRICS_SNAPSHOTS: Final = "metrics.snapshots"
SERVICES_HEALTH: Final = "services.health"
INCIDENTS_EVENTS: Final = "incidents.events"
APPROVALS_EVENTS: Final = "approvals.events"
AGENT_EVENTS: Final = "agent.events"
REMEDIATION_EVENTS: Final = "remediation.events"
NOTIFICATIONS_EVENTS: Final = "notifications.events"
AUDIT_EVENTS: Final = "audit.events"
DEMO_ORDERS: Final = "demo.orders"

ALL_TOPICS: Final[tuple[str, ...]] = (
    LOGS_RAW,
    LOGS_INGESTED,
    METRICS_SNAPSHOTS,
    SERVICES_HEALTH,
    INCIDENTS_EVENTS,
    APPROVALS_EVENTS,
    AGENT_EVENTS,
    REMEDIATION_EVENTS,
    NOTIFICATIONS_EVENTS,
    AUDIT_EVENTS,
    DEMO_ORDERS,
)

DLQ_SUFFIX: Final = ".dlq"


def dlq_topic(topic: str) -> str:
    return f"{topic}{DLQ_SUFFIX}"

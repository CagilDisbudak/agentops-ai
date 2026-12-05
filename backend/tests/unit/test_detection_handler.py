"""The detector's event handler skips logs and metric snapshots that are too old to describe the present."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

from agentops.common.events import EventEnvelope
from agentops.contracts.events import MetricsSnapshot
from agentops.incidents.config import IncidentSettings
from agentops.incidents.main import IncidentContainer, detection_handler

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


class RecordingEngine:
    def __init__(self) -> None:
        self.snapshots: list[MetricsSnapshot] = []

    async def on_snapshot(self, snapshot: MetricsSnapshot) -> tuple[list[Any], list[Any]]:
        self.snapshots.append(snapshot)
        return [], []


def handler(max_age: int) -> tuple[Any, RecordingEngine]:
    engine = RecordingEngine()
    container = SimpleNamespace(settings=IncidentSettings(max_event_age_seconds=max_age), engine=engine, manager=None)
    return detection_handler(cast(IncidentContainer, container), clock=lambda: NOW), engine


def snapshot_at(when: datetime) -> EventEnvelope:
    return EventEnvelope.wrap(MetricsSnapshot(service="payment-service", timestamp=when, up=False), producer="tests")


async def test_snapshots_older_than_the_limit_are_skipped() -> None:
    handle, engine = handler(300)
    await handle(snapshot_at(NOW - timedelta(minutes=20)))
    await handle(snapshot_at(NOW - timedelta(seconds=30)))
    assert [s.timestamp for s in engine.snapshots] == [NOW - timedelta(seconds=30)]


async def test_the_age_check_can_be_switched_off() -> None:
    handle, engine = handler(0)
    await handle(snapshot_at(NOW - timedelta(hours=3)))
    assert len(engine.snapshots) == 1

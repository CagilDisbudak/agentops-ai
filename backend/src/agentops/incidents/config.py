from __future__ import annotations

from functools import lru_cache

from pydantic import Field

from agentops.common.config import BaseServiceSettings


class IncidentSettings(BaseServiceSettings):
    service_name: str = "incident-service"
    detector_consumer_group: str = "incident-service.detector"

    #: Signals for a service (or a direct dependency/dependent) attach to an active incident whose last
    #: signal is more recent than this window.
    correlation_window_seconds: int = Field(default=600, ge=30, le=24 * 3600)
    #: After an incident is resolved, error-rate / latency breaches on related services that started before the
    #: resolution are treated as the tail of the rate window for this long (0 disables). Must cover the metrics
    #: rate window plus the rules' consecutive checks.
    settle_seconds: int = Field(default=120, ge=0, le=3600)
    max_evidence_per_incident: int = Field(default=100, ge=1, le=10_000)
    #: Logs and metric snapshots older than this are not evaluated. After an outage the detector catches up on a
    #: backlog; replaying it would open incidents for problems that are long over (0 disables the check).
    max_event_age_seconds: int = Field(default=300, ge=0, le=24 * 3600)
    rules_cache_seconds: float = Field(default=15.0, ge=0)

    #: How long an approval request stays decidable / executable before it expires.
    approval_ttl_seconds: int = Field(default=1800, ge=60, le=24 * 3600)
    approval_sweep_interval_seconds: float = Field(default=30.0, ge=1, le=3600)

    metrics_service_url: str = "http://metrics-service:8003"
    topology_cache_seconds: float = Field(default=60.0, ge=0)


@lru_cache
def get_settings() -> IncidentSettings:
    return IncidentSettings()

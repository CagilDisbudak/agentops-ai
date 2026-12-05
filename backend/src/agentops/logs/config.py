from __future__ import annotations

from functools import lru_cache

from pydantic import Field

from agentops.common.config import BaseServiceSettings


class LogSettings(BaseServiceSettings):
    service_name: str = "log-service"
    consumer_group: str = "log-service"
    retention_days: int = Field(default=7, ge=1, le=365)
    retention_interval_seconds: float = Field(default=3600, gt=0)
    max_ingest_batch: int = Field(default=500, ge=1, le=5000)


@lru_cache
def get_settings() -> LogSettings:
    return LogSettings()

"""Service registry and metric samples (schema ``metrics``)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Float, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from agentops.common.db import Base, JSONType, utcnow


class ServiceRecord(Base):
    __tablename__ = "services"
    __table_args__ = {"schema": "metrics"}

    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(200))
    base_url: Mapped[str] = mapped_column(String(500))
    kind: Mapped[str] = mapped_column(String(20), default="platform")
    version: Mapped[str | None] = mapped_column(String(50), default=None)
    dependencies: Mapped[list[str]] = mapped_column(JSONType, default=list)
    status: Mapped[str] = mapped_column(String(20), default="unknown")
    status_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    last_seen_at: Mapped[datetime | None] = mapped_column(default=None)
    last_status_change_at: Mapped[datetime | None] = mapped_column(default=None)
    latest_metrics: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    latest_metrics_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class MetricSample(Base):
    __tablename__ = "metric_samples"
    __table_args__ = (
        Index("ix_metric_samples_service_metric_timestamp", "service", "metric", "timestamp"),
        Index("ix_metric_samples_timestamp", "timestamp"),
        {"schema": "metrics"},
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    service: Mapped[str] = mapped_column(String(100))
    metric: Mapped[str] = mapped_column(String(50))
    value: Mapped[float] = mapped_column(Float)
    timestamp: Mapped[datetime]

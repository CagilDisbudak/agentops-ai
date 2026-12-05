from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from pydantic import Field

from agentops.common.config import BaseServiceSettings


@dataclass(frozen=True, slots=True)
class MonitoredService:
    name: str
    base_url: str


@dataclass(frozen=True, slots=True)
class LagTarget:
    service: str
    group: str
    topic: str


class MetricsSettings(BaseServiceSettings):
    service_name: str = "metrics-service"

    #: ``name=url`` pairs of services to monitor.
    monitored_services: str = (
        "user-service=http://user-service:9001,order-service=http://order-service:9002,"
        "payment-service=http://payment-service:9003,inventory-service=http://inventory-service:9004,"
        "api-gateway=http://api-gateway:8000,auth-service=http://auth-service:8001,"
        "log-service=http://log-service:8002,incident-service=http://incident-service:8004,"
        "agent-service=http://agent-service:8005,rag-service=http://rag-service:8006,"
        "mcp-server=http://mcp-server:8007,notification-service=http://notification-service:8008"
    )
    #: ``service=consumer_group:topic`` pairs whose Kafka lag is measured.
    consumer_lag_targets: str = "inventory-service=demo-inventory:demo.orders,log-service=log-service:logs.raw"

    prometheus_url: str = "http://prometheus:9090"
    collect_interval_seconds: float = Field(default=15.0, ge=1)
    probe_timeout_seconds: float = Field(default=3.0, gt=0)
    rate_window: str = Field(default="1m", pattern=r"^\d+[smh]$")
    sample_retention_hours: int = Field(default=72, ge=1)

    @property
    def services(self) -> list[MonitoredService]:
        result = []
        for pair in self.monitored_services.split(","):
            if "=" in pair:
                name, url = pair.split("=", 1)
                result.append(MonitoredService(name.strip(), url.strip().rstrip("/")))
        return result

    @property
    def lag_targets(self) -> list[LagTarget]:
        result = []
        for pair in self.consumer_lag_targets.split(","):
            if "=" in pair and ":" in pair:
                service, rest = pair.split("=", 1)
                group, topic = rest.split(":", 1)
                result.append(LagTarget(service.strip(), group.strip(), topic.strip()))
        return result


@lru_cache
def get_settings() -> MetricsSettings:
    return MetricsSettings()

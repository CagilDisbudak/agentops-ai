from __future__ import annotations

from functools import lru_cache

from pydantic import Field

from agentops.common.config import BaseServiceSettings
from agentops.common.net import Network, parse_networks


class GatewaySettings(BaseServiceSettings):
    service_name: str = "api-gateway"
    #: The gateway is the edge; set to 1+ when running behind an ingress/load balancer you control.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5)
    #: Proxies allowed to set X-Forwarded-For (comma-separated CIDRs, e.g. the dashboard's nginx). Empty: any peer.
    trusted_proxy_networks: str = ""

    auth_service_url: str = "http://auth-service:8001"
    log_service_url: str = "http://log-service:8002"
    metrics_service_url: str = "http://metrics-service:8003"
    incident_service_url: str = "http://incident-service:8004"
    agent_service_url: str = "http://agent-service:8005"
    rag_service_url: str = "http://rag-service:8006"
    mcp_server_url: str = "http://mcp-server:8007"
    notification_service_url: str = "http://notification-service:8008"
    #: ``name=url`` pairs for fault-injection routing (``/api/v1/demo/{name}/...``).
    demo_services: str = (
        "user-service=http://user-service:9001,order-service=http://order-service:9002,"
        "payment-service=http://payment-service:9003,inventory-service=http://inventory-service:9004"
    )

    proxy_timeout_seconds: float = Field(default=60.0, gt=0)
    proxy_connect_timeout_seconds: float = Field(default=3.0, gt=0)
    max_request_body_bytes: int = Field(default=25 * 1024 * 1024, gt=0)

    rate_limit_anonymous_per_minute: int = Field(default=120, ge=1)
    rate_limit_authenticated_per_minute: int = Field(default=1200, ge=1)

    ws_heartbeat_seconds: float = Field(default=20.0, gt=0)
    ws_max_connections: int = Field(default=500, ge=1)
    ws_max_connections_per_user: int = Field(default=20, ge=1)
    ws_queue_size: int = Field(default=1000, ge=10)
    ws_auth_timeout_seconds: float = Field(default=5.0, gt=0)

    @property
    def demo_service_map(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for pair in self.demo_services.split(","):
            if "=" in pair:
                name, url = pair.split("=", 1)
                mapping[name.strip()] = url.strip().rstrip("/")
        return mapping

    @property
    def proxy_networks(self) -> tuple[Network, ...]:
        return parse_networks(self.trusted_proxy_networks)


@lru_cache
def get_settings() -> GatewaySettings:
    return GatewaySettings()

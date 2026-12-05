from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr

from agentops.common.config import BaseServiceSettings


class McpSettings(BaseServiceSettings):
    service_name: str = "mcp-server"

    log_service_url: str = "http://log-service:8002"
    metrics_service_url: str = "http://metrics-service:8003"
    incident_service_url: str = "http://incident-service:8004"
    rag_service_url: str = "http://rag-service:8006"

    tool_timeout_seconds: float = Field(default=20.0, gt=0, le=300)
    #: Restarts wait for the container / rollout, so they get a longer budget.
    action_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    max_log_lines: int = Field(default=200, ge=10, le=2000)

    #: Container runtime the remediation and pod tools act on. ``none`` disables them with a clear error.
    runtime: Literal["docker", "kubernetes", "none"] = "none"
    #: Docker Engine API, reached through a socket proxy that only allows container listing, logs and restarts.
    docker_url: str = "http://docker-socket-proxy:2375"
    compose_project: str = "agentops"
    kubernetes_api_url: str = "https://kubernetes.default.svc"
    kubernetes_namespace: str = "agentops"
    kubernetes_label_selector: str = "app.kubernetes.io/part-of=agentops"
    kubernetes_token_file: str = "/var/run/secrets/kubernetes.io/serviceaccount/token"  # noqa: S105 - a path
    kubernetes_ca_file: str = "/var/run/secrets/kubernetes.io/serviceaccount/ca.crt"
    #: Services the write tools may act on; anything else is refused before any API call.
    remediation_allowlist: str = "user-service,order-service,payment-service,inventory-service"
    max_replicas: int = Field(default=10, ge=1, le=50)

    github_api_url: str = "https://api.github.com"
    github_token: SecretStr | None = None
    #: Repositories the GitHub tools may use (``owner/name``, comma-separated); the first is the default.
    github_repositories: str = ""
    github_issue_label: str = "agentops"

    @property
    def allowlist(self) -> frozenset[str]:
        return frozenset(s.strip() for s in self.remediation_allowlist.split(",") if s.strip())

    @property
    def repositories(self) -> tuple[str, ...]:
        return tuple(r.strip() for r in self.github_repositories.split(",") if r.strip())


@lru_cache
def get_settings() -> McpSettings:
    return McpSettings()

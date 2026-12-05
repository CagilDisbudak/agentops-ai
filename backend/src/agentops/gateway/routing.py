"""Gateway route table: maps public paths to upstream services."""

from __future__ import annotations

from dataclasses import dataclass

from agentops.gateway.config import GatewaySettings

#: Endpoints reachable without an access token (they implement their own protection).
PUBLIC_PATHS: frozenset[str] = frozenset(
    {
        "/api/v1/auth/login",
        "/api/v1/auth/refresh",
        "/api/v1/auth/logout",
        "/api/v1/auth/service-token",
    }
)


@dataclass(frozen=True, slots=True)
class Route:
    prefix: str
    upstream: str
    name: str


@dataclass(frozen=True, slots=True)
class ResolvedRoute:
    name: str
    url: str
    public: bool


class RouteTable:
    def __init__(self, routes: list[Route], demo_upstreams: dict[str, str]) -> None:
        # Longest prefix first so more specific routes win.
        self._routes = sorted(routes, key=lambda r: len(r.prefix), reverse=True)
        self._demo = demo_upstreams

    @classmethod
    def from_settings(cls, settings: GatewaySettings) -> RouteTable:
        s = settings
        table = [
            ("/api/v1/auth", s.auth_service_url, "auth-service"),
            ("/api/v1/users", s.auth_service_url, "auth-service"),
            ("/api/v1/audit", s.auth_service_url, "auth-service"),
            ("/api/v1/logs", s.log_service_url, "log-service"),
            ("/api/v1/services", s.metrics_service_url, "metrics-service"),
            ("/api/v1/metrics", s.metrics_service_url, "metrics-service"),
            ("/api/v1/incidents", s.incident_service_url, "incident-service"),
            ("/api/v1/approvals", s.incident_service_url, "incident-service"),
            ("/api/v1/rules", s.incident_service_url, "incident-service"),
            ("/api/v1/reports", s.incident_service_url, "incident-service"),
            ("/api/v1/agent", s.agent_service_url, "agent-service"),
            ("/api/v1/knowledge", s.rag_service_url, "rag-service"),
            ("/api/v1/mcp", s.mcp_server_url, "mcp-server"),
            ("/api/v1/notifications", s.notification_service_url, "notification-service"),
        ]
        routes = [Route(prefix, url.rstrip("/"), name) for prefix, url, name in table]
        return cls(routes, settings.demo_service_map)

    @property
    def demo_services(self) -> dict[str, str]:
        return dict(self._demo)

    def resolve(self, path: str) -> ResolvedRoute | None:
        if ".." in path.split("/"):
            return None
        if path.startswith("/api/v1/demo/"):
            return self._resolve_demo(path)
        for route in self._routes:
            if path == route.prefix or path.startswith(route.prefix + "/"):
                return ResolvedRoute(route.name, f"{route.upstream}{path}", path in PUBLIC_PATHS)
        return None

    def _resolve_demo(self, path: str) -> ResolvedRoute | None:
        # /api/v1/demo/{service}/{rest} -> {service_url}/admin/{rest}
        parts = path.removeprefix("/api/v1/demo/").split("/", 1)
        if len(parts) != 2 or not parts[1]:
            return None
        service, rest = parts
        upstream = self._demo.get(service)
        if upstream is None:
            return None
        return ResolvedRoute(service, f"{upstream}/admin/{rest}", public=False)

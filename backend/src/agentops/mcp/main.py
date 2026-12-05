"""MCP server composition root: Streamable HTTP endpoint, tool registry API and the stdio runner."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
from fastapi import APIRouter, Depends, FastAPI, Request
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from agentops import __version__
from agentops.common.app import create_app
from agentops.common.audit import AuditEmitter
from agentops.common.errors import AppError, AuthenticationError, PermissionDeniedError, problem_response
from agentops.common.events import EventBus, InMemoryEventBus, KafkaEventBus
from agentops.common.http import ServiceClient, ServiceTokenProvider
from agentops.common.lifecycle import ResourceStack
from agentops.common.logging import configure_logging, get_logger
from agentops.common.security.principal import Principal, require_permissions
from agentops.common.security.rbac import Permission
from agentops.common.security.tokens import TokenClaims, TokenType
from agentops.mcp.catalog import ToolContext
from agentops.mcp.config import McpSettings, get_settings
from agentops.mcp.executor import ApprovalClient, ToolExecutor
from agentops.mcp.github import GitHubClient
from agentops.mcp.runtime import DockerRuntime, KubernetesRuntime, NoRuntime, RuntimeAdapter
from agentops.mcp.server import build_server, http_context
from agentops.mcp.tools.actions import build_action_tools
from agentops.mcp.tools.platform import PlatformClients, build_platform_tools

logger = get_logger(__name__)
MCP_PATH = "/api/v1/mcp"


@dataclass
class McpContainer:
    settings: McpSettings
    bus: EventBus
    audit: AuditEmitter
    executor: ToolExecutor
    runtime: RuntimeAdapter
    closers: list[Callable[[], Awaitable[Any]]] = field(default_factory=list)


def build_runtime(settings: McpSettings, transport: httpx.AsyncBaseTransport | None = None) -> RuntimeAdapter:
    if settings.runtime == "docker":
        http = httpx.AsyncClient(base_url=settings.docker_url, timeout=30.0, transport=transport)
        return DockerRuntime(http, project=settings.compose_project, allowlist=settings.allowlist)
    if settings.runtime == "kubernetes":
        http = httpx.AsyncClient(
            base_url=settings.kubernetes_api_url, timeout=30.0, transport=transport, verify=settings.kubernetes_ca_file
        )
        return KubernetesRuntime(
            http,
            namespace=settings.kubernetes_namespace,
            label_selector=settings.kubernetes_label_selector,
            allowlist=settings.allowlist,
            token_file=settings.kubernetes_token_file,
        )
    return NoRuntime()


def build_container(
    settings: McpSettings,
    *,
    bus: EventBus | None = None,
    platform: PlatformClients | None = None,
    incidents: ServiceClient | None = None,
    approvals: ApprovalClient | None = None,
    runtime: RuntimeAdapter | None = None,
    github_http: httpx.AsyncClient | None = None,
) -> McpContainer:
    bus = bus or (
        KafkaEventBus(settings.service_name, bootstrap_servers=settings.kafka_bootstrap_servers)
        if settings.kafka_enabled
        else InMemoryEventBus(settings.service_name)
    )
    timeout = settings.tool_timeout_seconds
    platform = platform or PlatformClients(
        logs=ServiceClient(settings.log_service_url, timeout=timeout),
        metrics=ServiceClient(settings.metrics_service_url, timeout=timeout),
        incidents=ServiceClient(settings.incident_service_url, timeout=timeout),
        knowledge=ServiceClient(settings.rag_service_url, timeout=timeout),
    )
    incidents = incidents or ServiceClient(settings.incident_service_url, timeout=timeout)
    if approvals is None and settings.service_client_id and settings.service_client_secret:
        tokens = ServiceTokenProvider(
            auth_url=settings.auth_service_url,
            client_id=settings.service_client_id,
            client_secret=settings.service_client_secret.get_secret_value(),
            scopes=[Permission.APPROVALS_VALIDATE.value],
        )
        approvals = ApprovalClient(ServiceClient(settings.incident_service_url, token_provider=tokens, timeout=timeout))
    if approvals is None:
        logger.warning("approval_checks_unavailable", reason="SERVICE_CLIENT_ID/SECRET not configured")
    runtime = runtime or build_runtime(settings)
    github = GitHubClient(
        github_http or httpx.AsyncClient(timeout=20.0),
        api_url=settings.github_api_url,
        token=settings.github_token,
        repositories=settings.repositories,
        issue_label=settings.github_issue_label,
    )
    audit = AuditEmitter(bus, source_service=settings.service_name)
    tools = build_platform_tools(platform) + build_action_tools(
        runtime=runtime,
        github=github,
        incidents=incidents,
        max_log_lines=settings.max_log_lines,
        max_replicas=settings.max_replicas,
        action_timeout=settings.action_timeout_seconds,
    )
    executor = ToolExecutor(tools, audit=audit, approvals=approvals, timeout_seconds=timeout)
    closers: list[Callable[[], Awaitable[Any]]] = [platform.aclose, incidents.aclose, runtime.aclose, github.aclose]
    if approvals is not None:
        closers.append(approvals.aclose)
    return McpContainer(settings=settings, bus=bus, audit=audit, executor=executor, runtime=runtime, closers=closers)


class McpHttpEndpoint:
    """Authenticates the bearer token, then hands the request to the MCP session manager.

    The principal and the raw token travel in the ASGI scope state; the SDK builds the handler's request object
    from the same scope, so tools see exactly the identity that was verified here.
    """

    def __init__(self, session_manager: StreamableHTTPSessionManager) -> None:
        self._manager = session_manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        app = scope["app"]
        try:
            header = next((v.decode() for k, v in scope["headers"] if k == b"authorization"), "")
            scheme, _, token = header.partition(" ")
            if scheme.lower() != "bearer" or not token:
                raise AuthenticationError("Missing bearer token")
            claims = app.state.token_codec.decode(token, allowed_types={TokenType.ACCESS, TokenType.SERVICE})
            principal = Principal.from_claims(claims)
            if not principal.has(Permission.MCP_READ) and not principal.has(Permission.MCP_WRITE):
                raise PermissionDeniedError("The MCP endpoint needs the mcp:read or mcp:write scope")
        except AppError as exc:
            response = problem_response(
                status=exc.status_code, title=exc.title, detail=exc.detail, code=exc.code, headers=exc.headers
            )
            await response(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        state["principal"], state["bearer"] = principal, token
        await self._manager.handle_request(scope, receive, send)


router = APIRouter(prefix=MCP_PATH, tags=["mcp"])


@router.get("/tools", summary="Tool registry: name, schema, access class, scope and approval requirement")
async def list_tools(
    request: Request, _: Principal = Depends(require_permissions(Permission.MCP_READ))
) -> dict[str, Any]:
    container: McpContainer = request.app.state.container
    return {
        "runtime": container.runtime.name,
        "transports": ["streamable-http", "stdio"],
        "endpoint": MCP_PATH,
        "tools": [tool.describe() for tool in container.executor.list_tools()],
    }


def create_mcp_app(
    settings: McpSettings | None = None,
    *,
    container_factory: Callable[[McpSettings], McpContainer] = build_container,
) -> FastAPI:
    settings = settings or get_settings()
    holder: dict[str, StreamableHTTPSessionManager] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = container_factory(settings)
        app.state.container = container
        server = build_server(container.executor, http_context, version=__version__)
        # Stateless + JSON responses: every request is self-contained, so replicas need no session affinity
        # and the gateway can proxy it like any other API call.
        manager = StreamableHTTPSessionManager(app=server, stateless=True, json_response=True)
        holder["manager"] = manager
        stack = ResourceStack(grace_seconds=settings.shutdown_grace_seconds)
        for index, closer in enumerate(container.closers):
            stack.push(f"client-{index}", closer)
        await container.bus.start()
        stack.push("event-bus", container.bus.stop)
        if settings.kafka_enabled:
            app.state.health_checks["kafka"] = container.bus.check_ready
        logger.info(
            "service_started", runtime=container.runtime.name, tools=[t.name for t in container.executor.list_tools()]
        )
        try:
            async with manager.run():
                yield
        finally:
            app.state.shutting_down = True
            await stack.aclose()
            logger.info("service_stopped")

    app = create_app(
        settings,
        title="AgentOps MCP Server",
        description="Model Context Protocol server (Streamable HTTP at /api/v1/mcp, stdio via "
        "`python -m agentops.mcp --stdio`) with read/write scopes, approval enforcement and audit.",
        lifespan=lifespan,
    )
    app.state.service_info = {
        "dependencies": ["kafka", "incident-service", "log-service", "metrics-service", "rag-service", "auth-service"]
    }

    class LazyEndpoint:
        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            await McpHttpEndpoint(holder["manager"])(scope, receive, send)

    app.include_router(router)
    app.router.routes.append(Route(MCP_PATH, endpoint=LazyEndpoint(), methods=["GET", "POST", "DELETE"]))
    return app


# -- stdio ---------------------------------------------------------------------------------------------
def stdio_context_resolver(
    tokens: ServiceTokenProvider,
) -> Callable[[ServerRequestContext[Any, Any]], Awaitable[ToolContext]]:
    """stdio has no HTTP request: the process acts as the configured service client.

    The token is fetched from the auth service by this process, so its claims are read without re-verifying the
    signature (no signing key is distributed to local machines); every platform service still verifies it.
    """

    async def resolve(ctx: ServerRequestContext[Any, Any]) -> ToolContext:
        token = await tokens.get_token()
        claims = TokenClaims.model_validate(jwt.decode(token, options={"verify_signature": False}))
        return ToolContext(principal=Principal.from_claims(claims), bearer=token)

    return resolve


async def run_stdio(settings: McpSettings) -> None:
    from mcp.server.stdio import stdio_server

    configure_logging(settings.service_name, settings.log_level, json=settings.log_json)
    if not (settings.service_client_id and settings.service_client_secret):
        raise SystemExit("stdio mode needs SERVICE_CLIENT_ID and SERVICE_CLIENT_SECRET of an AgentOps service client")
    tokens = ServiceTokenProvider(
        auth_url=settings.auth_service_url,
        client_id=settings.service_client_id,
        client_secret=settings.service_client_secret.get_secret_value(),
    )
    container = build_container(settings)
    server: Server[Any] = build_server(container.executor, stdio_context_resolver(tokens), version=__version__)
    await container.bus.start()
    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())
    finally:
        await container.bus.stop()
        for closer in container.closers:
            await closer()

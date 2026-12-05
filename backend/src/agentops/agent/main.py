"""AI agent service composition root."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from redis.asyncio import Redis

from agentops.agent import (
    models,  # noqa: F401 - register ORM models
    reasoning,
)
from agentops.agent.api import router
from agentops.agent.config import AgentSettings, get_settings
from agentops.agent.incident_client import HttpIncidentGateway
from agentops.agent.mcp_tools import McpToolProvider
from agentops.agent.provider_settings import ProviderSettingsStore, SwitchableProvider, secret_box_for
from agentops.agent.runs import RunService
from agentops.agent.workflow import IncidentGateway, InvestigationWorkflow
from agentops.common.app import create_app
from agentops.common.db import Database
from agentops.common.errors import ConflictError
from agentops.common.events import (
    EventBus,
    EventEnvelope,
    EventProcessor,
    InMemoryEventBus,
    KafkaConsumerWorker,
    KafkaEventBus,
    RetryPolicy,
)
from agentops.common.http import ServiceClient, ServiceTokenProvider
from agentops.common.lifecycle import ResourceStack
from agentops.common.logging import get_logger
from agentops.common.redis import RedisIdempotencyStore, create_redis
from agentops.contracts.events import SEVERITY_RANK, ApprovalDecided, IncidentCreated, Severity
from agentops.contracts.topics import APPROVALS_EVENTS, INCIDENTS_EVENTS
from agentops.llm.base import LLMProvider
from agentops.llm.config import build_provider
from agentops.llm.providers import MockProvider
from agentops.tools.registry import ToolProvider

logger = get_logger(__name__)

#: ``mcp:*`` authorise the MCP calls; the platform scopes are needed because the MCP server forwards the agent's
#: token to the owning services, which apply their own RBAC. ``mcp:write`` lets the agent execute actions a human
#: approved (the MCP server still requires the matching approval); write tools are never offered to the model.
AGENT_SCOPES = [
    "mcp:read",
    "mcp:write",
    "incidents:read",
    "incidents:write",
    "logs:read",
    "metrics:read",
    "services:read",
    "knowledge:read",
]


@dataclass
class AgentContainer:
    settings: AgentSettings
    db: Database
    redis: Redis
    bus: EventBus
    llm: LLMProvider
    tools: ToolProvider
    incidents: IncidentGateway
    workflow: InvestigationWorkflow
    runs: RunService | None = None
    provider_settings: ProviderSettingsStore | None = None
    closers: tuple[Callable[[], Awaitable[Any]], ...] = ()


def build_llm(settings: AgentSettings) -> LLMProvider:
    provider = build_provider(settings)
    if isinstance(provider, MockProvider):
        reasoning.register(provider)
    return provider


def build_switchable_llm(settings: AgentSettings) -> SwitchableProvider:
    return SwitchableProvider(build_llm(settings))


def build_container(
    settings: AgentSettings,
    *,
    redis: Redis | None = None,
    bus: EventBus | None = None,
    db: Database | None = None,
    tools: ToolProvider | None = None,
    incidents: IncidentGateway | None = None,
    llm: LLMProvider | None = None,
) -> AgentContainer:
    bus = bus or (
        KafkaEventBus(settings.service_name, bootstrap_servers=settings.kafka_bootstrap_servers)
        if settings.kafka_enabled
        else InMemoryEventBus(settings.service_name)
    )
    db = db or Database(
        settings.database_url,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
    )
    closers: list[Callable[[], Awaitable[Any]]] = []
    if tools is None or incidents is None:
        if not (settings.service_client_id and settings.service_client_secret):
            raise RuntimeError("SERVICE_CLIENT_ID and SERVICE_CLIENT_SECRET are required for the agent service")
        token = ServiceTokenProvider(
            auth_url=settings.auth_service_url,
            client_id=settings.service_client_id,
            client_secret=settings.service_client_secret.get_secret_value(),
            scopes=AGENT_SCOPES,
        )
        if tools is None:
            provider = McpToolProvider.with_service_token(
                settings.mcp_server_url, token, call_timeout_seconds=settings.tool_timeout_seconds
            )
            tools = provider
            closers.append(provider.aclose)
        if incidents is None:
            gateway = HttpIncidentGateway(
                ServiceClient(
                    settings.incident_service_url, token_provider=token, timeout=settings.tool_timeout_seconds
                )
            )
            incidents = gateway
            closers.append(gateway.aclose)
    llm = llm or build_switchable_llm(settings)
    workflow = InvestigationWorkflow(settings=settings, llm=llm, tools=tools, incidents=incidents)
    provider_settings = (
        ProviderSettingsStore(settings, db, llm, box=secret_box_for(settings))
        if isinstance(llm, SwitchableProvider)
        else None
    )
    return AgentContainer(
        provider_settings=provider_settings,
        settings=settings,
        db=db,
        redis=redis or create_redis(settings.redis_url),
        bus=bus,
        llm=llm,
        tools=tools,
        incidents=incidents,
        workflow=workflow,
        closers=tuple(closers),
    )


def _checkpointer_conninfo(database_url: str) -> str:
    base = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}options=-csearch_path%3Dagent"


def auto_investigator(container: AgentContainer) -> Callable[[EventEnvelope], Awaitable[None]]:
    settings = container.settings
    threshold = SEVERITY_RANK[Severity(settings.auto_investigate_min_severity)]

    async def handle(envelope: EventEnvelope) -> None:
        if envelope.event_type != IncidentCreated.EVENT_TYPE or not settings.auto_investigate:
            return
        event = envelope.payload(IncidentCreated)
        if SEVERITY_RANK[event.severity] < threshold:
            return
        assert container.runs is not None
        incident = await container.incidents.get(str(event.incident_id))
        try:
            await container.runs.start(incident, trigger="auto", actor="agent-service")
        except ConflictError:
            logger.info("investigation_already_running", incident=incident.get("key"))

    return handle


def approval_resumer(container: AgentContainer) -> Callable[[EventEnvelope], Awaitable[None]]:
    """``approval.decided`` (approved / rejected / expired) for an agent-requested approval resumes its run."""

    async def handle(envelope: EventEnvelope) -> None:
        if envelope.event_type != ApprovalDecided.EVENT_TYPE:
            return
        event = envelope.payload(ApprovalDecided)
        if event.agent_run_id is None:
            return
        assert container.runs is not None
        decision = {
            "approval_id": str(event.approval_id),
            "status": event.status.value,
            "decided_by": event.decided_by,
            "comment": event.comment,
        }
        if not await container.runs.resume(event.agent_run_id, decision):
            logger.info("approval_decision_not_resumed", run_id=str(event.agent_run_id), reason="run not waiting")

    return handle


def create_agent_app(
    settings: AgentSettings | None = None,
    *,
    container_factory: Callable[[AgentSettings], AgentContainer] = build_container,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = container_factory(settings)
        app.state.container = container
        stack = ResourceStack(grace_seconds=settings.shutdown_grace_seconds)
        exits = AsyncExitStack()
        stack.push("database", container.db.dispose)
        stack.push("redis", container.redis.aclose)
        for index, closer in enumerate(container.closers):
            stack.push(f"client-{index}", closer)
        stack.push("checkpointer", exits.aclose)
        app.state.health_checks.update({"database": container.db.ping, "redis": container.redis.ping})
        if container.provider_settings is not None:
            await container.provider_settings.load()

        if settings.checkpointer == "postgres" and settings.database_url.startswith("postgresql"):
            saver = await exits.enter_async_context(
                AsyncPostgresSaver.from_conn_string(_checkpointer_conninfo(settings.database_url))
            )
            await saver.setup()
            checkpointer: Any = saver
        else:
            checkpointer = InMemorySaver()
        graph = container.workflow.compile(checkpointer)
        container.runs = RunService(
            settings=settings,
            provider_settings=container.provider_settings,
            db=container.db,
            bus=container.bus,
            redis=container.redis,
            workflow=container.workflow,
            graph=graph,
            resumable=not isinstance(checkpointer, InMemorySaver),
        )
        interrupted = await container.runs.mark_interrupted()
        if interrupted:
            logger.warning("interrupted_runs_marked_failed", runs=interrupted)
        stack.push("agent-runs", container.runs.shutdown)

        await container.bus.start()
        stack.push("event-bus", container.bus.stop)
        processor = EventProcessor(
            group_id=settings.consumer_group,
            handler=auto_investigator(container),
            dlq_publisher=container.bus,
            idempotency=RedisIdempotencyStore(container.redis),
            policy=RetryPolicy(
                max_retries=settings.kafka_max_retries,
                base_delay_seconds=settings.kafka_retry_base_delay_seconds,
                max_delay_seconds=settings.kafka_retry_max_delay_seconds,
            ),
        )
        if settings.kafka_enabled:
            app.state.health_checks["kafka"] = container.bus.check_ready
            worker = KafkaConsumerWorker(
                bootstrap_servers=settings.kafka_bootstrap_servers,
                topics=[INCIDENTS_EVENTS],
                group_id=settings.consumer_group,
                processor=processor,
                auto_offset_reset="latest",
            )
            await worker.start()
            stack.push("incident-consumer", lambda: worker.stop(settings.shutdown_grace_seconds))
        elif isinstance(container.bus, InMemoryEventBus):
            container.bus.subscribe(INCIDENTS_EVENTS, processor.process)

        approvals = EventProcessor(
            group_id=settings.approvals_consumer_group,
            handler=approval_resumer(container),
            dlq_publisher=container.bus,
            idempotency=RedisIdempotencyStore(container.redis),
            policy=RetryPolicy(
                max_retries=settings.kafka_max_retries,
                base_delay_seconds=settings.kafka_retry_base_delay_seconds,
                max_delay_seconds=settings.kafka_retry_max_delay_seconds,
            ),
        )
        if settings.kafka_enabled:
            # From the earliest uncommitted offset: a decision made while the agent was down must still resume.
            approvals_worker = KafkaConsumerWorker(
                bootstrap_servers=settings.kafka_bootstrap_servers,
                topics=[APPROVALS_EVENTS],
                group_id=settings.approvals_consumer_group,
                processor=approvals,
                auto_offset_reset="earliest",
            )
            await approvals_worker.start()
            stack.push("approvals-consumer", lambda: approvals_worker.stop(settings.shutdown_grace_seconds))
        elif isinstance(container.bus, InMemoryEventBus):
            container.bus.subscribe(APPROVALS_EVENTS, approvals.process)
        waiting = await container.runs.reconcile_waiting()
        if waiting:
            logger.info("paused_runs_found", runs=waiting)

        logger.info(
            "service_started",
            provider=container.llm.name,
            model=container.llm.model,
            tools=[t.name for t in container.tools.list_tools()],
            checkpointer=type(checkpointer).__name__,
        )
        try:
            yield
        finally:
            app.state.shutting_down = True
            await stack.aclose()
            logger.info("service_stopped")

    app = create_app(
        settings,
        title="AgentOps AI Agent Service",
        description="LangGraph investigation workflow: evidence collection, root cause analysis, remediation plans.",
        lifespan=lifespan,
    )
    app.state.service_info = {
        "dependencies": [
            "postgres",
            "redis",
            "kafka",
            "incident-service",
            "log-service",
            "metrics-service",
            "rag-service",
        ]
    }
    app.include_router(router)
    return app

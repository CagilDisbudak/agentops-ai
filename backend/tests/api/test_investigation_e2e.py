"""Vertical slice FR-DEMO-3 steps 1-8: fault -> real logs and probes -> incident -> AI
investigation through the real MCP server (Streamable HTTP, discovered tools, forwarded agent token) against
the log, metrics, incident and RAG service APIs -> approval requested -> human approval -> resumed run executes
the restart through MCP (approval claimed at the incident service) -> recovery verified -> incident resolved -> report.

Everything runs in-process over ASGI transports; an in-memory bus stands in for Kafka. The only fake is
Prometheus (traffic metrics), because there is no scraper in the test. The LLM is the deterministic mock
reasoner, which only sees what the tools returned.

The run is started through the API once every signal has arrived: the single-connection SQLite test
database cannot serve concurrent writers (the automatic trigger is covered in ``test_agent_service``).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass

import httpx
import httpx2
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from qdrant_client import AsyncQdrantClient
from redis.asyncio import Redis

from agentops.agent.config import AgentSettings
from agentops.agent.incident_client import HttpIncidentGateway
from agentops.agent.main import AGENT_SCOPES, create_agent_app
from agentops.agent.main import build_container as build_agent
from agentops.agent.mcp_tools import McpToolProvider
from agentops.common.db import Database
from agentops.common.events import InMemoryEventBus
from agentops.common.http import ServiceClient, ServiceTokenProvider
from agentops.common.security.tokens import TokenType
from agentops.contracts.topics import AUDIT_EVENTS, INCIDENTS_EVENTS, LOGS_INGESTED
from agentops.demo.config import DemoSettings
from agentops.demo.main import build_container as build_demo
from agentops.demo.main import create_demo_app
from agentops.incidents.config import IncidentSettings
from agentops.incidents.main import build_container as build_incidents
from agentops.incidents.main import create_incident_app
from agentops.incidents.topology import StaticTopology
from agentops.logs.config import LogSettings
from agentops.logs.main import build_container as build_logs
from agentops.logs.main import create_log_app
from agentops.mcp.config import McpSettings
from agentops.mcp.executor import ApprovalClient
from agentops.mcp.main import build_container as build_mcp
from agentops.mcp.main import create_mcp_app
from agentops.mcp.runtime import DockerRuntime
from agentops.mcp.tools.platform import PlatformClients
from agentops.metrics.config import MetricsSettings
from agentops.metrics.main import MetricsContainer, create_metrics_app
from agentops.metrics.main import build_container as build_metrics
from agentops.metrics.probes import NoLagProbe
from agentops.rag.config import RagSettings
from agentops.rag.main import build_container as build_rag
from agentops.rag.main import create_rag_app
from tests.api.test_detection_e2e import common, wait_for
from tests.conftest import SharedDatabase, bearer


class StaticToken(ServiceTokenProvider):
    """A pre-issued service token (the auth service's client-credentials flow is covered elsewhere)."""

    def __init__(self, token: str) -> None:
        self._static = token

    async def get_token(self) -> str:
        return self._static


@dataclass
class Platform:
    bus: InMemoryEventBus
    payment: httpx.AsyncClient
    incidents: httpx.AsyncClient
    agent: httpx.AsyncClient
    metrics: MetricsContainer
    payment_app: FastAPI
    agent_app: FastAPI
    restarts: list[str]


@pytest.fixture
async def platform(database: Database, redis: Redis, make_token: Callable[..., str]) -> AsyncIterator[Platform]:
    bus = InMemoryEventBus("platform")
    db = SharedDatabase(database)

    def token(subject: str, scopes: list[str]) -> StaticToken:
        return StaticToken(make_token(subject=subject, token_type=TokenType.SERVICE, scopes=scopes))

    incident_app = create_incident_app(
        IncidentSettings(**common(rules_cache_seconds=0)),
        container_factory=lambda s: build_incidents(s, redis=redis, bus=bus, db=db, topology=StaticTopology()),
    )
    log_app = create_log_app(
        LogSettings(**common()), container_factory=lambda s: build_logs(s, redis=redis, bus=bus, db=db)
    )
    payment_app = create_demo_app(
        DemoSettings(
            **common(
                service_name="payment-service",
                demo_role="payment",
                log_shipping_enabled=True,
                seed_users=1,
                seed_products=1,
            )
        ),
        container_factory=lambda s: build_demo(s, redis=redis, bus=bus, database=db),
    )

    recovered = {"value": False}
    restarts: list[str] = []

    def fake_prometheus(request: httpx.Request) -> httpx.Response:
        query = request.url.params["query"]
        value = ("0.0" if recovered["value"] else "0.6") if 'status=~"5.."' in query else "2.0"
        result = (
            []
            if ("histogram_quantile" in query or "process_" in query)
            else [{"metric": {"service": "payment-service"}, "value": [time.time(), value]}]
        )
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": result}})

    class Router(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.host == "prometheus":
                return fake_prometheus(request)
            return await httpx.ASGITransport(app=payment_app).handle_async_request(request)

    metrics_app = create_metrics_app(
        MetricsSettings(
            **common(monitored_services="payment-service=http://payment-service", prometheus_url="http://prometheus")
        ),
        container_factory=lambda s: build_metrics(
            s, redis=redis, bus=bus, db=db, transport=Router(), lag_probe=NoLagProbe()
        ),
        run_collector=False,
    )

    def service(app: FastAPI, url: str, provider: StaticToken) -> ServiceClient:
        return ServiceClient(url, token_provider=provider, transport=httpx.ASGITransport(app=app))

    rag_app = create_rag_app(
        RagSettings(**common(seed_on_startup=True)),
        container_factory=lambda s: build_rag(
            s,
            redis=redis,
            bus=bus,
            db=db,
            qdrant=AsyncQdrantClient(location=":memory:"),
            incidents=service(incident_app, "http://incidents", token("rag-service", ["incidents:read"])),
        ),
    )

    def unauthenticated(app: FastAPI, url: str) -> ServiceClient:
        return ServiceClient(url, transport=httpx.ASGITransport(app=app))

    payment_labels = {"com.docker.compose.project": "agentops", "com.docker.compose.service": "payment-service"}

    async def fake_docker(request: httpx.Request) -> httpx.Response:
        """Docker Engine API stand-in. A restart has the effect a real process restart has on the in-process demo
        service: its in-memory fault is gone; the next metrics collection sees it healthy."""
        if request.url.path == "/containers/json":
            return httpx.Response(
                200,
                json=[
                    {
                        "Id": "pay1",
                        "Names": ["/agentops-payment-service-1"],
                        "Labels": payment_labels,
                        "State": "running",
                        "Status": "Up",
                        "Image": "demo",
                        "Created": 0,
                    }
                ],
            )
        if request.url.path == "/containers/pay1/restart":
            restarts.append("pay1")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=payment_app), base_url="http://p") as c:
                cleared = await c.delete("/admin/faults", headers=bearer(make_token(role="engineer")))
                assert cleared.status_code < 300, cleared.text
            recovered["value"] = True
            await metrics_app.state.container.collector.collect_once()
            return httpx.Response(204)
        if request.url.path == "/containers/pay1/json":
            return httpx.Response(200, json={"State": {"Status": "running", "Running": True, "StartedAt": "now"}})
        return httpx.Response(404)

    # The MCP server forwards each caller's own token to the services, so it holds no platform credentials.
    mcp_app = create_mcp_app(
        McpSettings(**common()),
        container_factory=lambda s: build_mcp(
            s,
            bus=bus,
            platform=PlatformClients(
                logs=unauthenticated(log_app, "http://logs"),
                metrics=unauthenticated(metrics_app, "http://metrics"),
                incidents=unauthenticated(incident_app, "http://incidents"),
                knowledge=unauthenticated(rag_app, "http://rag"),
            ),
            incidents=unauthenticated(incident_app, "http://incidents"),
            approvals=ApprovalClient(
                service(incident_app, "http://incidents", token("mcp-server", ["approvals:validate"]))
            ),
            runtime=DockerRuntime(
                httpx.AsyncClient(base_url="http://docker", transport=httpx.MockTransport(fake_docker)),
                project="agentops",
                allowlist=s.allowlist,
            ),
        ),
    )
    agent_token = token("agent-service", AGENT_SCOPES)
    gateway = HttpIncidentGateway(service(incident_app, "http://incidents", agent_token))
    tools = McpToolProvider(
        "http://mcp-server/api/v1/mcp",
        call_timeout_seconds=20,
        http_factory=lambda: httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=mcp_app), headers={"Authorization": f"Bearer {agent_token._static}"}
        ),
    )
    agent_app = create_agent_app(
        AgentSettings(**common(checkpointer="memory", auto_investigate=False, verify_interval_seconds=0.05)),
        container_factory=lambda s: build_agent(s, redis=redis, bus=bus, db=db, incidents=gateway, tools=tools),
    )

    async with AsyncExitStack() as stack:
        stack.push_async_callback(gateway.aclose)
        stack.push_async_callback(tools.aclose)
        # Consumers start first and stop last; the log-producing payment service stops first.
        for app in (incident_app, log_app, metrics_app, rag_app, mcp_app, agent_app, payment_app):
            await stack.enter_async_context(LifespanManager(app))

        async def client(app: FastAPI, url: str) -> httpx.AsyncClient:
            return await stack.enter_async_context(
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=url)
            )

        yield Platform(
            bus,
            await client(payment_app, "http://payment-service"),
            await client(incident_app, "http://incidents"),
            await client(agent_app, "http://agent"),
            metrics_app.state.container,
            payment_app,
            agent_app,
            restarts,
        )


async def test_fault_is_investigated_with_real_tools(platform: Platform, make_token: Callable[..., str]) -> None:
    engineer = bearer(make_token(role="engineer"))

    # 1-3. The failing service logs real errors -> log service -> detector -> incident.
    assert (
        await platform.payment.post("/admin/faults", headers=engineer, json={"type": "db_failure"})
    ).status_code == 201
    for _ in range(3):
        assert (await platform.payment.get("/api/payments/00000000-0000-0000-0000-000000000001")).status_code == 503
    await wait_for(lambda: bool(platform.bus.envelopes(INCIDENTS_EVENTS, "incident.created")))
    [created] = platform.bus.envelopes(INCIDENTS_EVENTS, "incident.created")
    incident_id = created.data["incident_id"]
    # Monitoring: probes of the real service (readiness 503) plus Prometheus traffic.
    for _ in range(2):
        await platform.metrics.collector.collect_once()

    # In one process the demo service's log shipper would also ship the other apps' logs (it hooks the root
    # logger); stop it so the single-connection SQLite test database sees no concurrent writers during the run.
    shipper = platform.payment_app.state.log_shipper
    await shipper.flush()
    shipper.uninstall()

    # 4. An engineer starts the investigation; it ends paused, waiting for a human decision.
    runs = platform.agent_app.state.container.runs
    started = await platform.agent.post("/api/v1/agent/runs", headers=engineer, json={"incident": incident_id})
    assert started.status_code == 202, started.text
    run_id = started.json()["id"]
    await runs.wait(uuid.UUID(run_id), timeout=20)  # wait on the task: no concurrent readers on SQLite
    run = (await platform.agent.get(f"/api/v1/agent/runs/{run_id}", headers=engineer)).json()
    assert run["status"] == "awaiting_approval", run["error"]

    tool_steps = [s for s in run["steps"] if s["kind"] == "tool_call"]
    assert tool_steps and all(s["status"] == "completed" for s in tool_steps), [
        (s["name"], s["error"]) for s in tool_steps if s["status"] != "completed"
    ]
    assert {"get_incident", "get_service_status", "search_application_logs", "search_knowledge_base"} <= {
        s["name"] for s in tool_steps
    }

    # The analysis is grounded in what the services actually stored.
    analysis = run["result"]["analysis"]
    assert analysis["root_cause_service"] == "payment-service"
    assert "database" in analysis["primary_hypothesis"]["title"].lower()
    stored_log_ids = {f"log:{e.data['id']}" for e in platform.bus.envelopes(LOGS_INGESTED)}
    cited = {e["evidence_id"] for e in analysis["evidence"]}
    assert cited & stored_log_ids, cited
    assert {c for c in cited if c.startswith("log:")} <= stored_log_ids  # no fabricated log references
    assert any(c.startswith("doc:") for c in cited)  # a seeded runbook was retrieved and cited

    incident = (await platform.incidents.get(f"/api/v1/incidents/{incident_id}", headers=engineer)).json()
    assert (
        incident["status"] == "AWAITING_APPROVAL" and incident["ai_analysis"]["root_cause_service"] == "payment-service"
    )
    approvals = (
        await platform.incidents.get("/api/v1/approvals", headers=engineer, params={"incident_id": incident_id})
    ).json()["items"]
    [approval] = approvals
    assert (approval["action"], approval["parameters"], approval["status"], approval["agent_run_id"]) == (
        "restart_demo_service",
        {"service": "payment-service"},
        "pending",
        run_id,
    )
    assert approval["requested_by"] == "agent-service" and approval["evidence"]
    assert platform.restarts == []  # nothing happens without a human

    # 5-7. A human approves; the run resumes, restarts through MCP and verifies the recovery.
    decided = await platform.incidents.post(
        f"/api/v1/approvals/{approval['id']}/approve", headers=engineer, json={"comment": "Go ahead"}
    )
    assert decided.status_code == 200, decided.text
    await runs.wait(uuid.UUID(run_id), timeout=30)
    run = (await platform.agent.get(f"/api/v1/agent/runs/{run_id}", headers=engineer)).json()
    assert (run["status"], run["result"]["outcome"]) == ("completed", "resolved"), run["error"]
    assert platform.restarts == ["pay1"]
    assert run["result"]["verification"]["verified"] is True

    approval = (await platform.incidents.get(f"/api/v1/approvals/{approval['id']}", headers=engineer)).json()
    assert (approval["status"], approval["executed_by"]) == ("executed", "mcp-server")
    incident = (await platform.incidents.get(f"/api/v1/incidents/{incident_id}", headers=engineer)).json()
    assert incident["status"] == "RESOLVED" and "Recovery verified" in incident["resolution_summary"]
    timeline = (await platform.incidents.get(f"/api/v1/incidents/{incident_id}/timeline", headers=engineer)).json()
    types = [e["type"] for e in timeline]
    for expected in (
        "analysis_ready",
        "approval_requested",
        "approval_approved",
        "remediation_started",
        "remediation_executed",
        "report_generated",
    ):
        assert expected in types, (expected, types)
    assert types.index("approval_approved") < types.index("remediation_started") < types.index("report_generated")

    # 8. Resolution produced a report from the stored facts.
    report = (await platform.incidents.get(f"/api/v1/reports/{incident_id}", headers=engineer)).json()
    assert report["structured"]["remediation"]["approvals"][0]["status"] == "executed"
    assert "Resolved after" in report["structured"]["resolution_outcome"]
    assert not [e for e in platform.bus.messages if e.topic.endswith(".dlq")]

    # Every tool call - reads and the approved restart - went through the MCP server as the agent and was audited.
    mcp_calls = [e.data for e in platform.bus.envelopes(AUDIT_EVENTS) if e.data["action"] == "mcp.tool.call"]
    run_tool_steps = [s for s in run["steps"] if s["kind"] == "tool_call"]
    assert len(mcp_calls) == len(run_tool_steps)
    assert all(
        (c["actor_id"], c["outcome"], c["source_service"]) == ("agent-service", "success", "mcp-server")
        for c in mcp_calls
    )
    restart_audit = [c for c in mcp_calls if c["resource_id"] == "restart_demo_service"]
    assert restart_audit[0]["details"]["approval_id"] == approval["id"]

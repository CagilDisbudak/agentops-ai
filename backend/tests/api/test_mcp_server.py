"""MCP server tests (FR-MCP-1..4, FR-HITL-1): tool discovery, both transports, scopes, token forwarding,
approval enforcement against the real incident service, single use, audit of every call."""

from __future__ import annotations

import asyncio
import json
import struct
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import httpx
import httpx2
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from pydantic import SecretStr
from redis.asyncio import Redis

from agentops.common.db import Database, utcnow
from agentops.common.events import InMemoryEventBus
from agentops.common.http import ServiceClient, ServiceTokenProvider
from agentops.common.security.tokens import TokenType
from agentops.contracts.topics import AUDIT_EVENTS
from agentops.incidents.config import IncidentSettings
from agentops.incidents.main import build_container as build_incidents
from agentops.incidents.main import create_incident_app
from agentops.incidents.models import ApprovalRequest
from agentops.incidents.topology import StaticTopology
from agentops.mcp.config import McpSettings
from agentops.mcp.executor import ApprovalClient
from agentops.mcp.main import McpContainer, build_container, create_mcp_app, stdio_context_resolver
from agentops.mcp.runtime import DockerRuntime
from agentops.mcp.server import build_server
from agentops.mcp.tools.platform import PlatformClients
from tests.api.test_detection_e2e import common
from tests.conftest import SharedDatabase, bearer

PROJECT = "agentops"
EXPECTED_TOOLS = {
    "get_service_status",
    "search_application_logs",
    "get_service_metrics",
    "search_historical_incidents",
    "search_knowledge_base",
    "get_kubernetes_pods",
    "get_pod_logs",
    "get_github_commits",
    "create_github_issue",
    "restart_demo_service",
    "create_incident_report",
    "get_incident",
    "scale_deployment",
}


class StaticToken(ServiceTokenProvider):
    def __init__(self, token: str) -> None:
        self._static = token

    async def get_token(self) -> str:
        return self._static


def frames(*lines: str) -> bytes:
    out = b""
    for i, line in enumerate(lines):
        data = (line + "\n").encode()
        out += bytes([1 + i % 2, 0, 0, 0]) + struct.pack(">I", len(data)) + data
    return out


@dataclass
class FakeDocker:
    restarts: list[str] = field(default_factory=list)
    containers: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "Id": "c-pay",
                "Names": ["/agentops-payment-service-1"],
                "State": "exited",
                "Status": "Exited (1)",
                "Image": "agentops/demo-service:local",
                "Created": 1764900000,
                "Labels": {"com.docker.compose.project": PROJECT, "com.docker.compose.service": "payment-service"},
            },
            {
                "Id": "c-auth",
                "Names": ["/agentops-auth-service-1"],
                "State": "running",
                "Status": "Up 1 hour",
                "Image": "agentops/auth-service:local",
                "Created": 1764900000,
                "Labels": {"com.docker.compose.project": PROJECT, "com.docker.compose.service": "auth-service"},
            },
            # Not part of the project: must stay invisible even if the API ignored the label filter.
            {
                "Id": "c-host",
                "Names": ["/host-database"],
                "State": "running",
                "Status": "Up",
                "Image": "postgres",
                "Created": 1764900000,
                "Labels": {"com.docker.compose.project": "other"},
            },
        ]
    )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/containers/json":
            assert json.loads(request.url.params["filters"]) == {"label": [f"com.docker.compose.project={PROJECT}"]}
            return httpx.Response(200, json=self.containers)
        cid = path.split("/")[2]
        if path.endswith("/restart") and request.method == "POST":
            self.restarts.append(cid)
            return httpx.Response(204)
        if path.endswith("/json"):
            return httpx.Response(200, json={"State": {"Status": "running", "Running": True, "StartedAt": "now"}})
        if path.endswith("/logs"):
            return httpx.Response(200, content=frames("boot", "Database connection failed", "ready"))
        return httpx.Response(404)


@dataclass
class FakeGithub:
    requests: list[httpx.Request] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/repos/acme/shop/commits":
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": "a" * 40,
                        "html_url": "https://github.com/acme/shop/commit/a",
                        "commit": {
                            "message": "Fix pool size\n\nbody",
                            "author": {"name": "Dev", "date": "2026-12-01T00:00:00Z"},
                        },
                    }
                ],
            )
        if request.url.path == "/repos/acme/shop/issues" and request.method == "POST":
            return httpx.Response(201, json={"number": 7, "html_url": "https://github.com/acme/shop/issues/7"})
        return httpx.Response(404)


@dataclass
class FakePlatform:
    """Log / metrics / knowledge services: record the bearer token they receive."""

    seen_tokens: list[str | None] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen_tokens.append(request.headers.get("authorization"))
        if request.url.path.startswith("/api/v1/services/"):
            return httpx.Response(200, json={"name": "payment-service", "status": "degraded", "dependencies": []})
        if request.url.path == "/api/v1/logs":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": 1,
                            "service": "payment-service",
                            "level": "ERROR",
                            "message": "Database connection failed",
                        }
                    ]
                },
            )
        return httpx.Response(404)


@dataclass
class Env:
    mcp: FastAPI
    incidents: httpx.AsyncClient
    bus: InMemoryEventBus
    docker: FakeDocker
    github: FakeGithub
    platform: FakePlatform
    database: Database
    token: Callable[..., str]

    @property
    def container(self) -> McpContainer:
        container: McpContainer = self.mcp.state.container
        return container

    def client(self, token: str | None) -> Client:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=self.mcp), headers=headers)
        return Client(streamable_http_client("http://mcp/api/v1/mcp", http_client=http))

    def audits(self, tool: str | None = None) -> list[dict[str, Any]]:
        return [
            e.data
            for e in self.bus.envelopes(AUDIT_EVENTS)
            if e.data["action"] == "mcp.tool.call" and (tool is None or e.data["resource_id"] == tool)
        ]


@pytest.fixture
async def env(database: Database, redis: Redis, make_token: Callable[..., str]) -> AsyncIterator[Env]:
    bus = InMemoryEventBus("platform")
    db = SharedDatabase(database)
    docker, github, platform = FakeDocker(), FakeGithub(), FakePlatform()
    incident_app = create_incident_app(
        IncidentSettings(**common(rules_cache_seconds=0)),
        container_factory=lambda s: build_incidents(s, redis=redis, bus=bus, db=db, topology=StaticTopology()),
    )
    approvals_token = make_token(subject="mcp-server", token_type=TokenType.SERVICE, scopes=["approvals:validate"])

    def asgi(url: str, provider: StaticToken | None = None) -> ServiceClient:
        return ServiceClient(url, token_provider=provider, transport=httpx.ASGITransport(app=incident_app))

    def mock(url: str) -> ServiceClient:
        return ServiceClient(url, transport=httpx.MockTransport(platform))

    def factory(s: McpSettings) -> McpContainer:
        return build_container(
            s,
            bus=bus,
            platform=PlatformClients(
                logs=mock("http://logs"),
                metrics=mock("http://metrics"),
                incidents=asgi("http://incidents"),
                knowledge=mock("http://rag"),
            ),
            incidents=asgi("http://incidents"),
            approvals=ApprovalClient(asgi("http://incidents", StaticToken(approvals_token))),
            runtime=DockerRuntime(
                httpx.AsyncClient(base_url="http://docker", transport=httpx.MockTransport(docker)),
                project=PROJECT,
                allowlist=s.allowlist,
            ),
            github_http=httpx.AsyncClient(transport=httpx.MockTransport(github)),
        )

    mcp_app = create_mcp_app(
        McpSettings(**common(github_repositories="acme/shop", github_token=SecretStr("gh"))),
        container_factory=factory,
    )
    async with AsyncExitStack() as stack:
        for app in (incident_app, mcp_app):
            await stack.enter_async_context(LifespanManager(app))
        incidents = await stack.enter_async_context(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=incident_app), base_url="http://incidents")
        )
        yield Env(mcp_app, incidents, bus, docker, github, platform, database, make_token)


def agent_token(env: Env, *extra: str) -> str:
    scopes = ["mcp:read", "mcp:write", "incidents:read", "incidents:write", "logs:read", "services:read", *extra]
    return env.token(subject="agent-service", token_type=TokenType.SERVICE, scopes=scopes)


async def open_incident(env: Env) -> dict[str, Any]:
    response = await env.incidents.post(
        "/api/v1/incidents",
        headers=bearer(env.token("engineer")),
        json={"title": "Payment service crashed", "severity": "high", "affected_services": ["payment-service"]},
    )
    assert response.status_code == 201, response.text
    incident: dict[str, Any] = response.json()
    return incident


async def request_approval(
    env: Env,
    incident: dict[str, Any],
    action: str = "restart_demo_service",
    parameters: dict[str, Any] | None = None,
    *,
    approve: bool = True,
) -> dict[str, Any]:
    engineer = bearer(env.token("engineer"))
    created = await env.incidents.post(
        "/api/v1/approvals",
        headers=engineer,
        json={
            "incident": incident["id"],
            "action": action,
            "parameters": parameters or {"service": "payment-service"},
            "reasoning": "payment-service process exited",
            "expected_impact": "~10 s of payment downtime",
            "risk_level": "medium",
            "evidence": [{"evidence_id": "log:1"}],
        },
    )
    assert created.status_code == 201, created.text
    approval: dict[str, Any] = created.json()
    if approve:
        decided = await env.incidents.post(
            f"/api/v1/approvals/{approval['id']}/approve", headers=engineer, json={"comment": "go"}
        )
        assert decided.status_code == 200, decided.text
        approval = decided.json()
    return approval


async def get_approval(env: Env, approval_id: str) -> dict[str, Any]:
    response = await env.incidents.get(f"/api/v1/approvals/{approval_id}", headers=bearer(env.token("viewer")))
    result: dict[str, Any] = response.json()
    return result


class TestDiscovery:
    async def test_tools_list_over_streamable_http(self, env: Env) -> None:
        async with env.client(env.token("viewer")) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == EXPECTED_TOOLS
        status, restart = tools["get_service_status"], tools["restart_demo_service"]
        assert status.annotations.read_only_hint is True and status.meta == {
            "agentops/access": "read",
            "agentops/requires_approval": False,
        }
        assert restart.annotations.read_only_hint is False and restart.annotations.destructive_hint is True
        assert restart.meta["agentops/access"] == "write" and restart.meta["agentops/requires_approval"] is True
        assert "approval_id" in restart.input_schema["required"]
        assert tools["create_incident_report"].meta == {"agentops/access": "write", "agentops/requires_approval": False}

    async def test_registry_endpoint(self, env: Env) -> None:
        transport = httpx.ASGITransport(app=env.mcp)
        async with httpx.AsyncClient(transport=transport, base_url="http://mcp") as http:
            assert (await http.get("/api/v1/mcp/tools")).status_code == 401
            body = (await http.get("/api/v1/mcp/tools", headers=bearer(env.token("viewer")))).json()
        assert body["runtime"] == "docker" and body["transports"] == ["streamable-http", "stdio"]
        by_name = {t["name"]: t for t in body["tools"]}
        assert by_name["restart_demo_service"]["required_scope"] == "mcp:write"
        assert by_name["get_pod_logs"]["required_scope"] == "mcp:read"

    async def test_raw_json_rpc_without_session(self, env: Env) -> None:
        transport = httpx.ASGITransport(app=env.mcp)
        async with httpx.AsyncClient(transport=transport, base_url="http://mcp") as http:
            headers = {**bearer(env.token("viewer")), "Accept": "application/json, text/event-stream"}
            response = await http.post(
                "/api/v1/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
            )
            assert response.status_code == 200
            assert len(response.json()["result"]["tools"]) == len(EXPECTED_TOOLS)
            missing = await http.post("/api/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            assert missing.status_code == 401 and missing.headers["www-authenticate"] == "Bearer"
            no_scope = env.token(subject="log-shipper", token_type=TokenType.SERVICE, scopes=["logs:ingest"])
            denied = await http.post(
                "/api/v1/mcp", headers=bearer(no_scope), json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            )
            assert denied.status_code == 403

    async def test_stdio_resolver_uses_the_configured_service_identity(self, env: Env) -> None:
        token = agent_token(env)
        server = build_server(env.container.executor, stdio_context_resolver(StaticToken(token)), version="t")
        async with Client(server) as client:
            result = await client.call_tool("search_application_logs", {"service": "payment-service"})
        assert not result.is_error and result.structured_content["count"] == 1
        assert env.platform.seen_tokens[-1] == f"Bearer {token}"
        assert env.audits("search_application_logs")[-1]["actor_id"] == "agent-service"


class TestPermissions:
    async def test_read_tools_forward_the_callers_token(self, env: Env) -> None:
        viewer = env.token("viewer")
        async with env.client(viewer) as client:
            result = await client.call_tool("get_service_status", {"service": "payment-service"})
        assert not result.is_error and result.structured_content["status"] == "degraded"
        assert env.platform.seen_tokens == [f"Bearer {viewer}"]
        [audit] = env.audits("get_service_status")
        assert (audit["outcome"], audit["actor_type"], audit["details"]["access"]) == ("success", "user", "read")

    async def test_humans_cannot_call_write_tools(self, env: Env) -> None:
        incident = await open_incident(env)
        approval = await request_approval(env, incident)
        async with env.client(env.token("admin")) as client:  # mcp:write is a service-only scope
            result = await client.call_tool(
                "restart_demo_service", {"service": "payment-service", "approval_id": approval["id"]}
            )
        assert result.is_error and "requires the mcp:write scope" in result.content[0].text
        assert env.docker.restarts == []
        assert (await get_approval(env, approval["id"]))["status"] == "approved"  # untouched
        assert env.audits("restart_demo_service")[-1]["outcome"] == "denied"

    async def test_invalid_and_unknown_calls_are_audited(self, env: Env) -> None:
        async with env.client(agent_token(env)) as client:
            missing = await client.call_tool("restart_demo_service", {"service": "payment-service"})
            bad = await client.call_tool("get_service_status", {"service": "../incidents"})
            unknown = await client.call_tool("rm_rf", {})
        assert missing.is_error and "approval_id" in missing.content[0].text
        assert bad.is_error and "Invalid arguments" in bad.content[0].text
        assert unknown.is_error and "Unknown tool" in unknown.content[0].text
        outcomes = [(a["resource_id"], a["outcome"]) for a in env.audits()]
        assert outcomes == [
            ("restart_demo_service", "failure"),
            ("get_service_status", "failure"),
            ("rm_rf", "failure"),
        ]
        assert env.platform.seen_tokens == []


class TestApprovalEnforcement:
    async def test_restart_needs_a_matching_approved_unused_approval(self, env: Env) -> None:
        incident = await open_incident(env)
        pending = await request_approval(env, incident, approve=False)
        async with env.client(agent_token(env)) as client:

            async def restart(service: str, approval_id: str) -> Any:
                return await client.call_tool("restart_demo_service", {"service": service, "approval_id": approval_id})

            not_yet = await restart("payment-service", pending["id"])
            assert not_yet.is_error and "approval is pending" in not_yet.content[0].text
            await env.incidents.post(
                f"/api/v1/approvals/{pending['id']}/approve", headers=bearer(env.token("engineer")), json={}
            )
            other = await restart("order-service", pending["id"])
            assert other.is_error and "does not match" in other.content[0].text
            assert (await get_approval(env, pending["id"]))["status"] == "approved"  # a mismatch does not consume it
            ghost = await restart("payment-service", str(uuid.uuid4()))
            assert ghost.is_error and "does not exist" in ghost.content[0].text

            done = await restart("payment-service", pending["id"])
            assert not done.is_error, done.content[0].text
            assert done.structured_content["running"] is True
            assert env.docker.restarts == ["c-pay"]

            again = await restart("payment-service", pending["id"])
            assert again.is_error and "approval is executed" in again.content[0].text
        assert env.docker.restarts == ["c-pay"]

        approval = await get_approval(env, pending["id"])
        assert approval["status"] == "executed" and approval["executed_by"] == "mcp-server"
        assert approval["execution_result"]["containers"][0]["name"] == "agentops-payment-service-1"
        timeline = (
            await env.incidents.get(f"/api/v1/incidents/{incident['id']}/timeline", headers=bearer(env.token("viewer")))
        ).json()
        types = [e["type"] for e in timeline]
        assert types[-4:] == ["approval_requested", "approval_approved", "remediation_started", "remediation_executed"]
        outcomes = [(a["outcome"], a["details"].get("approval_id")) for a in env.audits("restart_demo_service")]
        assert [o for o, _ in outcomes] == ["denied", "denied", "denied", "success", "denied"]
        assert outcomes[3][1] == pending["id"]
        executed = [e.data for e in env.bus.envelopes("approvals.events", "approval.executed")]
        assert executed[-1]["success"] is True

    async def test_concurrent_calls_use_an_approval_once(self, env: Env) -> None:
        approval = await request_approval(env, await open_incident(env))
        async with env.client(agent_token(env)) as first, env.client(agent_token(env)) as second:
            results = await asyncio.gather(
                *(
                    c.call_tool("restart_demo_service", {"service": "payment-service", "approval_id": approval["id"]})
                    for c in (first, second)
                )
            )
        assert sorted(r.is_error for r in results) == [False, True]
        assert env.docker.restarts == ["c-pay"]

    async def test_runtime_refusal_marks_the_approval_failed(self, env: Env) -> None:
        approval = await request_approval(env, await open_incident(env), parameters={"service": "auth-service"})
        async with env.client(agent_token(env)) as client:
            result = await client.call_tool(
                "restart_demo_service", {"service": "auth-service", "approval_id": approval["id"]}
            )
        assert result.is_error and "not in the remediation allowlist" in result.content[0].text
        assert env.docker.restarts == []
        stored = await get_approval(env, approval["id"])
        assert stored["status"] == "failed" and "allowlist" in stored["execution_result"]["error"]
        assert env.audits("restart_demo_service")[-1]["outcome"] == "failure"

    async def test_expired_approvals_are_refused(self, env: Env) -> None:
        approval = await request_approval(env, await open_incident(env))
        async with env.database.session() as session:
            row = await session.get(ApprovalRequest, uuid.UUID(approval["id"]))
            assert row is not None
            row.expires_at = utcnow() - timedelta(seconds=1)
        async with env.client(agent_token(env)) as client:
            result = await client.call_tool(
                "restart_demo_service", {"service": "payment-service", "approval_id": approval["id"]}
            )
        assert result.is_error and "approval is expired" in result.content[0].text
        assert env.docker.restarts == []

    async def test_github_issue_with_approval(self, env: Env) -> None:
        incident = await open_incident(env)
        params = {"title": "Payment pool exhaustion", "body": "Connection pool too small"}
        approval = await request_approval(env, incident, "create_github_issue", params)
        async with env.client(agent_token(env)) as client:
            commits = await client.call_tool("get_github_commits", {"limit": 5})
            foreign = await client.call_tool("get_github_commits", {"repo": "evil/repo"})
            created = await client.call_tool("create_github_issue", {**params, "approval_id": approval["id"]})
        assert commits.structured_content["commits"][0] == {
            "sha": "a" * 12,
            "message": "Fix pool size",
            "author": "Dev",
            "date": "2026-12-01T00:00:00Z",
            "url": "https://github.com/acme/shop/commit/a",
        }
        assert foreign.is_error and "not an allowed repository" in foreign.content[0].text
        assert created.structured_content == {
            "repo": "acme/shop",
            "number": 7,
            "url": "https://github.com/acme/shop/issues/7",
        }
        posted = json.loads(env.github.requests[-1].content)
        assert posted["labels"] == ["agentops"] and approval["id"] in posted["body"]
        assert env.github.requests[-1].headers["authorization"] == "Bearer gh"


class TestReadAndReportTools:
    async def test_pods_and_logs_stay_inside_the_project(self, env: Env) -> None:
        async with env.client(env.token("viewer")) as client:
            pods = (await client.call_tool("get_kubernetes_pods", {})).structured_content
            logs = await client.call_tool("get_pod_logs", {"pod": "agentops-payment-service-1", "tail": 2})
            host = await client.call_tool("get_pod_logs", {"pod": "host-database"})
            platform = await client.call_tool("get_pod_logs", {"pod": "agentops-auth-service-1"})
        assert platform.is_error and "only reads the demo services" in platform.content[0].text
        assert [p["name"] for p in pods["pods"]] == ["agentops-auth-service-1", "agentops-payment-service-1"]
        assert [p["restartable"] for p in pods["pods"]] == [False, True]
        assert logs.structured_content["lines"] == ["Database connection failed", "ready"]
        assert logs.structured_content["truncated"] is True
        assert host.is_error and "No container named host-database" in host.content[0].text

    async def test_incident_report_via_mcp(self, env: Env) -> None:
        incident = await open_incident(env)
        async with env.client(agent_token(env)) as client:
            result = await client.call_tool("create_incident_report", {"incident": f"INC-{incident['number']}"})
        assert not result.is_error, result.content[0].text
        assert result.structured_content["version"] == 1
        assert result.structured_content["markdown"].startswith(f"# INC-{incident['number']:04d}")
        latest = await env.incidents.get(f"/api/v1/reports/{incident['id']}", headers=bearer(env.token("viewer")))
        assert latest.json()["generated_by"] == "agent-service"

"""Agent service API tests (FR-AGT-1, FR-AGT-9..11): runs, timeline, usage, settings, auto-investigation."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from redis.asyncio import Redis

from agentops.agent.config import AgentSettings
from agentops.agent.main import AgentContainer, build_container, create_agent_app
from agentops.agent.models import AgentRun
from agentops.agent.runs import RunService
from agentops.common.config import Environment
from agentops.common.db import Database, utcnow
from agentops.common.events import InMemoryEventBus
from agentops.contracts.events import (
    ApprovalDecided,
    ApprovalStatus,
    IncidentCreated,
    IncidentStatus,
    RiskLevel,
    Severity,
)
from agentops.contracts.topics import AGENT_EVENTS, APPROVALS_EVENTS, INCIDENTS_EVENTS
from agentops.llm.providers import MockProvider
from tests.api.test_agent_workflow import INCIDENT_ID, FakeIncidents, Scenario, mock_provider
from tests.conftest import DATABASE_URL, TEST_JWT_SECRET, SharedDatabase, bearer

RUNS = "/api/v1/agent/runs"


@dataclass
class Env:
    app: FastAPI
    client: httpx.AsyncClient
    bus: InMemoryEventBus
    incidents: FakeIncidents
    scenario: Scenario

    @property
    def container(self) -> AgentContainer:
        container: AgentContainer = self.app.state.container
        return container

    @property
    def runs(self) -> RunService:
        assert self.container.runs is not None
        return self.container.runs

    async def wait_all(self) -> None:
        for run_id in list(self.runs._tasks):
            await self.runs.wait(run_id)


def agent_settings(**overrides: Any) -> AgentSettings:
    values: dict[str, Any] = {
        "environment": Environment.TEST,
        "database_url": DATABASE_URL,
        "kafka_enabled": False,
        "jwt_secret": SecretStr(TEST_JWT_SECRET),
        "log_json": False,
        "log_level": "WARNING",
        "checkpointer": "memory",
        "request_approvals": False,
        "verify_interval_seconds": 0.01,
    }
    values.update(overrides)
    return AgentSettings(**values)


@pytest.fixture
def make_env(database: Database, redis: Redis) -> Callable[..., Any]:
    @asynccontextmanager
    async def factory(
        scenario: Scenario | None = None, llm: MockProvider | None = None, **overrides: Any
    ) -> AsyncIterator[Env]:
        bus = InMemoryEventBus("agent-service")
        incidents = FakeIncidents()
        scenario = scenario or Scenario()

        def build(s: AgentSettings) -> AgentContainer:
            return build_container(
                s,
                redis=redis,
                bus=bus,
                db=SharedDatabase(database),
                tools=scenario.registry(),
                incidents=incidents,
                llm=llm or mock_provider(),
            )

        app = create_agent_app(agent_settings(**overrides), container_factory=build)
        async with (
            LifespanManager(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent") as client,
        ):
            yield Env(app, client, bus, incidents, scenario)

    return factory


@pytest.fixture
async def env(make_env: Callable[..., Any]) -> AsyncIterator[Env]:
    async with make_env(auto_investigate=False) as environment:
        yield environment


@pytest.fixture
def tokens(make_token: Callable[..., str]) -> dict[str, dict[str, str]]:
    return {role: bearer(make_token(role)) for role in ("admin", "engineer", "viewer")}


def incident_created(severity: Severity) -> IncidentCreated:
    return IncidentCreated(
        incident_id=uuid.UUID(INCIDENT_ID),
        number=7,
        title="Database connection failures",
        severity=severity,
        status=IncidentStatus.OPEN,
        affected_services=["payment-service"],
        rule_id="db_connection_failure",
        created_at=utcnow(),
    )


class TestRuns:
    async def test_manual_run_lifecycle_and_timeline(self, env: Env, tokens: dict[str, dict[str, str]]) -> None:
        started = await env.client.post(RUNS, headers=tokens["engineer"], json={"incident": "INC-0007"})
        assert started.status_code == 202, started.text
        run = started.json()
        assert (run["status"], run["trigger"], run["incident_key"]) == ("running", "manual", "INC-0007")
        assert run["triggered_by"] and run["provider"] == "mock" and run["duration_seconds"] is None

        await env.runs.wait(uuid.UUID(run["id"]))
        detail = (await env.client.get(f"{RUNS}/{run['id']}", headers=tokens["viewer"])).json()
        assert detail["status"] == "completed", detail["error"]
        assert detail["result"]["analysis"]["root_cause_service"] == "payment-service"
        assert detail["result"]["remediation"]["requires_approval"] is True
        assert detail["total_tokens"] > 0 and detail["tokens_estimated"] is True
        assert detail["duration_seconds"] is not None and detail["tool_calls"] > 0
        nodes = [s["node"] for s in detail["steps"] if s["kind"] == "node"]
        assert nodes[0] == "intake" and nodes[-1] == "finalize"
        assert [s["seq"] for s in detail["steps"]] == sorted(s["seq"] for s in detail["steps"])
        assert {s["kind"] for s in detail["steps"]} >= {"node", "tool_call", "llm_call"}

        assert env.incidents.transitions == ["INVESTIGATING", "OPEN"]
        assert len(env.incidents.analyses) == 1
        finished = env.bus.envelopes(AGENT_EVENTS, "agent.run_finished")
        assert finished and finished[-1].data["status"] == "completed"

        page = (
            await env.client.get(
                RUNS, headers=tokens["viewer"], params={"incident_id": INCIDENT_ID, "status": "completed"}
            )
        ).json()
        assert page["total"] == 1 and page["items"][0]["id"] == run["id"]
        assert (await env.client.get(RUNS, headers=tokens["viewer"], params={"status": "failed"})).json()["total"] == 0
        assert (await env.client.get(RUNS, headers=tokens["viewer"], params={"status": "bogus"})).status_code == 422

        usage = (await env.client.get("/api/v1/agent/usage", headers=tokens["viewer"])).json()
        assert usage["runs"] == 1 and usage["by_status"] == {"completed": 1}
        assert usage["total_tokens"] == detail["total_tokens"] and usage["estimated"] is True
        assert usage["per_model"][0]["model"].startswith("mock/") and len(usage["per_day"]) == 1

    async def test_one_running_investigation_per_incident(
        self, make_env: Callable[..., Any], tokens: dict[str, dict[str, str]]
    ) -> None:
        async with make_env(Scenario(tool_delay=0.05), auto_investigate=False) as env:
            first = await env.client.post(RUNS, headers=tokens["engineer"], json={"incident": "INC-0007"})
            second = await env.client.post(RUNS, headers=tokens["engineer"], json={"incident": "INC-0007"})
            assert (first.status_code, second.status_code) == (202, 409)
            assert second.headers["content-type"].startswith("application/problem+json")
            await env.wait_all()
            third = await env.client.post(RUNS, headers=tokens["engineer"], json={"incident": "INC-0007"})
            assert third.status_code == 202  # allowed again once the first run finished
            await env.wait_all()

    async def test_rbac_and_not_found(self, env: Env, tokens: dict[str, dict[str, str]]) -> None:
        assert (await env.client.get(RUNS)).status_code == 401
        assert (await env.client.post(RUNS, headers=tokens["viewer"], json={"incident": "INC-0007"})).status_code == 403
        assert (await env.client.get(f"{RUNS}/{uuid.uuid4()}", headers=tokens["viewer"])).status_code == 404
        assert (await env.client.post(RUNS, headers=tokens["engineer"], json={"incident": ""})).status_code == 422
        assert env.incidents.transitions == []


class TestSettings:
    async def test_settings_hide_secrets(self, make_env: Callable[..., Any], tokens: dict[str, dict[str, str]]) -> None:
        async with make_env(auto_investigate=False, llm_api_key=SecretStr("sk-very-secret")) as env:
            response = await env.client.get("/api/v1/agent/settings", headers=tokens["viewer"])
            body = response.json()
            assert body["provider"] == "mock" and body["base_url"] is None and body["api_key_configured"] is True
            assert body["remediation_allowlist"] == [
                "inventory-service",
                "order-service",
                "payment-service",
                "user-service",
            ]
            assert "sk-very-secret" not in response.text

    async def test_provider_check_requires_settings_write(self, env: Env, tokens: dict[str, dict[str, str]]) -> None:
        assert (await env.client.post("/api/v1/agent/settings/test", headers=tokens["engineer"])).status_code == 403
        ok = await env.client.post("/api/v1/agent/settings/test", headers=tokens["admin"])
        assert ok.status_code == 200 and ok.json()["ok"] is True and ok.json()["reply"] == "pong"

    async def test_provider_check_failure_is_503(
        self, make_env: Callable[..., Any], tokens: dict[str, dict[str, str]]
    ) -> None:
        class Down(MockProvider):
            async def health(self) -> dict[str, Any]:
                raise ConnectionError("connection refused")

        async with make_env(llm=Down(), auto_investigate=False) as env:
            response = await env.client.post("/api/v1/agent/settings/test", headers=tokens["admin"])
            assert response.status_code == 503 and "connection refused" in response.json()["detail"]


class TestAutoInvestigation:
    async def test_new_incidents_at_or_above_threshold_are_investigated(self, make_env: Callable[..., Any]) -> None:
        async with make_env(auto_investigate_min_severity="high") as env:
            await env.bus.publish(INCIDENTS_EVENTS, incident_created(Severity.MEDIUM))
            assert env.runs._tasks == {}

            envelope = await env.bus.publish(INCIDENTS_EVENTS, incident_created(Severity.CRITICAL))
            await env.bus.publish_envelope(INCIDENTS_EVENTS, envelope)  # redelivery is ignored
            await env.wait_all()
            runs, total = await env.runs.list_runs(incident_id=None, status=None, limit=10, offset=0)
            assert total == 1 and (runs[0].trigger, runs[0].status) == ("auto", "completed")
            assert not env.bus.envelopes(f"{INCIDENTS_EVENTS}.dlq")

    async def test_disabled_auto_investigation(self, make_env: Callable[..., Any]) -> None:
        async with make_env(auto_investigate=False) as env:
            await env.bus.publish(INCIDENTS_EVENTS, incident_created(Severity.CRITICAL))
            assert env.runs._tasks == {}


async def test_runs_interrupted_by_a_restart_are_marked_failed(
    database: Database, make_env: Callable[..., Any], tokens: dict[str, dict[str, str]]
) -> None:
    async with database.session() as session:
        stale = AgentRun(
            incident_id=uuid.UUID(INCIDENT_ID),
            trigger="manual",
            status="running",
            provider="mock",
            model="mock-reasoner",
        )
        session.add(stale)
    async with make_env(auto_investigate=False) as env:
        detail = (await env.client.get(f"{RUNS}/{stale.id}", headers=tokens["viewer"])).json()
        assert (detail["status"], detail["error"]) == ("failed", "Interrupted by a service restart")
        assert detail["finished_at"] is not None


class TestApprovalResumption:
    async def test_approval_decided_event_resumes_the_paused_run(self, make_env: Callable[..., Any]) -> None:
        async with make_env(auto_investigate=False, request_approvals=True) as env:
            run = await env.runs.start(await env.incidents.get(INCIDENT_ID), trigger="manual", actor="t")
            await env.wait_all()
            [approval] = env.incidents.approvals.values()
            stored, _ = await env.runs.get(run.id)
            assert stored.status == "awaiting_approval"

            env.incidents.decide(approval["id"], "approved")
            decided = ApprovalDecided(
                approval_id=uuid.UUID(approval["id"]),
                incident_id=uuid.UUID(INCIDENT_ID),
                agent_run_id=run.id,
                action="restart_demo_service",
                parameters={"service": "payment-service"},
                risk_level=RiskLevel.MEDIUM,
                status=ApprovalStatus.APPROVED,
                decided_by="alice@example.com",
            )
            await env.bus.publish(APPROVALS_EVENTS, decided)
            await env.wait_all()
            stored, _ = await env.runs.get(run.id)
            assert (stored.status, stored.result["outcome"]) == ("completed", "resolved")

            # A duplicate or unrelated decision is ignored without errors.
            await env.bus.publish(APPROVALS_EVENTS, decided)
            await env.bus.publish(APPROVALS_EVENTS, decided.model_copy(update={"agent_run_id": None}))
            assert not env.bus.envelopes(f"{APPROVALS_EVENTS}.dlq")

    async def test_startup_reconciles_decisions_made_while_the_agent_was_down(
        self, make_env: Callable[..., Any]
    ) -> None:
        async with make_env(auto_investigate=False, request_approvals=True) as env:
            run = await env.runs.start(await env.incidents.get(INCIDENT_ID), trigger="manual", actor="t")
            await env.wait_all()
            [approval] = env.incidents.approvals.values()
            env.incidents.decide(approval["id"], "rejected")  # no event delivered
            assert await env.runs.reconcile_waiting() == 1
            await env.wait_all()
            stored, _ = await env.runs.get(run.id)
            assert (stored.status, stored.result["outcome"]) == ("completed", "rejected")

    async def test_awaiting_runs_are_listed(
        self, make_env: Callable[..., Any], tokens: dict[str, dict[str, str]]
    ) -> None:
        async with make_env(auto_investigate=False, request_approvals=True) as env:
            await env.client.post(RUNS, headers=tokens["engineer"], json={"incident": "INC-0007"})
            await env.wait_all()
            page = (await env.client.get(RUNS, headers=tokens["viewer"], params={"status": "awaiting_approval"})).json()
            assert page["total"] == 1 and page["items"][0]["finished_at"] is None
            again = await env.client.post(RUNS, headers=tokens["engineer"], json={"incident": "INC-0007"})
            assert again.status_code == 409

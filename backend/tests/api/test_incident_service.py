"""Incident management service tests (FR-DET-1..10)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from datetime import timedelta

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy.exc import IntegrityError

from agentops.common.config import Environment
from agentops.common.db import Database, utcnow
from agentops.common.events import InMemoryEventBus
from agentops.common.security.tokens import TokenType
from agentops.contracts.events import ApprovalStatus, LogIngested, LogLevel, MetricsSnapshot
from agentops.contracts.topics import AUDIT_EVENTS, INCIDENTS_EVENTS, LOGS_INGESTED, METRICS_SNAPSHOTS
from agentops.incidents.config import IncidentSettings
from agentops.incidents.domain import DEFAULT_RULES, EvidenceItem, Recovery, Signal, describe, fingerprint_for
from agentops.incidents.main import IncidentContainer, build_container, create_incident_app
from agentops.incidents.models import ApprovalRequest, Incident
from agentops.incidents.service import IncidentManager, SignalAction
from agentops.incidents.topology import StaticTopology
from tests.conftest import DATABASE_URL, TEST_JWT_SECRET, bearer

RULES = {r.id: r for r in DEFAULT_RULES}
TOPOLOGY = StaticTopology([("order-service", "payment-service"), ("order-service", "user-service")])


@dataclass
class Env:
    app: FastAPI
    client: httpx.AsyncClient
    bus: InMemoryEventBus

    @property
    def container(self) -> IncidentContainer:
        container: IncidentContainer = self.app.state.container
        return container

    @property
    def manager(self) -> IncidentManager:
        return self.container.manager

    def events(self, event_type: str | None = None) -> list[dict[str, object]]:
        return [e.data for e in self.bus.envelopes(INCIDENTS_EVENTS, event_type)]


@pytest.fixture
async def env(database: Database, redis: Redis) -> AsyncIterator[Env]:
    bus = InMemoryEventBus("incident-service")
    settings = IncidentSettings(
        environment=Environment.TEST,
        database_url=DATABASE_URL,
        kafka_enabled=False,
        jwt_secret=SecretStr(TEST_JWT_SECRET),
        log_json=False,
        log_level="WARNING",
        rules_cache_seconds=0,
    )

    def factory(s: IncidentSettings) -> IncidentContainer:
        return build_container(s, redis=redis, bus=bus, db=database, topology=TOPOLOGY)

    app = create_incident_app(settings, container_factory=factory)
    transport = httpx.ASGITransport(app=app)
    async with (
        LifespanManager(app),
        httpx.AsyncClient(transport=transport, base_url="http://incidents") as client,
    ):
        yield Env(app, client, bus)


def signal(rule_id: str, service: str, *, first_seconds_ago: int = 30, evidence: int = 1) -> Signal:
    rule = RULES[rule_id]
    now = utcnow()
    title, description = describe(rule, service, 0.5)
    items = tuple(
        EvidenceItem(kind="metric", service=service, observed_at=now, summary=f"evidence {i}", data={"i": i})
        for i in range(evidence)
    )
    return Signal(
        rule=rule,
        service=service,
        fingerprint=fingerprint_for(rule, service),
        title=title,
        description=description,
        observed_at=now,
        first_observed_at=now - timedelta(seconds=first_seconds_ago),
        evidence=items,
    )


class TestDetectionPipeline:
    async def test_metric_snapshots_on_the_bus_open_an_incident(self, env: Env, make_token: Callable[..., str]) -> None:
        for i in range(2):
            await env.bus.publish(
                METRICS_SNAPSHOTS,
                MetricsSnapshot(
                    service="payment-service",
                    timestamp=utcnow() + timedelta(seconds=15 * i),
                    up=True,
                    error_rate=0.42,
                    request_rate=3.0,
                ),
            )
        [created] = env.events("incident.created")
        assert created["rule_id"] == "http_5xx_rate"
        assert created["status"] == "OPEN" and created["severity"] == "high"

        headers = bearer(make_token(role="viewer"))
        incident = (await env.client.get(f"/api/v1/incidents/{created['incident_id']}", headers=headers)).json()
        assert incident["key"] == "INC-0001"
        assert incident["affected_services"] == ["payment-service"]
        evidence = (await env.client.get(f"/api/v1/incidents/{incident['id']}/evidence", headers=headers)).json()
        assert evidence[0]["kind"] == "metric" and evidence[0]["data"]["value"] == 0.42

    async def test_db_error_logs_open_an_incident_with_log_evidence(
        self, env: Env, make_token: Callable[..., str]
    ) -> None:
        for i in range(3):
            await env.bus.publish(
                LOGS_INGESTED,
                LogIngested(
                    id=100 + i,
                    timestamp=utcnow(),
                    service="payment-service",
                    level=LogLevel.ERROR,
                    message="Database connection failed: ConnectionRefusedError: [Errno 111] Connection refused",
                    exception_type="ConnectionRefusedError",
                    trace_id=f"trace-{i}",
                ),
            )
        [created] = env.events("incident.created")
        assert created["rule_id"] == "db_connection_failure"
        evidence = (
            await env.client.get(
                f"/api/v1/incidents/{created['incident_id']}/evidence",
                headers=bearer(make_token()),
                params={"kind": "log"},
            )
        ).json()
        assert [e["ref_id"] for e in evidence] == ["100", "101", "102"]
        assert evidence[0]["data"]["trace_id"] == "trace-0"


class TestDeduplicationAndCorrelation:
    async def test_same_fingerprint_increments_occurrences(self, env: Env) -> None:
        first = await env.manager.handle_signal(signal("http_5xx_rate", "payment-service"))
        again = await env.manager.handle_signal(signal("http_5xx_rate", "payment-service"))
        assert first.action == SignalAction.CREATED
        assert again.action == SignalAction.DEDUPLICATED and again.incident_id == first.incident_id
        async with env.container.db.session() as session:
            incident = await session.get(Incident, first.incident_id)
            assert incident is not None and incident.occurrence_count == 2
        assert len(env.events("incident.created")) == 1
        assert len(env.events("incident.updated")) == 1

    async def test_other_rule_on_same_service_is_correlated_and_escalates(
        self, env: Env, make_token: Callable[..., str]
    ) -> None:
        first = await env.manager.handle_signal(signal("high_latency", "payment-service"))  # medium
        second = await env.manager.handle_signal(signal("service_unavailable", "payment-service"))  # critical
        assert second.action == SignalAction.CORRELATED and second.incident_id == first.incident_id
        incident = (await env.client.get(f"/api/v1/incidents/{first.number}", headers=bearer(make_token()))).json()
        assert incident["severity"] == "critical"
        assert incident["related_fingerprints"] == ["service_unavailable:payment-service"]
        types = [
            e["type"]
            for e in (
                await env.client.get(f"/api/v1/incidents/{first.number}/timeline", headers=bearer(make_token()))
            ).json()
        ]
        assert types == ["created", "signal_correlated", "severity_changed"]
        # A repeat of the correlated rule deduplicates into the same incident.
        third = await env.manager.handle_signal(signal("service_unavailable", "payment-service"))
        assert third.action == SignalAction.DEDUPLICATED and third.incident_id == first.incident_id

    async def test_dependent_service_joins_the_incident(self, env: Env) -> None:
        root = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        caller = await env.manager.handle_signal(signal("http_5xx_rate", "order-service"))
        assert caller.action == SignalAction.CORRELATED and caller.incident_id == root.incident_id
        async with env.container.db.session() as session:
            incident = await session.get(Incident, root.incident_id)
            assert incident is not None and incident.affected_services == ["payment-service", "order-service"]

    async def test_unrelated_service_gets_its_own_incident(self, env: Env) -> None:
        a = await env.manager.handle_signal(signal("high_cpu", "payment-service"))
        b = await env.manager.handle_signal(signal("high_cpu", "inventory-service"))
        assert b.action == SignalAction.CREATED and b.incident_id != a.incident_id
        assert b.number == a.number + 1

    async def test_resolved_incidents_do_not_absorb_new_signals(self, env: Env, make_token: Callable[..., str]) -> None:
        first = await env.manager.handle_signal(signal("high_cpu", "payment-service"))
        await env.client.patch(
            f"/api/v1/incidents/{first.incident_id}",
            headers=bearer(make_token()),
            json={"status": "RESOLVED", "resolution_summary": "Scaled out"},
        )
        regression = await env.manager.handle_signal(signal("high_cpu", "payment-service"))
        assert regression.action == SignalAction.CREATED and regression.incident_id != first.incident_id

    async def resolve(self, env: Env, token: str, incident_id: object) -> None:
        response = await env.client.patch(
            f"/api/v1/incidents/{incident_id}",
            headers=bearer(token),
            json={"status": "RESOLVED", "resolution_summary": "Restarted payment-service"},
        )
        assert response.status_code == 200, response.text

    async def test_rate_window_tail_after_resolution_does_not_open_an_incident(
        self, env: Env, make_token: Callable[..., str]
    ) -> None:
        root = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        await self.resolve(env, make_token(), root.incident_id)
        # order-service's 5xx rate (1-minute window) still breaches although the cause is fixed.
        tail = await env.manager.handle_signal(signal("http_5xx_rate", "order-service", first_seconds_ago=40))
        assert tail.action == SignalAction.SETTLING and tail.incident_id == root.incident_id
        assert env.events("incident.created") and len(env.events("incident.created")) == 1

    async def test_breach_starting_after_a_manual_resolution_opens_an_incident(
        self, env: Env, make_token: Callable[..., str]
    ) -> None:
        root = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        await self.resolve(env, make_token(), root.incident_id)
        await asyncio.sleep(0.01)
        new = await env.manager.handle_signal(signal("http_5xx_rate", "order-service", first_seconds_ago=0))
        assert new.action == SignalAction.CREATED

    async def test_latency_right_after_an_executed_fix_is_held_until_settling_ends(
        self, env: Env, make_token: Callable[..., str]
    ) -> None:
        root = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        # The agent restarted payment-service (an executed approval), then the incident was resolved.
        async with env.container.db.session() as session:
            session.add(
                ApprovalRequest(
                    incident_id=root.incident_id,
                    action="restart_demo_service",
                    parameters={"service": "payment-service"},
                    reasoning="restart",
                    expected_impact="in-flight requests fail",
                    risk_level="medium",
                    status=ApprovalStatus.EXECUTED.value,
                    requested_by="AI Agent Service",
                    expires_at=utcnow() + timedelta(hours=1),
                )
            )
        await self.resolve(env, make_token(), root.incident_id)
        await asyncio.sleep(0.01)
        # Requests that were in flight during the restart push order-service's p95 up after the resolution.
        blip = await env.manager.handle_signal(signal("high_latency", "order-service", first_seconds_ago=0))
        assert blip.action == SignalAction.SETTLING and blip.incident_id == root.incident_id
        # Still breaching when the settling period is over: a real problem, so it opens an incident.
        env.manager._settle = timedelta(seconds=0)
        persisting = await env.manager.handle_signal(signal("high_latency", "order-service", first_seconds_ago=0))
        assert persisting.action == SignalAction.CREATED

    async def test_settling_ends_and_only_applies_to_windowed_rules(
        self, env: Env, make_token: Callable[..., str]
    ) -> None:
        root = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        await self.resolve(env, make_token(), root.incident_id)
        # Not a rate-window rule: a crash right after the fix is a real problem.
        down = await env.manager.handle_signal(signal("service_unavailable", "order-service", first_seconds_ago=40))
        assert down.action == SignalAction.CREATED
        # After the settling period a persisting breach opens an incident.
        env.manager._settle = timedelta(seconds=0)
        late = await env.manager.handle_signal(signal("http_5xx_rate", "user-service", first_seconds_ago=40))
        assert late.action in (SignalAction.CREATED, SignalAction.CORRELATED)

    async def test_database_rejects_two_active_incidents_with_one_fingerprint(self, env: Env) -> None:
        await env.manager.handle_signal(signal("high_cpu", "payment-service"))
        with pytest.raises(IntegrityError):
            async with env.container.db.session() as session:
                session.add(
                    Incident(
                        number=999,
                        title="dup",
                        severity="medium",
                        status="OPEN",
                        fingerprint="high_cpu:payment-service",
                        affected_services=[],
                        related_fingerprints=[],
                    )
                )

    async def test_evidence_is_capped_per_incident(self, env: Env, make_token: Callable[..., str]) -> None:
        env.container.manager._max_evidence = 5
        first = await env.manager.handle_signal(signal("high_cpu", "payment-service", evidence=4))
        await env.manager.handle_signal(signal("high_cpu", "payment-service", evidence=4))
        evidence = (
            await env.client.get(f"/api/v1/incidents/{first.incident_id}/evidence", headers=bearer(make_token()))
        ).json()
        assert len(evidence) == 5

    async def test_a_log_line_cited_by_two_signals_is_stored_once(
        self, env: Env, make_token: Callable[..., str]
    ) -> None:
        def citing(rule_id: str, refs: list[str]) -> Signal:
            base = signal(rule_id, "payment-service")
            items = tuple(
                EvidenceItem(
                    kind="log", ref_id=ref, service="payment-service", observed_at=base.observed_at, summary=ref
                )
                for ref in refs
            )
            return replace(base, evidence=items)

        first = await env.manager.handle_signal(citing("db_connection_failure", ["101", "102"]))
        await env.manager.handle_signal(citing("repeated_exceptions", ["102", "103", "103"]))
        evidence = (
            await env.client.get(f"/api/v1/incidents/{first.incident_id}/evidence", headers=bearer(make_token()))
        ).json()
        assert sorted(e["ref_id"] for e in evidence) == ["101", "102", "103"]

    async def test_resolved_incidents_can_be_listed_by_resolution_time(
        self, env: Env, make_token: Callable[..., str]
    ) -> None:
        older = await env.manager.handle_signal(signal("high_cpu", "payment-service"))
        newer = await env.manager.handle_signal(signal("high_cpu", "user-service"))
        token = make_token()
        await self.resolve(env, token, newer.incident_id)
        await self.resolve(env, token, older.incident_id)  # created first, resolved last
        page = (await env.client.get("/api/v1/incidents?status=RESOLVED&sort=resolved", headers=bearer(token))).json()
        assert [i["id"] for i in page["items"][:2]] == [str(older.incident_id), str(newer.incident_id)]
        default = (await env.client.get("/api/v1/incidents?status=RESOLVED", headers=bearer(token))).json()
        assert default["items"][0]["id"] == str(newer.incident_id)

    async def test_recovery_is_recorded_on_the_timeline(self, env: Env, make_token: Callable[..., str]) -> None:
        first = await env.manager.handle_signal(signal("high_cpu", "payment-service"))
        recorded = await env.manager.handle_recovery(
            Recovery("high_cpu", "payment-service", "high_cpu:payment-service", utcnow())
        )
        assert recorded
        assert not await env.manager.handle_recovery(Recovery("x", "y", "x:y", utcnow()))
        timeline = (
            await env.client.get(f"/api/v1/incidents/{first.incident_id}/timeline", headers=bearer(make_token()))
        ).json()
        assert timeline[-1]["type"] == "condition_cleared"


class TestIncidentApi:
    async def test_lifecycle_transitions_are_validated(self, env: Env, make_token: Callable[..., str]) -> None:
        engineer = bearer(make_token(role="engineer"))
        outcome = await env.manager.handle_signal(signal("http_5xx_rate", "payment-service"))
        url = f"/api/v1/incidents/INC-{outcome.number:04d}"
        invalid = await env.client.patch(url, headers=engineer, json={"status": "RESOLVING"})
        assert invalid.status_code == 409
        assert "allowed" in invalid.json()["detail"]
        for target in ("INVESTIGATING", "AWAITING_APPROVAL", "RESOLVING"):
            assert (await env.client.patch(url, headers=engineer, json={"status": target})).status_code == 200
        resolved = await env.client.patch(url, headers=engineer, json={"status": "RESOLVED", "comment": "verified"})
        body = resolved.json()
        assert body["status"] == "RESOLVED" and body["resolved_at"] is not None
        [event] = env.events("incident.resolved")
        assert event["previous_status"] == "RESOLVING"
        assert len(env.events("incident.status_changed")) == 3
        # Resolving also generates the incident report (FR-RPT), which is audited too.
        assert {e.data["action"] for e in env.bus.envelopes(AUDIT_EVENTS)} == {
            "incident.status_change",
            "report.generate",
        }

    async def test_rbac(self, env: Env, make_token: Callable[..., str]) -> None:
        outcome = await env.manager.handle_signal(signal("high_cpu", "payment-service"))
        viewer = bearer(make_token(role="viewer"))
        assert (await env.client.get("/api/v1/incidents")).status_code == 401
        assert (await env.client.get("/api/v1/incidents", headers=viewer)).status_code == 200
        assert (
            await env.client.patch(
                f"/api/v1/incidents/{outcome.incident_id}", headers=viewer, json={"status": "RESOLVED"}
            )
        ).status_code == 403
        assert (await env.client.post("/api/v1/incidents", headers=viewer, json={"title": "x" * 5})).status_code == 403

    async def test_agent_attaches_analysis(self, env: Env, make_token: Callable[..., str]) -> None:
        outcome = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        url = f"/api/v1/incidents/{outcome.incident_id}/analysis"
        body = {
            "ai_analysis": {"summary": "Connection pool exhausted", "confidence": 0.82, "run_id": "r-1"},
            "suggested_remediation": {
                "actions": [{"action": "restart_demo_service", "parameters": {"service": "payment-service"}}]
            },
            "summary": "Root cause: payment-service database connection pool (confidence 0.82)",
        }
        viewer = bearer(make_token(role="viewer"))
        agent = bearer(
            make_token(
                subject="agent-service", scopes=["incidents:read", "incidents:write"], token_type=TokenType.SERVICE
            )
        )
        assert (await env.client.put(url, headers=viewer, json=body)).status_code == 403
        assert (await env.client.put(url, headers=agent, json={**body, "summary": "x"})).status_code == 422

        response = await env.client.put(url, headers=agent, json=body)
        assert response.status_code == 200, response.text
        incident = response.json()
        assert incident["ai_analysis"]["confidence"] == 0.82
        assert incident["suggested_remediation"]["actions"][0]["action"] == "restart_demo_service"
        timeline = (await env.client.get(f"{url.removesuffix('/analysis')}/timeline", headers=viewer)).json()
        assert timeline[-1]["type"] == "analysis_ready" and timeline[-1]["data"]["actions"] == ["restart_demo_service"]
        assert env.events("incident.updated")
        missing = await env.client.put("/api/v1/incidents/INC-9999/analysis", headers=agent, json=body)
        assert missing.status_code == 404

    async def test_manual_incident_comments_and_filters(self, env: Env, make_token: Callable[..., str]) -> None:
        engineer = bearer(make_token(role="engineer"))
        created = await env.client.post(
            "/api/v1/incidents",
            headers=engineer,
            json={
                "title": "Checkout slow for EU customers",
                "severity": "low",
                "affected_services": ["order-service"],
            },
        )
        assert created.status_code == 201
        manual = created.json()
        assert manual["source"] == "manual" and manual["created_by"] == "engineer@agentops.test"
        await env.manager.handle_signal(signal("service_unavailable", "inventory-service"))
        assert (
            await env.client.post(
                f"/api/v1/incidents/{manual['id']}/comments",
                headers=engineer,
                json={"message": "Customer reports from Berlin"},
            )
        ).status_code == 204

        async def search(**params: object) -> list[str]:
            response = await env.client.get("/api/v1/incidents", headers=engineer, params=params)
            return [i["title"] for i in response.json()["items"]]

        assert await search(severity="critical") == ["inventory-service is unavailable"]
        assert await search(service="order-service") == ["Checkout slow for EU customers"]
        assert await search(q="checkout") == ["Checkout slow for EU customers"]
        assert len(await search(active="true")) == 2
        assert await search(status="RESOLVED") == []
        timeline = (await env.client.get(f"/api/v1/incidents/{manual['number']}/timeline", headers=engineer)).json()
        assert timeline[-1]["message"] == "Customer reports from Berlin"
        assert (await env.client.get("/api/v1/incidents/INC-9999", headers=engineer)).status_code == 404
        assert (await env.client.get(f"/api/v1/incidents/{uuid.uuid4()}", headers=engineer)).status_code == 404

    async def test_stats_report_mttd_and_mttr(self, env: Env, make_token: Callable[..., str]) -> None:
        engineer = bearer(make_token(role="engineer"))
        a = await env.manager.handle_signal(signal("high_cpu", "payment-service", first_seconds_ago=40))
        await env.manager.handle_signal(signal("service_unavailable", "inventory-service", first_seconds_ago=20))
        await env.client.patch(f"/api/v1/incidents/{a.incident_id}", headers=engineer, json={"status": "RESOLVED"})
        stats = (await env.client.get("/api/v1/incidents/stats", headers=engineer)).json()
        assert stats["active_total"] == 1
        assert stats["active_by_severity"]["critical"] == 1
        assert stats["created_in_window"] == 2 and stats["resolved_in_window"] == 1
        assert stats["mttd_seconds"] == pytest.approx(30, abs=2)
        assert stats["mttr_seconds"] is not None and stats["mttr_seconds"] >= 0
        assert {s["service"] for s in stats["top_services"]} == {"payment-service", "inventory-service"}


class TestRulesApi:
    async def test_rules_are_seeded_and_readable(self, env: Env, make_token: Callable[..., str]) -> None:
        rules = (await env.client.get("/api/v1/rules", headers=bearer(make_token(role="viewer")))).json()
        assert len(rules) == 8
        assert {r["id"] for r in rules} >= {"http_5xx_rate", "db_connection_failure", "kafka_consumer_lag"}

    async def test_only_admins_can_tune_rules(self, env: Env, make_token: Callable[..., str]) -> None:
        engineer, admin = bearer(make_token(role="engineer")), bearer(make_token(role="admin"))
        body = {"params": {"threshold": 0.2}, "severity": "critical"}
        assert (await env.client.put("/api/v1/rules/http_5xx_rate", headers=engineer, json=body)).status_code == 403
        updated = (await env.client.put("/api/v1/rules/http_5xx_rate", headers=admin, json=body)).json()
        assert updated["params"]["threshold"] == 0.2 and updated["params"]["consecutive"] == 2
        assert updated["severity"] == "critical"
        [audit] = env.bus.envelopes(AUDIT_EVENTS)
        assert audit.data["details"]["before"]["params"]["threshold"] == 0.05
        bad = await env.client.put("/api/v1/rules/http_5xx_rate", headers=admin, json={"params": {"threshold": 5}})
        assert bad.status_code == 422
        assert (await env.client.put("/api/v1/rules/nope", headers=admin, json={})).status_code == 404

    async def test_disabling_a_rule_stops_detection(self, env: Env, make_token: Callable[..., str]) -> None:
        await env.client.put(
            "/api/v1/rules/high_cpu", headers=bearer(make_token(role="admin")), json={"enabled": False}
        )
        for i in range(4):
            await env.bus.publish(
                METRICS_SNAPSHOTS,
                MetricsSnapshot(
                    service="payment-service",
                    timestamp=utcnow() + timedelta(seconds=15 * i),
                    up=True,
                    cpu_percent=99.0,
                ),
            )
        assert env.events("incident.created") == []

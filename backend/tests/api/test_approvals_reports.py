"""Approval requests and incident reports in the incident service (FR-HITL-2..3, FR-RPT-1)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest

from agentops.common.db import utcnow
from agentops.common.security.tokens import TokenType
from agentops.contracts.topics import APPROVALS_EVENTS, AUDIT_EVENTS
from agentops.incidents.approvals import canonical
from agentops.incidents.main import sweep_approvals
from agentops.incidents.models import ApprovalRequest
from agentops.incidents.reports import md
from tests.api import test_incident_service as incident_tests
from tests.api.test_incident_service import Env, signal
from tests.conftest import bearer

APPROVALS = "/api/v1/approvals"
env = incident_tests.env  # reuse the incident service fixture


def body(incident_id: Any, **overrides: Any) -> dict[str, Any]:
    return {
        "incident": str(incident_id),
        "action": "restart_demo_service",
        "parameters": {"service": "payment-service"},
        "reasoning": "Process exited",
        "expected_impact": "Short downtime",
        "risk_level": "medium",
        **overrides,
    }


@pytest.fixture
def tokens(make_token: Callable[..., str]) -> dict[str, dict[str, str]]:
    service = make_token(subject="mcp-server", token_type=TokenType.SERVICE, scopes=["approvals:validate"])
    return {
        "engineer": bearer(make_token("engineer")),
        "viewer": bearer(make_token("viewer")),
        "admin": bearer(make_token("admin", subject="00000000-0000-0000-0000-0000000000aa")),
        "service": bearer(service),
    }


class TestApprovals:
    async def test_request_validation_and_conflicts(self, env: Env, tokens: dict[str, dict[str, str]]) -> None:
        outcome = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        assert (
            await env.client.post(APPROVALS, headers=tokens["viewer"], json=body(outcome.incident_id))
        ).status_code == 403
        assert (
            await env.client.post(
                APPROVALS, headers=tokens["engineer"], json=body(outcome.incident_id, action="drop_database")
            )
        ).status_code == 422
        assert (
            await env.client.post(
                APPROVALS, headers=tokens["engineer"], json=body(outcome.incident_id, parameters={"cmd": ["rm"]})
            )
        ).status_code == 422
        assert (await env.client.post(APPROVALS, headers=tokens["engineer"], json=body("INC-9999"))).status_code == 404

        created = await env.client.post(APPROVALS, headers=tokens["engineer"], json=body(outcome.incident_id))
        assert created.status_code == 201, created.text
        approval = created.json()
        assert approval["status"] == "pending" and approval["requested_by"] == "engineer@agentops.test"
        duplicate = await env.client.post(
            APPROVALS,
            headers=tokens["engineer"],
            json=body(outcome.incident_id, parameters={"service": "payment-service"}),
        )
        assert duplicate.status_code == 409 and approval["id"] in duplicate.json()["detail"]
        [requested] = [e.data for e in env.bus.envelopes(APPROVALS_EVENTS, "approval.requested")]
        assert requested["reasoning"] == "Process exited" and requested["risk_level"] == "medium"

    async def test_translations_are_stored_for_known_languages(
        self, env: Env, tokens: dict[str, dict[str, str]]
    ) -> None:
        outcome = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        turkish = {"reasoning": "Süreç sonlandı", "expected_impact": "Kısa kesinti"}
        for bad in ({"en": turkish}, {"xx": turkish}, {"tr": {"reasoning": "ok ok", "expected_impact": "x"}}):
            refused = await env.client.post(
                APPROVALS, headers=tokens["engineer"], json={**body(outcome.incident_id), "translations": bad}
            )
            assert refused.status_code == 422, bad
        created = await env.client.post(
            APPROVALS, headers=tokens["engineer"], json={**body(outcome.incident_id), "translations": {"tr": turkish}}
        )
        assert created.status_code == 201, created.text
        assert created.json()["translations"] == {"tr": turkish}
        listed = (await env.client.get(APPROVALS, headers=tokens["viewer"])).json()["items"]
        assert listed[0]["translations"] == {"tr": turkish} and listed[0]["reasoning"] == "Process exited"

        await env.client.patch(
            f"/api/v1/incidents/{outcome.incident_id}",
            headers=tokens["engineer"],
            json={"status": "RESOLVED", "resolution_summary": "done"},
        )
        resolved = await env.client.post(
            APPROVALS,
            headers=tokens["engineer"],
            json=body(outcome.incident_id, parameters={"service": "order-service"}),
        )
        assert resolved.status_code == 409

    async def test_decisions(self, env: Env, tokens: dict[str, dict[str, str]]) -> None:
        outcome = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        approval = (await env.client.post(APPROVALS, headers=tokens["engineer"], json=body(outcome.incident_id))).json()
        url = f"{APPROVALS}/{approval['id']}"
        assert (await env.client.post(f"{url}/approve", headers=tokens["viewer"], json={})).status_code == 403
        assert (await env.client.post(f"{url}/reject", headers=tokens["engineer"], json={})).status_code == 422
        approved = await env.client.post(f"{url}/approve", headers=tokens["admin"], json={"comment": "ok"})
        assert approved.status_code == 200
        assert (approved.json()["status"], approved.json()["decided_by"]) == ("approved", "admin@agentops.test")
        again = await env.client.post(f"{url}/reject", headers=tokens["engineer"], json={"comment": "late"})
        assert again.status_code == 409
        audit = [
            (e.data["action"], e.data["outcome"])
            for e in env.bus.envelopes(AUDIT_EVENTS)
            if e.data["action"].startswith("approval.")
        ]
        assert audit == [
            ("approval.request", "success"),
            ("approval.approve", "success"),
            ("approval.reject", "denied"),
        ]

        page = (await env.client.get(APPROVALS, headers=tokens["viewer"], params={"status": "approved"})).json()
        assert page["total"] == 1 and page["items"][0]["id"] == approval["id"]
        assert (
            await env.client.get(APPROVALS, headers=tokens["viewer"], params={"incident_id": str(uuid.uuid4())})
        ).json()["total"] == 0
        assert (await env.client.get(f"{APPROVALS}/{uuid.uuid4()}", headers=tokens["viewer"])).status_code == 404

    async def test_validate_and_complete_are_service_only_and_single_use(
        self, env: Env, tokens: dict[str, dict[str, str]]
    ) -> None:
        outcome = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        approval = (await env.client.post(APPROVALS, headers=tokens["engineer"], json=body(outcome.incident_id))).json()
        url = f"{APPROVALS}/{approval['id']}"
        await env.client.post(f"{url}/approve", headers=tokens["engineer"], json={})
        claim = {"action": "restart_demo_service", "parameters": {"service": "payment-service"}}
        assert (await env.client.post(f"{url}/validate", headers=tokens["admin"], json=claim)).status_code == 403
        assert (
            await env.client.post(f"{url}/complete", headers=tokens["engineer"], json={"success": True})
        ).status_code == 403
        assert (
            await env.client.post(f"{url}/complete", headers=tokens["service"], json={"success": True})
        ).status_code == 409  # not claimed yet

        claimed = await env.client.post(f"{url}/validate", headers=tokens["service"], json=claim)
        assert claimed.status_code == 200 and claimed.json()["status"] == "executing"
        reused = await env.client.post(f"{url}/validate", headers=tokens["service"], json=claim)
        assert reused.status_code == 409 and "executing" in reused.json()["detail"]
        done = await env.client.post(
            f"{url}/complete",
            headers=tokens["service"],
            json={"success": False, "result": {"error": "container missing"}},
        )
        assert done.json()["status"] == "failed" and done.json()["execution_result"] == {"error": "container missing"}
        [executed] = [e.data for e in env.bus.envelopes(APPROVALS_EVENTS, "approval.executed")]
        assert executed["success"] is False
        assert (
            await env.client.post(f"{url}/complete", headers=tokens["service"], json={"success": True})
        ).status_code == 409

    async def test_expiry_is_applied_on_read(self, env: Env, tokens: dict[str, dict[str, str]]) -> None:
        outcome = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        approval = (
            await env.client.post(APPROVALS, headers=tokens["engineer"], json=body(outcome.incident_id, ttl_seconds=60))
        ).json()
        async with env.container.db.session() as session:
            row = await session.get(ApprovalRequest, uuid.UUID(approval["id"]))
            assert row is not None
            row.expires_at = utcnow() - timedelta(seconds=1)
        listed = (await env.client.get(APPROVALS, headers=tokens["viewer"])).json()
        assert listed["items"][0]["status"] == "expired"
        assert (
            await env.client.post(f"{APPROVALS}/{approval['id']}/approve", headers=tokens["engineer"], json={})
        ).status_code == 409
        # An expired approval no longer blocks a new request for the same action.
        assert (
            await env.client.post(APPROVALS, headers=tokens["engineer"], json=body(outcome.incident_id))
        ).status_code == 201

    async def test_sweeper_expires_and_announces_once(self, env: Env, tokens: dict[str, dict[str, str]]) -> None:
        outcome = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        approval = (await env.client.post(APPROVALS, headers=tokens["engineer"], json=body(outcome.incident_id))).json()
        assert await sweep_approvals(env.container) == 0
        async with env.container.db.session() as session:
            row = await session.get(ApprovalRequest, uuid.UUID(approval["id"]))
            assert row is not None
            row.expires_at = utcnow() - timedelta(seconds=1)
        assert await sweep_approvals(env.container) == 1
        assert await sweep_approvals(env.container) == 0
        expired = [e.data for e in env.bus.envelopes(APPROVALS_EVENTS, "approval.decided")]
        assert [(e["status"], e["decided_by"]) for e in expired] == [("expired", "system")]

    def test_canonical_parameters_ignore_key_order(self) -> None:
        assert canonical({"b": 1, "a": "x"}) == canonical({"a": "x", "b": 1}) == '{"a":"x","b":1}'
        assert canonical({"replicas": 2}) != canonical({"replicas": "2"})


class TestReports:
    async def test_generate_versions_export(self, env: Env, tokens: dict[str, dict[str, str]]) -> None:
        outcome = await env.manager.handle_signal(signal("db_connection_failure", "payment-service"))
        ref = str(outcome.incident_id)
        assert (await env.client.get(f"/api/v1/reports/{ref}", headers=tokens["viewer"])).status_code == 404
        assert (await env.client.post(f"/api/v1/reports/{ref}", headers=tokens["viewer"])).status_code == 403

        await env.client.put(
            f"/api/v1/incidents/{ref}/analysis",
            headers=tokens["engineer"],
            json={
                "ai_analysis": {
                    "summary": "Pool <script>alert(1)</script> exhausted",
                    "confidence": 0.8,
                    "confidence_level": "high",
                    "root_cause_service": "payment-service",
                    "primary_hypothesis": {"title": "Stale pool", "description": "dead sockets | broken"},
                    "alternative_hypotheses": [{"title": "DB down", "description": "x", "likelihood": 0.2}],
                    "evidence": [{"evidence_id": "log:11", "relevance": "connection refused"}],
                    "recommended_next_steps": ["Add pool health checks"],
                    "prompt_injection_detected": True,
                },
                "suggested_remediation": {
                    "actions": [
                        {
                            "action": "restart_demo_service",
                            "parameters": {"service": "payment-service"},
                            "rationale": "r",
                        }
                    ]
                },
                "summary": "analysis attached",
            },
        )
        approval = (await env.client.post(APPROVALS, headers=tokens["engineer"], json=body(ref))).json()
        await env.client.post(f"{APPROVALS}/{approval['id']}/approve", headers=tokens["engineer"], json={})
        await env.client.patch(
            f"/api/v1/incidents/{ref}",
            headers=tokens["engineer"],
            json={"status": "RESOLVED", "resolution_summary": "Restarted payment-service"},
        )

        # Resolution generated version 1 automatically and cancelled the approval that was never executed.
        auto = (await env.client.get(f"/api/v1/reports/{ref}", headers=tokens["viewer"])).json()
        assert auto["version"] == 1 and auto["generated_by"] == "engineer@agentops.test"
        cancelled = (await env.client.get(f"{APPROVALS}/{approval['id']}", headers=tokens["viewer"])).json()
        assert (cancelled["status"], cancelled["decided_by"]) == ("rejected", "system")
        [decided] = [
            e.data for e in env.bus.envelopes(APPROVALS_EVENTS, "approval.decided") if e.data["decided_by"] == "system"
        ]
        assert decided["status"] == "rejected"

        first = await env.client.post(f"/api/v1/reports/{ref}", headers=tokens["engineer"])
        assert first.status_code == 201, first.text
        report = first.json()
        structured, markdown = report["structured"], report["content_markdown"]
        assert report["version"] == 2 and structured["status"] == "RESOLVED"
        assert structured["preventive_recommendations"] == ["Add pool health checks"]
        assert structured["remediation"]["approvals"][0]["status"] == "rejected"
        assert "Resolved after" in structured["resolution_outcome"]
        # The approval was cancelled when a person resolved the incident: the report says so instead of a fix.
        assert structured["how_it_was_fixed"] == [
            'Restart payment-service: rejected by system ("Incident resolved before the action was executed"); '
            "not executed.",
            "Resolved by hand: Restarted payment-service",
        ]
        for heading in (
            "Executive summary",
            "Affected services",
            "Root cause analysis",
            "Supporting evidence",
            "Remediation steps",
            "How it was fixed",
            "Resolution outcome",
            "Preventive recommendations",
            "Timeline",
        ):
            assert f"## {heading}" in markdown
        assert "<script>" not in markdown and r"\<script\>" in markdown  # untrusted text is escaped
        assert r"dead sockets \| broken" in markdown and "possible prompt-injection" in markdown

        second = (await env.client.post(f"/api/v1/reports/{ref}", headers=tokens["engineer"])).json()
        assert second["version"] == 3
        versions = (await env.client.get(f"/api/v1/reports/{ref}/versions", headers=tokens["viewer"])).json()
        assert [v["version"] for v in versions] == [3, 2, 1]
        exported = await env.client.get(
            f"/api/v1/reports/{ref}/export", headers=tokens["viewer"], params={"version": 2}
        )
        assert exported.headers["content-type"].startswith("text/markdown")
        turkish = await env.client.get(
            f"/api/v1/reports/{ref}/export", headers=tokens["viewer"], params={"version": 2, "language": "tr"}
        )
        assert turkish.status_code == 200 and "-tr.md" in turkish.headers["content-disposition"]
        for heading in ("## Özet", "## Nasıl çözüldü", "## Sonuç", "## Kök neden analizi", "## Zaman çizelgesi"):
            assert heading in turkish.text
        assert "Elle çözüldü: Restarted payment-service" in turkish.text
        pdf = await env.client.get(
            f"/api/v1/reports/{ref}/export", headers=tokens["viewer"], params={"format": "pdf", "language": "tr"}
        )
        assert pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF")
        assert 'filename="INC-' in exported.headers["content-disposition"] and exported.text == markdown
        pdf = await env.client.get(f"/api/v1/reports/{ref}/export", headers=tokens["viewer"], params={"format": "pdf"})
        assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
        assert pdf.content.startswith(b"%PDF") and ".pdf" in pdf.headers["content-disposition"]
        assert (
            await env.client.get(f"/api/v1/reports/{ref}/export", headers=tokens["viewer"], params={"format": "docx"})
        ).status_code == 422
        assert (
            await env.client.get(f"/api/v1/reports/{ref}/export", headers=tokens["viewer"], params={"version": 9})
        ).status_code == 404
        timeline = (await env.client.get(f"/api/v1/incidents/{ref}/timeline", headers=tokens["viewer"])).json()
        types = [e["type"] for e in timeline]
        assert types.count("report_generated") == 3 and "approval_cancelled" in types

    async def test_report_without_analysis_states_it(self, env: Env, tokens: dict[str, dict[str, str]]) -> None:
        outcome = await env.manager.handle_signal(signal("high_cpu", "inventory-service"))
        report = (await env.client.post(f"/api/v1/reports/{outcome.incident_id}", headers=tokens["engineer"])).json()
        assert "No AI root cause analysis is attached" in report["content_markdown"]
        assert "No remediation was proposed or executed." in report["content_markdown"]
        assert report["structured"]["resolution_outcome"].startswith("Not resolved")


def test_markdown_escaping() -> None:
    assert md("a | b [link](http://x) `code`\nnext") == r"a \| b \[link\]\(http://x\) \`code\` next"
    assert md("x" * 20, limit=5) == "xxxx…"

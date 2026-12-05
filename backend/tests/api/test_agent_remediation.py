"""Human-in-the-loop remediation (FR-AGT-7, FR-HITL): the run pauses for approvals, resumes on decisions,
executes approved actions through write tools, verifies recovery and concludes the incident."""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from agentops.agent.models import AgentRun
from agentops.agent.runs import RunService
from agentops.common.errors import UpstreamError
from agentops.contracts.topics import REMEDIATION_EVENTS
from tests.api import test_agent_workflow as wf
from tests.api.test_agent_workflow import INCIDENT_ID, FakeIncidents, Harness, Scenario

make_harness = wf.make_harness  # reuse the workflow harness fixture


async def paused(harness: Harness) -> tuple[AgentRun, dict[str, Any]]:
    run = await harness.investigate()
    assert run.status == "awaiting_approval", run.error
    [approval] = harness.incidents.approvals.values()
    return run, approval


async def resume(harness: Harness, run: AgentRun, decision: dict[str, Any]) -> AgentRun:
    assert await harness.runs.resume(run.id, decision)
    await harness.runs.wait(run.id, timeout=30)
    stored, _ = await harness.runs.get(run.id)
    return stored


def approved_harness(make_harness: Any, scenario: Scenario | None = None, **settings: Any) -> Harness:
    settings.setdefault("verify_interval_seconds", 0.01)
    harness: Harness = make_harness(scenario=scenario, request_approvals=True, **settings)
    return harness


async def test_approved_restart_is_executed_verified_and_resolves(make_harness: Any) -> None:
    harness = approved_harness(make_harness)
    run, approval = await paused(harness)
    request = approval["request"]
    assert (request["action"], request["parameters"], request["agent_run_id"]) == (
        "restart_demo_service",
        {"service": "payment-service"},
        str(run.id),
    )
    assert request["risk_level"] in {"low", "medium", "high"} and request["evidence"]
    assert harness.incidents.transitions == ["INVESTIGATING", "AWAITING_APPROVAL"]
    assert len(harness.incidents.analyses) == 1 and run.finished_at is None
    request = approval["request"]
    assert "(root cause: payment-service logs repeated database connection failures" in request["reasoning"]
    turkish = request["translations"]["tr"]
    assert turkish["reasoning"].startswith("payment-service veritabanına bağlanamıyor;")
    assert "(kök neden: payment-service art arda veritabanı bağlantı hataları" in turkish["reasoning"]
    assert turkish["expected_impact"].startswith("payment-service yeniden başlarken")
    assert not harness.scenario.restarted
    paused_tokens, _ = run.prompt_tokens, run.completion_tokens

    done = await resume(harness, run, harness.incidents.decide(approval["id"], "approved"))
    assert done.status == "completed", done.error
    assert done.result["outcome"] == "resolved"
    assert harness.incidents.transitions == ["INVESTIGATING", "AWAITING_APPROVAL", "RESOLVING", "RESOLVED"]
    summary = harness.incidents.incident["resolution_summary"]
    assert "approved by alice@example.com" in summary and "payment-service healthy" in summary
    [execution] = done.result["executions"]
    assert execution["success"] and execution["approval_id"] == approval["id"]
    assert ("restart_demo_service", {"service": "payment-service", "approval_id": approval["id"]}) in [
        (n, {k: str(v) for k, v in a.items()}) for n, a in harness.scenario.calls
    ]
    assert done.result["verification"]["verified"] is True
    assert done.finished_at is not None and done.prompt_tokens >= paused_tokens > 0

    _, steps = await harness.runs.get(run.id)
    seqs = [s.seq for s in steps]
    assert seqs == list(range(1, len(seqs) + 1))  # one timeline across both segments
    nodes = [s.node for s in steps if s.kind == "node"]
    assert nodes[-5:] == ["request_approval", "await_decision", "execute_actions", "verify", "conclude"]
    executed = [e.data for e in harness.bus.envelopes(REMEDIATION_EVENTS, "remediation.executed")]
    verified = [e.data for e in harness.bus.envelopes(REMEDIATION_EVENTS, "remediation.verified")]
    assert executed[0]["success"] is True and verified[0]["verified"] is True


async def test_rejection_hands_the_incident_back(make_harness: Any) -> None:
    harness = approved_harness(make_harness)
    run, approval = await paused(harness)
    done = await resume(harness, run, harness.incidents.decide(approval["id"], "rejected"))
    assert (done.status, done.result["outcome"]) == ("completed", "rejected")
    assert harness.incidents.transitions[-1] == "OPEN" and not harness.scenario.restarted
    expired_harness = approved_harness(make_harness)
    run, approval = await paused(expired_harness)
    done = await resume(expired_harness, run, expired_harness.incidents.decide(approval["id"], "expired", by="system"))
    assert done.result["outcome"] == "rejected"


async def test_failed_restart_fails_the_incident(make_harness: Any) -> None:
    harness = approved_harness(make_harness, Scenario(restart_error="Docker socket proxy denied POST /containers"))
    run, approval = await paused(harness)
    done = await resume(harness, run, harness.incidents.decide(approval["id"], "approved"))
    assert done.result["outcome"] == "failed" and harness.incidents.transitions[-2:] == ["RESOLVING", "FAILED"]
    assert done.result["executions"][0]["error"].startswith("Docker socket proxy denied")
    assert "verification" not in done.result or done.result["verification"] is None
    executed = [e.data for e in harness.bus.envelopes(REMEDIATION_EVENTS, "remediation.executed")]
    assert executed[0]["success"] is False


async def test_unverified_recovery_fails_the_incident(make_harness: Any) -> None:
    harness = approved_harness(make_harness, Scenario(recovers=False), verify_timeout_seconds=0.1)
    run, approval = await paused(harness)
    done = await resume(harness, run, harness.incidents.decide(approval["id"], "approved"))
    assert done.result["outcome"] == "failed" and harness.incidents.transitions[-1] == "FAILED"
    service = done.result["verification"]["services"]["payment-service"]
    assert service["verified"] is False and service["checks"] >= 2 and service["status"] == "degraded"


async def test_decision_before_the_interrupt_needs_no_resume(make_harness: Any) -> None:
    class InstantApproval(FakeIncidents):
        async def request_approval(self, request: dict[str, Any]) -> dict[str, Any]:
            created = await super().request_approval(request)
            self.decide(created["id"], "approved")  # decided before the run reaches the interrupt
            return created

    harness = approved_harness(make_harness)
    harness.runs._workflow.incidents = InstantApproval()  # type: ignore[assignment]
    harness.incidents = harness.runs._workflow.incidents  # type: ignore[assignment]
    run = await harness.investigate()
    assert (run.status, run.result["outcome"]) == ("completed", "resolved")


async def test_manual_resolution_while_waiting(make_harness: Any) -> None:
    harness = approved_harness(make_harness)
    run, approval = await paused(harness)
    harness.incidents.incident["status"] = "RESOLVED"
    done = await resume(harness, run, harness.incidents.decide(approval["id"], "approved"))
    assert (done.status, done.result["outcome"]) == ("completed", "resolved_manually")
    assert not harness.scenario.restarted


async def test_failed_approval_requests_hand_back(make_harness: Any) -> None:
    class Refusing(FakeIncidents):
        async def request_approval(self, request: dict[str, Any]) -> dict[str, Any]:
            raise UpstreamError("POST /api/v1/approvals failed with HTTP 409: open approval exists")

    harness = approved_harness(make_harness)
    harness.runs._workflow.incidents = Refusing()  # type: ignore[assignment]
    harness.incidents = harness.runs._workflow.incidents  # type: ignore[assignment]
    run = await harness.investigate()
    assert (run.status, run.result["outcome"]) == ("completed", "rejected")
    assert harness.incidents.transitions[-1] == "OPEN"


async def test_resume_guards_and_lost_checkpoints(make_harness: Any) -> None:
    harness = approved_harness(make_harness)
    run, approval = await paused(harness)
    decision = harness.incidents.decide(approval["id"], "approved")

    # A replica with a fresh in-memory checkpointer has no state for this run.
    workflow = harness.runs._workflow
    amnesiac = RunService(
        settings=workflow.settings,
        db=harness.database,
        bus=harness.bus,
        redis=harness.runs._redis,
        workflow=workflow,
        graph=workflow.compile(InMemorySaver()),
    )
    assert await amnesiac.resume(run.id, decision)
    await amnesiac.wait(run.id)
    lost, _ = await amnesiac.get(run.id)
    assert lost.status == "failed" and "checkpoint is not available" in (lost.error or "")
    assert await harness.runs.resume(run.id, decision) is False  # no longer waiting
    assert not harness.scenario.restarted


async def test_paused_runs_block_new_investigations_and_survive_only_with_persistence(make_harness: Any) -> None:
    harness = approved_harness(make_harness)
    run, _ = await paused(harness)
    from agentops.common.errors import ConflictError

    try:
        await harness.runs.start(await harness.incidents.get(INCIDENT_ID), trigger="manual", actor="t")
        raise AssertionError("expected a conflict")
    except ConflictError:
        pass
    assert await harness.runs.mark_interrupted() == 0  # resumable (default): the paused run is kept
    harness.runs._resumable = False
    assert await harness.runs.mark_interrupted() == 1
    stored, _ = await harness.runs.get(run.id)
    assert stored.status == "failed"

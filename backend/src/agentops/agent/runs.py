"""Agent run lifecycle: start, execute with limits, pause for approvals and resume, record the execution
timeline, report usage."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections import defaultdict
from datetime import timedelta
from typing import Any

from langgraph.types import Command
from prometheus_client import Counter, Histogram
from redis.asyncio import Redis
from sqlalchemy import func, select, update

from agentops.agent.config import AgentSettings
from agentops.agent.models import AgentRun, AgentStep
from agentops.agent.provider_settings import ProviderSettingsStore
from agentops.agent.workflow import InvestigationWorkflow, RunContext
from agentops.common.db import Database, utcnow
from agentops.common.errors import ConflictError, NotFoundError
from agentops.common.events import EventBus
from agentops.common.logging import get_logger
from agentops.common.redis import DistributedLock
from agentops.contracts.events import (
    AgentAnalysisCompleted,
    AgentRunFinished,
    AgentRunStarted,
    AgentStepCompleted,
    EventPayload,
)
from agentops.contracts.events import (
    TokenUsage as EventTokens,
)
from agentops.contracts.topics import AGENT_EVENTS, REMEDIATION_EVENTS
from agentops.llm.base import TokenUsage

logger = get_logger(__name__)

RUNS = Counter("agentops_agent_runs_total", "Agent runs by final status", ["status"])
# Known label combinations start at 0, so increase()/rate() also count the first event after a restart.
for _status in ("completed", "failed", "timed_out", "cancelled"):
    RUNS.labels(_status)
TOKENS = Counter("agentops_llm_tokens_total", "LLM tokens consumed by the agent", ["provider", "model", "kind"])
RUN_DURATION = Histogram(
    "agentops_agent_run_duration_seconds", "Agent run duration", buckets=(1, 5, 10, 30, 60, 120, 300, 600)
)


def _truncate(value: Any, limit: int = 2000) -> Any:
    text = str(value)
    return value if len(text) <= limit else text[:limit] + "…"


class DbStepRecorder:
    """Persists each node, tool call and LLM call as an execution-timeline step and streams it."""

    def __init__(
        self,
        db: Database,
        bus: EventBus,
        run_id: uuid.UUID,
        incident_id: uuid.UUID,
        *,
        seq: int = 0,
        tool_calls: int = 0,
    ) -> None:
        self._db = db
        self._bus = bus
        self._run_id = run_id
        self._incident_id = incident_id
        # A resumed run continues the numbering of its earlier segments.
        self.seq = seq
        self.tool_calls = tool_calls

    async def step(
        self,
        node: str,
        kind: str,
        name: str,
        *,
        status: str,
        started: float,
        input: dict[str, Any],
        output: dict[str, Any],
        usage: TokenUsage | None = None,
        error: str | None = None,
    ) -> None:
        self.seq += 1
        if kind == "tool_call":
            self.tool_calls += 1
        finished = utcnow()
        duration_ms = int((time.perf_counter() - started) * 1000)
        async with self._db.session() as session:
            session.add(
                AgentStep(
                    run_id=self._run_id,
                    seq=self.seq,
                    node=node,
                    kind=kind,
                    name=name,
                    status=status,
                    started_at=finished - timedelta(milliseconds=duration_ms),
                    finished_at=finished,
                    duration_ms=duration_ms,
                    input={k: _truncate(v) for k, v in input.items()},
                    output={k: _truncate(v) for k, v in output.items()},
                    prompt_tokens=usage.prompt_tokens if usage else 0,
                    completion_tokens=usage.completion_tokens if usage else 0,
                    error=error,
                )
            )
        summary = error or ", ".join(f"{k}={_truncate(v, 120)}" for k, v in list(output.items())[:3])
        await self._bus.publish(
            AGENT_EVENTS,
            AgentStepCompleted(
                run_id=self._run_id,
                incident_id=self._incident_id,
                node=f"{node}:{name}" if kind != "node" else node,
                status="completed" if status == "completed" else "failed",
                summary=summary[:500],
                tokens=EventTokens(prompt=usage.prompt_tokens, completion=usage.completion_tokens)
                if usage
                else EventTokens(),
            ),
            key=str(self._incident_id),
        )


ACTIVE_RUN_STATUSES = ("running", "awaiting_approval")


class RunService:
    def __init__(
        self,
        *,
        settings: AgentSettings,
        db: Database,
        bus: EventBus,
        redis: Redis,
        workflow: InvestigationWorkflow,
        graph: Any,
        resumable: bool = True,
        provider_settings: ProviderSettingsStore | None = None,
    ) -> None:
        self._settings = settings
        self._provider_settings = provider_settings
        self._db = db
        self._bus = bus
        self._redis = redis
        self._workflow = workflow
        self._graph = graph
        #: False with the in-memory checkpointer: paused runs cannot survive a restart.
        self._resumable = resumable
        self._semaphore = asyncio.Semaphore(settings.max_concurrent_runs)
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    async def start(self, incident: dict[str, Any], *, trigger: str, actor: str | None) -> AgentRun:
        incident_id = uuid.UUID(incident["id"])
        if self._provider_settings is not None:
            # Another replica may have changed the provider from the dashboard.
            await self._provider_settings.refresh()
        lock = DistributedLock(self._redis, f"agent-run:{incident_id}", ttl_ms=10_000)
        async with lock.hold(timeout=5), self._db.session() as session:
            active = await session.scalar(
                select(func.count())
                .select_from(AgentRun)
                .where(AgentRun.incident_id == incident_id, AgentRun.status.in_(ACTIVE_RUN_STATUSES))
            )
            if active:
                raise ConflictError(f"An investigation is already active for {incident.get('key')}")
            run = AgentRun(
                incident_id=incident_id,
                incident_key=incident.get("key"),
                trigger=trigger,
                triggered_by=actor,
                status="running",
                provider=self._workflow.llm.name,
                model=self._workflow.llm.model,
            )
            session.add(run)
        await self._bus.publish(
            AGENT_EVENTS,
            AgentRunStarted(run_id=run.id, incident_id=incident_id, provider=run.provider, model=run.model),
            key=str(incident_id),
        )
        self._spawn(run.id, incident_id, None)
        logger.info("agent_run_started", run_id=str(run.id), incident=incident.get("key"), trigger=trigger)
        return run

    def _spawn(self, run_id: uuid.UUID, incident_id: uuid.UUID, resume: dict[str, Any] | None) -> None:
        self._tasks[run_id] = asyncio.create_task(
            self._execute(run_id, incident_id, resume), name=f"agent-run-{run_id}"
        )

    async def resume(self, run_id: uuid.UUID, decision: dict[str, Any]) -> bool:
        """Continue a run paused for approval with the decision. Only one resume can win (conditional update)."""
        async with self._db.session() as session:
            claimed = await session.execute(
                update(AgentRun)
                .where(AgentRun.id == run_id, AgentRun.status == "awaiting_approval")
                .values(status="running")
                .execution_options(synchronize_session=False)
            )
            if getattr(claimed, "rowcount", 0) != 1:
                return False
            run = await session.get(AgentRun, run_id)
            assert run is not None
            incident_id = run.incident_id
        logger.info(
            "agent_run_resumed",
            run_id=str(run_id),
            approval=decision.get("approval_id"),
            decision=decision.get("status"),
        )
        self._spawn(run_id, incident_id, decision)
        return True

    async def _decided_while_waiting(self, run_id: uuid.UUID, approvals: list[dict[str, Any]]) -> None:
        """Close the race where a decision arrives just before the run is marked awaiting_approval."""
        for approval in approvals:
            if approval.get("status") != "pending":
                continue
            try:
                current = await self._workflow.incidents.get_approval(approval["id"])
            except Exception as exc:
                logger.warning("approval_lookup_failed", approval_id=approval["id"], error=str(exc))
                continue
            if current["status"] != "pending":
                await self.resume(
                    run_id,
                    {
                        "approval_id": current["id"],
                        "status": current["status"],
                        "decided_by": current.get("decided_by"),
                        "comment": current.get("decision_comment"),
                    },
                )
                return

    async def reconcile_waiting(self) -> int:
        """At startup: resume paused runs whose approvals were decided while the service was down."""
        async with self._db.session() as session:
            waiting = list(
                (await session.execute(select(AgentRun).where(AgentRun.status == "awaiting_approval"))).scalars()
            )
        for run in waiting:
            await self._decided_while_waiting(run.id, run.result.get("approvals", []))
        return len(waiting)

    async def _last_position(self, run_id: uuid.UUID) -> tuple[int, int]:
        async with self._db.session() as session:
            seq = int(
                await session.scalar(
                    select(func.coalesce(func.max(AgentStep.seq), 0)).where(AgentStep.run_id == run_id)
                )
                or 0
            )
            run = await session.get(AgentRun, run_id)
            return seq, run.tool_calls if run else 0

    async def _execute(self, run_id: uuid.UUID, incident_id: uuid.UUID, resume: dict[str, Any] | None) -> None:
        async with self._semaphore:
            seq, tool_calls = await self._last_position(run_id) if resume else (0, 0)
            recorder = DbStepRecorder(self._db, self._bus, run_id, incident_id, seq=seq, tool_calls=tool_calls)

            async def publish(payload: EventPayload) -> None:
                await self._bus.publish(REMEDIATION_EVENTS, payload, key=str(incident_id))

            context = RunContext(recorder=recorder, publish=publish)
            config = {"configurable": {"thread_id": str(run_id)}, "recursion_limit": self._workflow.recursion_limit}
            started = time.perf_counter()
            status, error, result, iterations = "completed", None, {}, 0
            try:
                if resume is not None and not (await self._graph.aget_state(config)).next:
                    raise RuntimeError(
                        "The paused run's checkpoint is not available (the agent restarted with an in-memory "
                        "checkpointer); start a new investigation"
                    )
                async with asyncio.timeout(self._settings.run_timeout_seconds):
                    await self._workflow.tools.ensure_ready()  # tools are discovered from the MCP server
                    final = await self._graph.ainvoke(
                        Command(resume=resume)
                        if resume is not None
                        else {"run_id": str(run_id), "incident_id": str(incident_id)},
                        config=config,
                        context=context,
                    )
                iterations = int(final.get("iteration", 0))
                result = {
                    "analysis": final.get("analysis"),
                    "remediation": final.get("remediation"),
                    "rejected_actions": final.get("rejected_actions", []),
                    "rejected_tool_calls": final.get("rejected_tool_calls", []),
                    "services": final.get("services", []),
                    "evidence_count": len(final.get("evidence", [])),
                    "approvals": final.get("approvals", []),
                    "executions": final.get("executions", []),
                    "verification": final.get("verification"),
                    "outcome": final.get("outcome"),
                }
                if final.get("__interrupt__"):
                    status = "awaiting_approval"
            except TimeoutError:
                status, error = "timed_out", f"Run exceeded {self._settings.run_timeout_seconds:.0f}s"
            except asyncio.CancelledError:
                status, error = "cancelled", "Run interrupted by service shutdown"
            except Exception as exc:
                status, error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
                logger.exception("agent_run_failed", run_id=str(run_id))
            if status not in ("completed", "awaiting_approval"):
                with contextlib.suppress(Exception):
                    await self._workflow.incidents.set_status(
                        str(incident_id), "FAILED", f"AI investigation {status}: {error}"
                    )
            await self._finish(
                run_id,
                incident_id,
                status,
                error,
                result,
                iterations,
                context.usage,
                recorder.tool_calls,
                time.perf_counter() - started,
                first_segment=resume is None,
            )
            if status == "awaiting_approval":
                await self._decided_while_waiting(run_id, result["approvals"])
            if status == "cancelled":
                raise asyncio.CancelledError

    async def _finish(
        self,
        run_id: uuid.UUID,
        incident_id: uuid.UUID,
        status: str,
        error: str | None,
        result: dict[str, Any],
        iterations: int,
        usage: TokenUsage,
        tool_calls: int,
        duration: float,
        *,
        first_segment: bool = True,
    ) -> None:
        async with self._db.session() as session:
            run = await session.get(AgentRun, run_id)
            assert run is not None
            run.status, run.error = status, error
            if result:
                run.result = result
            if iterations:
                run.iterations = iterations
            run.tool_calls = tool_calls
            run.finished_at = None if status == "awaiting_approval" else utcnow()
            # Tokens accumulate over the segments of a run that paused for approval.
            run.prompt_tokens += usage.prompt_tokens
            run.completion_tokens += usage.completion_tokens
            run.tokens_estimated = run.tokens_estimated or usage.estimated
            provider, model = run.provider, run.model
            total_prompt, total_completion = run.prompt_tokens, run.completion_tokens
        if status != "awaiting_approval":
            RUNS.labels(status).inc()
        RUN_DURATION.observe(duration)
        TOKENS.labels(provider, model, "prompt").inc(usage.prompt_tokens)
        TOKENS.labels(provider, model, "completion").inc(usage.completion_tokens)
        tokens = EventTokens(prompt=total_prompt, completion=total_completion)
        if first_segment and status in ("completed", "awaiting_approval"):
            await self._bus.publish(
                AGENT_EVENTS,
                AgentAnalysisCompleted(
                    run_id=run_id,
                    incident_id=incident_id,
                    analysis=result.get("analysis") or {},
                    remediation=result.get("remediation"),
                ),
                key=str(incident_id),
            )
        await self._bus.publish(
            AGENT_EVENTS,
            AgentRunFinished(run_id=run_id, incident_id=incident_id, status=status, error=error, tokens=tokens),  # type: ignore[arg-type]
            key=str(incident_id),
        )
        logger.info(
            "agent_run_segment_finished",
            run_id=str(run_id),
            status=status,
            tokens=usage.total_tokens,
            duration_s=round(duration, 2),
        )

    async def wait(self, run_id: uuid.UUID, timeout: float = 30.0) -> None:
        task = self._tasks.get(run_id)
        if task is not None:
            await asyncio.wait_for(asyncio.shield(task), timeout)

    async def mark_interrupted(self) -> int:
        """Runs cut off by a restart fail; paused runs survive only with a persistent checkpointer."""
        statuses = ["running"] if self._resumable else ["running", "awaiting_approval"]
        async with self._db.session() as session:
            rows = (await session.execute(select(AgentRun).where(AgentRun.status.in_(statuses)))).scalars().all()
            for run in rows:
                run.status, run.error, run.finished_at = (
                    "failed",
                    "Interrupted by a service restart",
                    utcnow(),
                )
            return len(rows)

    async def shutdown(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    async def list_runs(
        self, *, incident_id: uuid.UUID | None, status: str | None, limit: int, offset: int
    ) -> tuple[list[AgentRun], int]:
        conditions = []
        if incident_id:
            conditions.append(AgentRun.incident_id == incident_id)
        if status:
            conditions.append(AgentRun.status == status)
        async with self._db.session() as session:
            total = int(await session.scalar(select(func.count()).select_from(AgentRun).where(*conditions)) or 0)
            rows = await session.execute(
                select(AgentRun).where(*conditions).order_by(AgentRun.started_at.desc()).limit(limit).offset(offset)
            )
            return list(rows.scalars()), total

    async def get(self, run_id: uuid.UUID) -> tuple[AgentRun, list[AgentStep]]:
        async with self._db.session() as session:
            run = await session.get(AgentRun, run_id)
            if run is None:
                raise NotFoundError("Run not found")
            steps = await session.execute(select(AgentStep).where(AgentStep.run_id == run_id).order_by(AgentStep.seq))
            return run, list(steps.scalars())

    async def usage(self, days: int) -> dict[str, Any]:
        since = utcnow() - timedelta(days=days)
        async with self._db.session() as session:
            runs = list((await session.execute(select(AgentRun).where(AgentRun.started_at >= since))).scalars())
        per_day: dict[str, dict[str, int]] = defaultdict(
            lambda: {"runs": 0, "prompt_tokens": 0, "completion_tokens": 0}
        )
        per_model: dict[str, dict[str, int]] = defaultdict(lambda: {"runs": 0, "total_tokens": 0})
        by_status: dict[str, int] = defaultdict(int)
        durations = []
        for run in runs:
            day = run.started_at.date().isoformat()
            per_day[day]["runs"] += 1
            per_day[day]["prompt_tokens"] += run.prompt_tokens
            per_day[day]["completion_tokens"] += run.completion_tokens
            key = f"{run.provider}/{run.model}"
            per_model[key]["runs"] += 1
            per_model[key]["total_tokens"] += run.prompt_tokens + run.completion_tokens
            by_status[run.status] += 1
            if run.finished_at:
                durations.append((run.finished_at - run.started_at).total_seconds())
        return {
            "days": days,
            "runs": len(runs),
            "total_tokens": sum(r.prompt_tokens + r.completion_tokens for r in runs),
            "estimated": any(r.tokens_estimated for r in runs),
            "avg_duration_seconds": round(sum(durations) / len(durations), 2) if durations else None,
            "by_status": dict(by_status),
            "per_day": [{"date": d, **v} for d, v in sorted(per_day.items())],
            "per_model": [{"model": m, **v} for m, v in sorted(per_model.items())],
        }

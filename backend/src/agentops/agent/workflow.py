"""LangGraph investigation and remediation workflow.

    intake -> identify_services -> collect_evidence -> search_history -> retrieve_docs
           -> hypothesize (read-only tool loop + structured RCA) -> evaluate --retry--> hypothesize
                                                                         --accept--> recommend
    recommend --no actions / approvals disabled--> finalize
              --actions--> request_approval -> await_decision (interrupt; loops while approvals are pending)
                 --all rejected/expired--> handle_rejection
                 --approved--> execute_actions (MCP write tools with the approval id) -> verify -> conclude

Loop controls: max iterations (evaluate), max tool calls per iteration, per-tool timeouts, LLM retries with
exponential backoff, context budget for evidence and messages, token accounting, and a LangGraph recursion limit
as a hard stop. The model only ever receives read-only tools; approved actions are executed by code, with the
approval the MCP server checks again (single use, exact parameters).
"""

from __future__ import annotations

import asyncio
import functools
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, TypedDict, TypeVar

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Checkpointer, interrupt
from pydantic import BaseModel

from agentops.agent.collect import evidence_from_tool
from agentops.agent.config import AgentSettings
from agentops.agent.evidence import EvidenceRegistry, unknown_references, validate_plan
from agentops.agent.localize import (
    LocalizedText,
    analysis_translation,
    approval_reasoning,
    approval_translation,
    localize_prompt,
    plan_translation,
    problems,
    source_text,
)
from agentops.agent.prompts import (
    ROOT_CAUSE_INSTRUCTION,
    SYSTEM_PROMPT,
    investigation_prompt,
    remediation_prompt,
)
from agentops.agent.schemas import RemediationPlan, RootCauseAnalysis
from agentops.common.backoff import retry_async
from agentops.common.errors import AppError
from agentops.common.logging import get_logger
from agentops.contracts.events import EventPayload, RemediationExecuted, RemediationVerified
from agentops.llm.base import (
    ChatMessage,
    LLMOutputError,
    LLMProvider,
    LLMTransientError,
    ReasoningContext,
    TokenUsage,
    estimate_tokens,
)
from agentops.tools.registry import ToolAccess, ToolExecutionError, ToolProvider

logger = get_logger(__name__)
T = TypeVar("T", bound=BaseModel)


def _actions(n: int) -> str:
    return "1 remediation action" if n == 1 else f"{n} remediation actions"


class InvestigationState(TypedDict, total=False):
    run_id: str
    incident_id: str
    incident: dict[str, Any]
    services: list[str]
    evidence: list[dict[str, Any]]
    iteration: int
    feedback: list[str]
    analysis: dict[str, Any] | None
    analysis_valid: bool
    decision: str
    remediation: dict[str, Any] | None
    rejected_actions: list[dict[str, Any]]
    rejected_tool_calls: list[dict[str, Any]]
    tool_calls: int
    approvals: list[dict[str, Any]]
    executions: list[dict[str, Any]]
    verification: dict[str, Any] | None
    outcome: str


class StepRecorder(Protocol):
    """Persists the execution timeline (implemented by the run service)."""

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
    ) -> None: ...


class IncidentGateway(Protocol):
    async def get(self, reference: str) -> dict[str, Any]: ...

    async def set_status(self, reference: str, status: str, comment: str) -> dict[str, Any]: ...

    async def attach_analysis(
        self, reference: str, analysis: dict[str, Any], remediation: dict[str, Any] | None, summary: str
    ) -> dict[str, Any]: ...

    async def resolve(self, reference: str, summary: str) -> dict[str, Any]: ...

    async def request_approval(self, request: dict[str, Any]) -> dict[str, Any]: ...

    async def get_approval(self, approval_id: str) -> dict[str, Any]: ...


@dataclass
class RunContext:
    """Per-run collaborators passed through LangGraph's runtime context (never checkpointed)."""

    recorder: StepRecorder
    usage: TokenUsage = field(default_factory=TokenUsage)
    #: Publishes ``remediation.*`` events (set by the run service).
    publish: Callable[[EventPayload], Awaitable[None]] | None = None


ACTIVE_STATUSES_FOR_INVESTIGATION = {"OPEN", "FAILED"}
#: Actions that change running workloads and are therefore verified afterwards.
RUNTIME_ACTIONS = frozenset({"restart_demo_service", "scale_deployment"})


class InvestigationWorkflow:
    def __init__(
        self, *, settings: AgentSettings, llm: LLMProvider, tools: ToolProvider, incidents: IncidentGateway
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.tools = tools
        self.incidents = incidents

    def compile(self, checkpointer: Checkpointer = None) -> CompiledStateGraph[Any, Any, Any, Any]:
        graph = StateGraph(InvestigationState, context_schema=RunContext)
        for name in (
            "intake",
            "identify_services",
            "collect_evidence",
            "search_history",
            "retrieve_docs",
            "hypothesize",
            "evaluate",
            "recommend",
            "finalize",
            "request_approval",
            "await_decision",
            "handle_rejection",
            "execute_actions",
            "verify",
            "conclude",
        ):
            graph.add_node(name, getattr(self, name))
        graph.add_edge(START, "intake")
        graph.add_edge("intake", "identify_services")
        graph.add_edge("identify_services", "collect_evidence")
        graph.add_edge("collect_evidence", "search_history")
        graph.add_edge("search_history", "retrieve_docs")
        graph.add_edge("retrieve_docs", "hypothesize")
        graph.add_edge("hypothesize", "evaluate")
        graph.add_conditional_edges(
            "evaluate", self.route_after_evaluate, {"retry": "hypothesize", "accept": "recommend"}
        )
        graph.add_conditional_edges(
            "recommend", self.route_after_recommend, {"approve": "request_approval", "finalize": "finalize"}
        )
        graph.add_edge("finalize", END)
        graph.add_edge("request_approval", "await_decision")
        graph.add_conditional_edges(
            "await_decision",
            self.route_after_decision,
            {"wait": "await_decision", "execute": "execute_actions", "rejected": "handle_rejection"},
        )
        graph.add_edge("handle_rejection", END)
        graph.add_conditional_edges(
            "execute_actions", self.route_after_execute, {"verify": "verify", "conclude": "conclude"}
        )
        graph.add_edge("verify", "conclude")
        graph.add_edge("conclude", END)
        return graph.compile(checkpointer=checkpointer)

    @property
    def recursion_limit(self) -> int:
        # Investigation nodes + hypothesize/evaluate cycles + one await_decision step per approval (max 3).
        return 24 + 2 * self.settings.max_iterations

    # -- helpers -----------------------------------------------------------------------------------
    async def _tool(
        self, ctx: RunContext, node: str, registry: EvidenceRegistry, name: str, arguments: dict[str, Any]
    ) -> list[str]:
        """Call a read-only tool, record it, add resulting evidence. Returns the new evidence IDs."""
        started = time.perf_counter()
        try:
            result = await self.tools.call(name, arguments, allowed=ToolAccess.READ)
        except ToolExecutionError as exc:
            await ctx.recorder.step(
                node,
                "tool_call",
                name,
                status="failed",
                started=started,
                input=arguments,
                output={},
                error=str(exc),
            )
            return []
        added = [e.id for e in evidence_from_tool(name, arguments, result) if registry.add(e)]
        await ctx.recorder.step(
            node,
            "tool_call",
            name,
            status="completed",
            started=started,
            input=arguments,
            output={"new_evidence": added[:20], "result_keys": sorted(result)[:10]},
        )
        return added

    async def _llm(
        self,
        ctx: RunContext,
        node: str,
        name: str,
        call: Callable[[], Awaitable[Any]],
        summary: Callable[[Any], dict[str, Any]],
    ) -> Any:
        started = time.perf_counter()
        try:
            result = await retry_async(
                call,
                attempts=self.settings.llm_max_retries + 1,
                base=1.0,
                maximum=20.0,
                retry_on=(LLMTransientError,),
            )
        except Exception as exc:
            await ctx.recorder.step(
                node,
                "llm_call",
                name,
                status="failed",
                started=started,
                input={"provider": self.llm.name, "model": self.llm.model},
                output={},
                error=f"{type(exc).__name__}: {exc}"[:1000],
            )
            raise
        ctx.usage = ctx.usage.add(result.usage)
        await ctx.recorder.step(
            node,
            "llm_call",
            name,
            status="completed",
            started=started,
            input={"provider": self.llm.name, "model": self.llm.model},
            output=summary(result),
            usage=result.usage,
        )
        return result

    async def _structured(
        self,
        ctx: RunContext,
        node: str,
        messages: list[ChatMessage],
        schema: type[T],
        context: ReasoningContext,
    ) -> T:
        """Structured output with one corrective retry when the model's output does not validate."""
        try:
            result = await self._llm(
                ctx,
                node,
                schema.__name__,
                lambda: self.llm.structured(messages, schema, context=context),
                lambda r: {"output": json.loads(r.value.model_dump_json())},
            )
        except LLMOutputError as exc:
            retry_messages = [
                *messages,
                ChatMessage("user", f"Your previous answer was invalid: {exc}. Return a valid {schema.__name__}."),
            ]
            result = await self._llm(
                ctx,
                node,
                f"{schema.__name__} (retry)",
                lambda: self.llm.structured(retry_messages, schema, context=context),
                lambda r: {"output": json.loads(r.value.model_dump_json())},
            )
        value: T = result.value
        return value

    def _trim(self, messages: list[ChatMessage]) -> list[ChatMessage]:
        """Keep the system prompt and the brief; drop the oldest tool exchanges beyond the token budget."""
        budget = self.settings.max_context_tokens
        head, tail = messages[:2], messages[2:]
        while tail and estimate_tokens(*(m.content for m in head + tail)) > budget:
            tail = tail[1:]
            while tail and tail[0].role == "tool":  # never start with an orphaned tool result
                tail = tail[1:]
        return head + tail

    # -- nodes -------------------------------------------------------------------------------------
    async def intake(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        incident = await self.incidents.get(state["incident_id"])
        if incident["status"] in ACTIVE_STATUSES_FOR_INVESTIGATION:
            incident = await self.incidents.set_status(
                incident["id"], "INVESTIGATING", f"AI investigation started (run {state['run_id']})"
            )
        registry = EvidenceRegistry()
        await self._tool(ctx, "intake", registry, "get_incident", {"incident": incident["id"]})
        await ctx.recorder.step(
            "intake",
            "node",
            "intake",
            status="completed",
            started=started,
            input={"incident_id": state["incident_id"]},
            output={"incident": incident.get("key"), "evidence": len(registry)},
        )
        return {
            "incident": incident,
            "evidence": registry.to_state(),
            "iteration": 0,
            "feedback": [],
            "tool_calls": 0,
            "rejected_actions": [],
            "rejected_tool_calls": [],
        }

    async def identify_services(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        registry = EvidenceRegistry(state["evidence"])
        affected = list(state["incident"].get("affected_services") or [])
        services = list(affected)
        for service in affected:
            await self._tool(ctx, "identify_services", registry, "get_service_status", {"service": service})
            status = registry.get(f"status:{service}")
            for dependency in (status.data.get("dependencies") if status else []) or []:
                if dependency not in services and dependency.endswith("-service"):
                    services.append(dependency)
        services = services[:6]
        await ctx.recorder.step(
            "identify_services",
            "node",
            "identify_services",
            status="completed",
            started=started,
            input={"affected": affected},
            output={"services": services},
        )
        return {"services": services, "evidence": registry.to_state()}

    async def collect_evidence(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        registry = EvidenceRegistry(state["evidence"])
        window = self.settings.evidence_window_minutes
        affected = set(state["incident"].get("affected_services") or [])
        for service in state["services"]:
            if f"status:{service}" not in registry:
                await self._tool(ctx, "collect_evidence", registry, "get_service_status", {"service": service})
            await self._tool(
                ctx,
                "collect_evidence",
                registry,
                "search_application_logs",
                {
                    "service": service,
                    "levels": ["WARNING", "ERROR", "CRITICAL"],
                    "minutes": window,
                    "limit": 25,
                },
            )
            if service in affected:
                for metric in ("error_rate", "latency_p95_ms"):
                    await self._tool(
                        ctx,
                        "collect_evidence",
                        registry,
                        "get_service_metrics",
                        {"service": service, "metric": metric, "minutes": window},
                    )
        await ctx.recorder.step(
            "collect_evidence",
            "node",
            "collect_evidence",
            status="completed",
            started=started,
            input={"services": state["services"]},
            output={"evidence": len(registry)},
        )
        return {"evidence": registry.to_state()}

    async def search_history(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        registry = EvidenceRegistry(state["evidence"])
        before = len(registry)
        primary = (state["incident"].get("affected_services") or [None])[0]
        await self._tool(
            ctx, "search_history", registry, "search_historical_incidents", {"service": primary, "limit": 5}
        )
        await self._tool(
            ctx,
            "search_history",
            registry,
            "search_knowledge_base",
            {"query": state["incident"]["title"], "source_types": ["incident"], "top_k": 3},
        )
        await ctx.recorder.step(
            "search_history",
            "node",
            "search_history",
            status="completed",
            started=started,
            input={"service": primary},
            output={"new_evidence": len(registry) - before},
        )
        return {"evidence": registry.to_state()}

    async def retrieve_docs(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        registry = EvidenceRegistry(state["evidence"])
        errors = [e.content for e in registry.items() if e.kind == "log"][:3]
        query = " ".join([state["incident"]["title"], *errors])[:450]
        added = await self._tool(
            ctx,
            "retrieve_docs",
            registry,
            "search_knowledge_base",
            {"query": query, "source_types": ["runbook", "architecture"], "top_k": 4},
        )
        await ctx.recorder.step(
            "retrieve_docs",
            "node",
            "retrieve_docs",
            status="completed",
            started=started,
            input={"query": query[:200]},
            output={"documents": added},
        )
        return {"evidence": registry.to_state()}

    async def hypothesize(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        registry = EvidenceRegistry(state["evidence"])
        focus = state["services"]
        budget_chars = self.settings.max_context_tokens * 3
        block, _ = registry.render(max_chars=budget_chars)
        messages = [
            ChatMessage("system", SYSTEM_PROMPT),
            ChatMessage("user", investigation_prompt(state["incident"], block, focus, state["feedback"])),
        ]
        read_tools = self.tools.specs(ToolAccess.READ)
        read_names = {t.name for t in read_tools}
        tool_calls = state.get("tool_calls", 0)
        rejected = list(state.get("rejected_tool_calls", []))
        budget = self.settings.max_tool_calls_per_iteration
        while budget > 0:
            context = ReasoningContext(
                "investigation_step",
                {
                    "focus_services": focus,
                    "iteration": state["iteration"],
                    "services_with_logs": sorted(registry.services_with("log")),
                    "services_with_status": sorted(registry.services_with("status")),
                },
            )
            reply = await self._llm(
                ctx,
                "hypothesize",
                "investigation_step",
                functools.partial(self.llm.chat, list(messages), tools=read_tools, context=context),
                lambda r: {"content": r.content[:300], "tool_calls": [c.name for c in r.tool_calls]},
            )
            if not reply.tool_calls:
                break
            messages.append(ChatMessage("assistant", reply.content, tool_calls=reply.tool_calls))
            for call in reply.tool_calls:
                if budget <= 0:
                    output = "Tool budget for this iteration is exhausted."
                elif call.name not in read_names:
                    rejected.append(
                        {
                            "tool": call.name,
                            "arguments": call.arguments,
                            "reason": "not an available read-only tool",
                        }
                    )
                    output = f"Tool {call.name} is not available. You can only read information."
                else:
                    budget -= 1
                    tool_calls += 1
                    added = await self._tool(ctx, "hypothesize", registry, call.name, call.arguments)
                    output = f"Added evidence: {', '.join(added) or 'none'}"
                messages.append(ChatMessage("tool", output, tool_call_id=call.id, name=call.name))
            block, _ = registry.render(max_chars=budget_chars)
            messages[1] = ChatMessage("user", investigation_prompt(state["incident"], block, focus, state["feedback"]))
            messages = self._trim(messages)

        messages.append(ChatMessage("user", ROOT_CAUSE_INSTRUCTION))
        analysis = await self._structured(
            ctx,
            "hypothesize",
            self._trim(messages),
            RootCauseAnalysis,
            ReasoningContext(
                "root_cause",
                {
                    "incident": state["incident"],
                    "evidence": registry.to_state(),
                    "feedback": state["feedback"],
                },
            ),
        )
        if registry.flagged():
            analysis = analysis.model_copy(update={"prompt_injection_detected": True})
        unknown = unknown_references(analysis, registry)
        feedback = list(state["feedback"])
        if unknown:
            feedback.append(f"These evidence IDs do not exist and must not be cited: {', '.join(unknown[:10])}")
        await ctx.recorder.step(
            "hypothesize",
            "node",
            "hypothesize",
            status="completed",
            started=started,
            input={"iteration": state["iteration"] + 1},
            output={
                "primary": analysis.primary_hypothesis.title,
                "confidence": analysis.confidence,
                "unknown_evidence_ids": unknown,
                "prompt_injection_detected": analysis.prompt_injection_detected,
            },
        )
        return {
            "analysis": json.loads(analysis.model_dump_json()),
            "analysis_valid": not unknown,
            "iteration": state["iteration"] + 1,
            "feedback": feedback,
            "evidence": registry.to_state(),
            "tool_calls": tool_calls,
            "rejected_tool_calls": rejected,
        }

    async def evaluate(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        analysis = state.get("analysis") or {}
        confidence = float(analysis.get("confidence", 0.0))
        iterations_left = state["iteration"] < self.settings.max_iterations
        feedback = list(state["feedback"])
        services = list(state["services"])
        decision = "accept"
        if not state.get("analysis_valid", False):
            if not iterations_left:
                raise LLMOutputError("The model kept citing evidence that was never collected")
            decision = "retry"
        elif confidence < self.settings.confidence_threshold and iterations_left:
            decision = "retry"
            feedback.append(
                f"Confidence {confidence:.2f} is below {self.settings.confidence_threshold:.2f}; "
                "look for corroborating evidence in dependencies and recent logs."
            )
            registry = EvidenceRegistry(state["evidence"])
            for evidence in registry.items():
                for dependency in evidence.data.get("dependencies", []) if evidence.kind == "status" else []:
                    if dependency.endswith("-service") and dependency not in services and len(services) < 8:
                        services.append(dependency)
        await ctx.recorder.step(
            "evaluate",
            "node",
            "evaluate",
            status="completed",
            started=started,
            input={"confidence": confidence, "iteration": state["iteration"]},
            output={"decision": decision},
        )
        return {"feedback": feedback, "services": services, "decision": decision}

    def route_after_evaluate(self, state: InvestigationState) -> Literal["retry", "accept"]:
        return "retry" if state.get("decision") == "retry" else "accept"

    async def recommend(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        registry = EvidenceRegistry(state["evidence"])
        documents = "\n\n".join(
            f"[{e.id}] {e.summary}\n{e.content[:800]}" for e in registry.items() if e.kind == "document"
        )[:4000]
        analysis_json = json.dumps(state["analysis"], indent=1)[:6000]
        messages = [
            ChatMessage("system", SYSTEM_PROMPT),
            ChatMessage("user", remediation_prompt(analysis_json, sorted(self.settings.allowlist), documents)),
        ]
        plan = await self._structured(
            ctx,
            "recommend",
            messages,
            RemediationPlan,
            ReasoningContext("remediation", {"analysis": state["analysis"], "evidence": registry.to_state()}),
        )
        affected = set(state["incident"].get("affected_services") or []) | set(state["services"])
        plan, rejected = validate_plan(plan, allowlist=self.settings.allowlist, affected=affected)
        await ctx.recorder.step(
            "recommend",
            "node",
            "recommend",
            status="completed",
            started=started,
            input={"allowlist": sorted(self.settings.allowlist)},
            output={
                "actions": [a.action.value for a in plan.actions],
                "rejected": [r.reason for r in rejected],
            },
        )
        return {
            "remediation": json.loads(plan.model_dump_json()),
            "rejected_actions": [{"action": r.action, "reason": r.reason} for r in rejected],
        }

    # -- outcome without approvals ----------------------------------------------------------------
    def _final_analysis(self, state: InvestigationState) -> tuple[dict[str, Any], str]:
        analysis = dict(state["analysis"] or {})
        analysis["run_id"] = state["run_id"]
        analysis["iterations"] = state["iteration"]
        analysis["model"] = {"provider": self.llm.name, "name": self.llm.model}
        analysis["rejected_actions"] = state.get("rejected_actions", [])
        analysis["rejected_tool_calls"] = state.get("rejected_tool_calls", [])
        summary = (
            f"AI analysis ({analysis.get('confidence_level')} confidence): "
            f"{analysis.get('primary_hypothesis', {}).get('title')}"
        )
        return analysis, summary

    async def _localize(
        self, ctx: RunContext, node: str, analysis: dict[str, Any], remediation: dict[str, Any] | None
    ) -> list[dict[str, dict[str, str]]]:
        """Add ``translations`` to the analysis and the plan (in place) for every configured language, and return
        the translated reasoning / impact of each proposed action. A failed or unfaithful translation is recorded
        and skipped: the dashboard then shows the English original."""
        per_action: list[dict[str, dict[str, str]]] = [{} for _ in (remediation or {}).get("actions", [])]
        languages = self.settings.output_language_list
        if not languages:
            return per_action
        started = time.perf_counter()
        source = source_text(analysis, remediation)
        translated: list[str] = []
        skipped: dict[str, str] = {}
        for language in languages:
            system, user = localize_prompt(source, language)
            try:
                text = await self._structured(
                    ctx,
                    node,
                    [ChatMessage("system", system), ChatMessage("user", user)],
                    LocalizedText,
                    ReasoningContext("localize", {"text": source.model_dump(), "language": language}),
                )
            except Exception as exc:  # optional step: any provider failure leaves the English original
                skipped[language] = f"{type(exc).__name__}: {exc}"[:300]
                continue
            issues = problems(source, text)
            if issues:
                skipped[language] = "; ".join(issues)[:300]
                continue
            analysis.setdefault("translations", {})[language] = analysis_translation(text)
            if remediation is not None:
                remediation.setdefault("translations", {})[language] = plan_translation(text)
            for index, texts in enumerate(per_action):
                texts[language] = approval_translation(text, index, language)
            translated.append(language)
        await ctx.recorder.step(
            node,
            "node",
            "localize",
            status="completed" if translated or not skipped else "failed",
            started=started,
            input={"languages": languages},
            output={"translated": translated, "skipped": skipped},
            error="; ".join(f"{k}: {v}" for k, v in skipped.items())[:1000] or None,
        )
        return per_action

    async def _transition(
        self, ctx: RunContext, node: str, incident_id: str, target: str, comment: str
    ) -> dict[str, Any] | None:
        """Move the incident to ``target`` unless it already is there; a refused transition is recorded, not fatal
        (a human may have changed the incident while the run was waiting)."""
        try:
            incident = await self.incidents.get(incident_id)
            if incident["status"] == target:
                return incident
            return await self.incidents.set_status(incident_id, target, comment)
        except AppError as exc:
            await ctx.recorder.step(
                node,
                "node",
                f"status_{target.lower()}",
                status="failed",
                started=time.perf_counter(),
                input={"incident": incident_id, "target": target},
                output={},
                error=str(exc)[:500],
            )
            logger.warning("incident_transition_refused", target=target, error=str(exc))
            return None

    def route_after_recommend(self, state: InvestigationState) -> Literal["approve", "finalize"]:
        actions = (state.get("remediation") or {}).get("actions") or []
        return "approve" if actions and self.settings.request_approvals else "finalize"

    async def finalize(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        analysis, summary = self._final_analysis(state)
        raw_plan = state.get("remediation")
        remediation = dict(raw_plan) if raw_plan else None
        await self._localize(ctx, "finalize", analysis, remediation)
        await self.incidents.attach_analysis(state["incident"]["id"], analysis, remediation, summary)
        actions = (remediation or {}).get("actions", [])
        await self.incidents.set_status(
            state["incident"]["id"],
            "OPEN",
            f"Investigation complete; {_actions(len(actions))} proposed for human review.",
        )
        await ctx.recorder.step(
            "finalize",
            "node",
            "finalize",
            status="completed",
            started=started,
            input={},
            output={"summary": summary, "actions": len(actions)},
        )
        return {"outcome": "analysis_only"}

    # -- human in the loop ---------------------------------------------------------------------------
    async def request_approval(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        incident_id = state["incident"]["id"]
        analysis, summary = self._final_analysis(state)
        remediation = dict(state["remediation"] or {})
        translations = await self._localize(ctx, "request_approval", analysis, remediation)
        await self.incidents.attach_analysis(incident_id, analysis, remediation, summary)
        actions = remediation.get("actions", [])
        await self.incidents.set_status(
            incident_id, "AWAITING_APPROVAL", f"{_actions(len(actions))} awaiting human approval."
        )
        evidence = [
            {"evidence_id": e.get("evidence_id"), "relevance": e.get("relevance")} for e in analysis.get("evidence", [])
        ][:10]
        approvals: list[dict[str, Any]] = []
        failures: list[str] = []
        for index, action in enumerate(actions):
            request = {
                "incident": incident_id,
                "action": action["action"],
                "parameters": action["parameters"],
                "reasoning": approval_reasoning(action["rationale"], str(analysis.get("summary", ""))),
                "expected_impact": action["expected_impact"],
                "risk_level": action.get("risk_level", "medium"),
                "evidence": evidence,
                "agent_run_id": state["run_id"],
            }
            if translations[index]:
                request["translations"] = translations[index]
            if self.settings.approval_ttl_seconds:
                request["ttl_seconds"] = self.settings.approval_ttl_seconds
            try:
                created = await self.incidents.request_approval(request)
            except AppError as exc:
                failures.append(f"{action['action']}: {exc}")
                continue
            approvals.append(
                {
                    "id": created["id"],
                    "action": created["action"],
                    "parameters": created["parameters"],
                    "status": created["status"],
                    "decided_by": None,
                    "comment": None,
                }
            )
        await ctx.recorder.step(
            "request_approval",
            "node",
            "request_approval",
            status="completed" if approvals else "failed",
            started=started,
            input={"actions": [a["action"] for a in actions]},
            output={"approvals": [a["id"] for a in approvals], "failures": failures},
            error="; ".join(failures)[:1000] or None,
        )
        return {"approvals": approvals}

    async def await_decision(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        """Pause until a pending approval is decided. Nothing before ``interrupt`` has side effects, because the
        node runs again from the start when the run is resumed."""
        pending = [a["id"] for a in state.get("approvals", []) if a["status"] == "pending"]
        if not pending:
            return {}
        decision = await self._already_decided(pending)
        if decision is None:
            decision = interrupt({"type": "approval", "pending": pending})
        started = time.perf_counter()
        approvals = [
            {
                **a,
                "status": decision["status"],
                "decided_by": decision.get("decided_by"),
                "comment": decision.get("comment"),
            }
            if a["id"] == decision.get("approval_id") and a["status"] == "pending"
            else a
            for a in state["approvals"]
        ]
        await runtime.context.recorder.step(
            "await_decision",
            "node",
            "approval_decision",
            status="completed",
            started=started,
            input={"approval_id": decision.get("approval_id")},
            output={"status": decision.get("status"), "decided_by": decision.get("decided_by")},
        )
        return {"approvals": approvals}

    async def _already_decided(self, pending: list[str]) -> dict[str, Any] | None:
        """A decision may arrive before the run reaches the interrupt; reading it is free of side effects."""
        for approval_id in pending:
            try:
                current = await self.incidents.get_approval(approval_id)
            except AppError:
                continue
            if current["status"] != "pending":
                return {
                    "approval_id": approval_id,
                    "status": current["status"],
                    "decided_by": current.get("decided_by"),
                    "comment": current.get("decision_comment"),
                }
        return None

    def route_after_decision(self, state: InvestigationState) -> Literal["wait", "execute", "rejected"]:
        statuses = [a["status"] for a in state.get("approvals", [])]
        if "pending" in statuses:
            return "wait"
        return "execute" if "approved" in statuses else "rejected"

    async def handle_rejection(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        started = time.perf_counter()
        approvals = state.get("approvals", [])
        reason = "No approval could be requested" if not approvals else "All proposed actions were rejected or expired"
        await self._transition(
            runtime.context,
            "handle_rejection",
            state["incident"]["id"],
            "OPEN",
            f"{reason}; handed back to the on-call engineers.",
        )
        await runtime.context.recorder.step(
            "handle_rejection",
            "node",
            "handle_rejection",
            status="completed",
            started=started,
            input={},
            output={"approvals": {a["id"]: a["status"] for a in approvals}},
        )
        return {"outcome": "rejected"}

    # -- remediation ---------------------------------------------------------------------------------
    async def execute_actions(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        incident = await self.incidents.get(state["incident"]["id"])
        if incident["status"] == "RESOLVED":
            await ctx.recorder.step(
                "execute_actions",
                "node",
                "execute_actions",
                status="completed",
                started=started,
                input={},
                output={"skipped": "incident already resolved"},
            )
            return {"executions": [], "outcome": "resolved_manually"}
        approved = [a for a in state["approvals"] if a["status"] == "approved"]
        if any(a["action"] in RUNTIME_ACTIONS for a in approved):
            await self._transition(
                ctx,
                "execute_actions",
                incident["id"],
                "RESOLVING",
                "Executing approved remediation: " + ", ".join(a["action"] for a in approved),
            )
        executions = []
        for approval in approved:
            began = time.perf_counter()
            executed_at = datetime.now(UTC)
            arguments = {**approval["parameters"], "approval_id": approval["id"]}
            try:
                # Executed by code, never by the model: write access + the approval the MCP server re-validates.
                result = await self.tools.call(approval["action"], arguments, allowed=ToolAccess.WRITE)
                success, error = True, None
            except ToolExecutionError as exc:
                result, success, error = {}, False, str(exc)
            await ctx.recorder.step(
                "execute_actions",
                "tool_call",
                approval["action"],
                status="completed" if success else "failed",
                started=began,
                input=arguments,
                output={k: result[k] for k in sorted(result)[:10]},
                error=error,
            )
            if ctx.publish:
                await ctx.publish(
                    RemediationExecuted(
                        incident_id=incident["id"],
                        approval_id=approval["id"],
                        action=approval["action"],
                        parameters=approval["parameters"],
                        success=success,
                        details=result if success else {"error": error},
                    )
                )
            executions.append(
                {
                    "approval_id": approval["id"],
                    "action": approval["action"],
                    "parameters": approval["parameters"],
                    "success": success,
                    "error": error,
                    "result": result,
                    "executed_at": executed_at.isoformat(),
                    "decided_by": approval.get("decided_by"),
                }
            )
        await ctx.recorder.step(
            "execute_actions",
            "node",
            "execute_actions",
            status="completed",
            started=started,
            input={"approved": [a["id"] for a in approved]},
            output={
                "succeeded": sum(e["success"] for e in executions),
                "failed": sum(not e["success"] for e in executions),
            },
        )
        return {"executions": executions}

    def route_after_execute(self, state: InvestigationState) -> Literal["verify", "conclude"]:
        runtime_ok = [e for e in state.get("executions", []) if e["action"] in RUNTIME_ACTIONS and e["success"]]
        return "verify" if runtime_ok else "conclude"

    async def verify(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        """Recovery check: a *healthy* status from a metrics snapshot taken *after* the action (never assumed)."""
        ctx = runtime.context
        started = time.perf_counter()
        done = [e for e in state["executions"] if e["action"] in RUNTIME_ACTIONS and e["success"]]
        services: dict[str, dict[str, Any]] = {}
        deadline = time.monotonic() + self.settings.verify_timeout_seconds
        for service in sorted({e["parameters"]["service"] for e in done}):
            since = min(datetime.fromisoformat(e["executed_at"]) for e in done if e["parameters"]["service"] == service)
            checks, verified, last = 0, False, {}
            while True:
                began = time.perf_counter()
                checks += 1
                try:
                    status = await self.tools.call("get_service_status", {"service": service}, allowed=ToolAccess.READ)
                    error = None
                except ToolExecutionError as exc:
                    status, error = {}, str(exc)
                observed = status.get("latest_metrics_at")
                fresh = bool(observed) and datetime.fromisoformat(str(observed).replace("Z", "+00:00")) > since
                verified = status.get("status") == "healthy" and fresh
                last = {"status": status.get("status"), "observed_at": observed, "fresh": fresh}
                await ctx.recorder.step(
                    "verify",
                    "tool_call",
                    "get_service_status",
                    status="failed" if error else "completed",
                    started=began,
                    input={"service": service, "check": checks},
                    output=last,
                    error=error,
                )
                if verified or time.monotonic() >= deadline:
                    break
                await asyncio.sleep(self.settings.verify_interval_seconds)
            services[service] = {"verified": verified, "checks": checks, **last}
        all_verified = bool(services) and all(v["verified"] for v in services.values())
        if ctx.publish:
            for execution in done:
                await ctx.publish(
                    RemediationVerified(
                        incident_id=state["incident"]["id"],
                        approval_id=execution["approval_id"],
                        verified=services[execution["parameters"]["service"]]["verified"],
                        details=services[execution["parameters"]["service"]],
                    )
                )
        await ctx.recorder.step(
            "verify",
            "node",
            "verify",
            status="completed",
            started=started,
            input={"services": sorted(services)},
            output={"verified": all_verified, "services": services},
        )
        return {"verification": {"verified": all_verified, "services": services}}

    async def conclude(self, state: InvestigationState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        started = time.perf_counter()
        if state.get("outcome") == "resolved_manually":
            await ctx.recorder.step(
                "conclude",
                "node",
                "conclude",
                status="completed",
                started=started,
                input={},
                output={"outcome": "resolved_manually"},
            )
            return {}
        executions = state.get("executions", [])
        runtime_runs = [e for e in executions if e["action"] in RUNTIME_ACTIONS]
        others = [e for e in executions if e["action"] not in RUNTIME_ACTIONS]
        verification = state.get("verification") or {}
        described = "; ".join(
            f"{e['action']} {json.dumps(e['parameters'], sort_keys=True)} "
            f"{'succeeded' if e['success'] else 'failed: ' + str(e['error'])} (approved by {e.get('decided_by')})"
            for e in executions
        )
        if runtime_runs and all(e["success"] for e in runtime_runs) and verification.get("verified"):
            healthy = ", ".join(sorted(verification["services"]))
            summary = (
                f"Resolved by the AI agent after human approval: {described}. Recovery verified: {healthy} healthy."
            )
            try:
                await self.incidents.resolve(state["incident"]["id"], summary)
                outcome = "resolved"
            except AppError as exc:
                logger.warning("incident_resolve_refused", error=str(exc))
                outcome = "resolve_refused"
        elif runtime_runs:
            failed = [e for e in runtime_runs if not e["success"]]
            reason = (
                f"Remediation failed: {described}"
                if failed
                else f"Recovery not verified within {self.settings.verify_timeout_seconds:.0f}s: {described}"
            )
            await self._transition(ctx, "conclude", state["incident"]["id"], "FAILED", reason[:1000])
            outcome = "failed"
        else:
            await self._transition(
                ctx,
                "conclude",
                state["incident"]["id"],
                "OPEN",
                f"Approved actions executed ({described}); handed back to the on-call engineers."[:1000],
            )
            outcome = "handed_back"
        await ctx.recorder.step(
            "conclude",
            "node",
            "conclude",
            status="completed",
            started=started,
            input={"executions": len(executions), "other_actions": len(others)},
            output={"outcome": outcome, "summary": described[:500]},
        )
        return {"outcome": outcome}

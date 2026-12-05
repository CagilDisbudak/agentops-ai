"""Evidence registry: every fact the agent may cite, with stable IDs, guarded rendering and validation."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from agentops.agent.schemas import ProposedAction, RemediationPlan, RootCauseAnalysis
from agentops.llm.guard import wrap_untrusted

#: Rendering order: what the model sees first when the context budget is tight.
KIND_PRIORITY = {"incident": 0, "status": 1, "log": 2, "metric": 3, "document": 4, "history": 5}


@dataclass
class Evidence:
    id: str
    kind: str
    summary: str
    content: str
    service: str | None = None
    observed_at: str | None = None
    source: str = ""
    flagged: bool = False
    flags: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)


_FIELD_UNSAFE = re.compile(r"[^A-Za-z0-9_.:+\-]")


def _field(value: object) -> str:
    return _FIELD_UNSAFE.sub("_", str(value))[:80] if value else "-"


class EvidenceRegistry:
    def __init__(self, items: list[dict[str, Any]] | None = None) -> None:
        self._items: dict[str, Evidence] = {}
        for item in items or []:
            evidence = Evidence(**item)
            self._items[evidence.id] = evidence

    def add(self, evidence: Evidence) -> bool:
        if evidence.id in self._items:
            return False
        _, guard = wrap_untrusted(evidence.source or evidence.kind, f"{evidence.summary}\n{evidence.content}")
        evidence.flagged = guard.flagged
        evidence.flags = list(guard.reasons)
        self._items[evidence.id] = evidence
        return True

    def __contains__(self, evidence_id: str) -> bool:
        return evidence_id in self._items

    def __len__(self) -> int:
        return len(self._items)

    def get(self, evidence_id: str) -> Evidence | None:
        return self._items.get(evidence_id)

    def items(self) -> list[Evidence]:
        return list(self._items.values())

    def ids(self) -> set[str]:
        return set(self._items)

    def flagged(self) -> list[Evidence]:
        return [e for e in self._items.values() if e.flagged]

    def services_with(self, kind: str) -> set[str]:
        return {e.service for e in self._items.values() if e.kind == kind and e.service}

    def to_state(self) -> list[dict[str, Any]]:
        return [asdict(e) for e in self._items.values()]

    def render(self, *, max_chars: int) -> tuple[str, list[str]]:
        """Delimited evidence block within a character budget; returns the text and the IDs included."""
        ordered = sorted(self._items.values(), key=lambda e: (KIND_PRIORITY.get(e.kind, 9), e.observed_at or ""))
        parts: list[str] = []
        included: list[str] = []
        used = 0
        for evidence in ordered:
            # Header fields sit outside the untrusted block: keep them to a safe character set.
            header = (
                f"[{_field(evidence.id)}] kind={_field(evidence.kind)} service={_field(evidence.service)} "
                f"at={_field(evidence.observed_at)}"
            )
            block, _ = wrap_untrusted(
                evidence.source or evidence.kind, f"{evidence.summary}\n{evidence.content}", max_chars=1500
            )
            chunk = f"{header}\n{block}"
            if used + len(chunk) > max_chars and included:
                break
            parts.append(chunk)
            included.append(evidence.id)
            used += len(chunk)
        omitted = len(self._items) - len(included)
        if omitted:
            parts.append(f"({omitted} lower-priority evidence items omitted to fit the context window)")
        return "\n\n".join(parts), included


def unknown_references(analysis: RootCauseAnalysis, registry: EvidenceRegistry) -> list[str]:
    """Evidence IDs the analysis cites that were never collected (fabrication guard)."""
    return sorted(i for i in analysis.referenced_ids() if i not in registry)


@dataclass(frozen=True)
class RejectedAction:
    action: dict[str, Any]
    reason: str


def validate_plan(
    plan: RemediationPlan, *, allowlist: frozenset[str], affected: set[str]
) -> tuple[RemediationPlan, list[RejectedAction]]:
    """Keep only allowlisted, well-formed actions that target an affected service."""
    accepted: list[ProposedAction] = []
    rejected: list[RejectedAction] = []
    for action in plan.actions:
        params = action.parameters
        service = str(params.get("service", ""))
        reason = None
        if action.action.value in ("restart_demo_service", "scale_deployment"):
            if service not in allowlist:
                reason = f"service {service!r} is not in the remediation allowlist"
            elif service not in affected:
                reason = f"service {service!r} is not affected by this incident"
            elif action.action.value == "scale_deployment":
                replicas = params.get("replicas")
                if not isinstance(replicas, int) or not 1 <= replicas <= 10:
                    reason = "replicas must be an integer between 1 and 10"
            extra = set(params) - {"service", "replicas"}
            if extra and reason is None:
                reason = f"unexpected parameters: {sorted(extra)}"
        elif action.action.value == "create_github_issue" and not str(params.get("title", "")).strip():
            reason = "an issue title is required"
        if reason:
            rejected.append(RejectedAction(json.loads(action.model_dump_json()), reason))
        else:
            accepted.append(action)
    return plan.model_copy(update={"actions": accepted}), rejected

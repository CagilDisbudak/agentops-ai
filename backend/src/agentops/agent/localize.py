"""Translations of the AI's human-readable output into the dashboard's other languages.

Investigations reason and cite in English, the language of the logs, runbooks and code they work from. Once the
analysis and the remediation plan are final, their human-readable text is translated into each configured language
and stored next to the original (``translations`` in the analysis, the plan and each approval request).

A translation can only change wording, never facts:

* only text fields are taken from it; evidence IDs, likelihoods, confidence, actions and parameters always come
  from the original;
* it must have exactly the original's shape (same number of hypotheses, evidence items, steps and actions);
* identifiers in the original (service names, incident keys, evidence IDs) must survive in the translation.

Anything else is discarded and the dashboard shows the English original.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from agentops.llm.guard import SYSTEM_GUARDRAILS, wrap_untrusted
from agentops.llm.languages import LANGUAGE_NAMES

#: How each language labels the root cause appended to an approval's reasoning.
ROOT_CAUSE_LABEL: dict[str, str] = {"en": "root cause", "tr": "kök neden"}


class TextPair(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(min_length=1, max_length=3000)


class ActionText(BaseModel):
    rationale: str = Field(min_length=1, max_length=1500)
    expected_impact: str = Field(min_length=1, max_length=1500)


class LocalizedText(BaseModel):
    """Every human-readable string of an analysis and its remediation plan, in one language."""

    summary: str = Field(min_length=1, max_length=3000)
    primary_hypothesis: TextPair
    alternative_hypotheses: list[TextPair] = Field(default_factory=list, max_length=4)
    evidence_relevance: list[str] = Field(default_factory=list, max_length=30)
    recommended_next_steps: list[str] = Field(default_factory=list, max_length=10)
    plan_summary: str | None = Field(default=None, max_length=3000)
    actions: list[ActionText] = Field(default_factory=list, max_length=3)
    rollback_plan: str = Field(default="", max_length=3000)
    verification_steps: list[str] = Field(default_factory=list, max_length=10)


def source_text(analysis: dict[str, Any], plan: dict[str, Any] | None) -> LocalizedText:
    """The English text to translate, taken from the final analysis and plan."""
    plan = plan or {}
    return LocalizedText(
        summary=analysis["summary"],
        primary_hypothesis=_pair(analysis["primary_hypothesis"]),
        alternative_hypotheses=[_pair(h) for h in analysis.get("alternative_hypotheses", [])],
        evidence_relevance=[str(e.get("relevance", "")) for e in analysis.get("evidence", [])],
        recommended_next_steps=list(analysis.get("recommended_next_steps", [])),
        plan_summary=plan.get("summary") if plan else None,
        actions=[
            ActionText(rationale=a["rationale"], expected_impact=a["expected_impact"]) for a in plan.get("actions", [])
        ],
        rollback_plan=plan.get("rollback_plan", "") if plan else "",
        verification_steps=list(plan.get("verification_steps", [])) if plan else [],
    )


def _pair(hypothesis: dict[str, Any]) -> TextPair:
    return TextPair(title=hypothesis["title"], description=hypothesis["description"])


def _strings(text: LocalizedText) -> list[str]:
    """All strings in a fixed order, so the original and a translation can be compared position by position."""
    out = [text.summary, text.primary_hypothesis.title, text.primary_hypothesis.description]
    for pair in text.alternative_hypotheses:
        out += [pair.title, pair.description]
    out += text.evidence_relevance + text.recommended_next_steps
    out += [text.plan_summary or ""]
    for action in text.actions:
        out += [action.rationale, action.expected_impact]
    out += [text.rollback_plan, *text.verification_steps]
    return out


#: Tokens a faithful translation keeps verbatim: service names (payment-service, mcp-server, api-gateway),
#: incident keys and evidence IDs. Ordinary hyphenated words ("in-flight") are free to be translated.
_IDENTIFIER = re.compile(
    r"\bINC-\d+\b"
    r"|\b[a-z0-9]+(?:-[a-z0-9]+)*-(?:service|server|gateway)\b"
    r"|\b(?:log|status|metric|history|doc|incident):[A-Za-z0-9_.:-]+[A-Za-z0-9]"
)


def _shape(text: LocalizedText) -> tuple[int | bool, ...]:
    return (
        len(text.alternative_hypotheses),
        len(text.evidence_relevance),
        len(text.recommended_next_steps),
        text.plan_summary is None,
        len(text.actions),
        bool(text.rollback_plan),
        len(text.verification_steps),
    )


def problems(source: LocalizedText, translated: LocalizedText) -> list[str]:
    """Why a translation cannot be used (empty when it can)."""
    issues: list[str] = []
    if _shape(source) != _shape(translated):
        return ["the translation does not have the same structure as the original"]
    for original, text in zip(_strings(source), _strings(translated), strict=True):
        missing = sorted(set(_IDENTIFIER.findall(original)) - set(_IDENTIFIER.findall(text)))
        if missing:
            issues.append(f"identifiers missing from the translation: {', '.join(missing[:5])}")
    return issues


def analysis_translation(text: LocalizedText) -> dict[str, Any]:
    """The translated text in the shape the dashboard overlays on the analysis."""
    return {
        "summary": text.summary,
        "primary_hypothesis": text.primary_hypothesis.model_dump(),
        "alternative_hypotheses": [p.model_dump() for p in text.alternative_hypotheses],
        "evidence": [{"relevance": r} for r in text.evidence_relevance],
        "recommended_next_steps": text.recommended_next_steps,
    }


def plan_translation(text: LocalizedText) -> dict[str, Any]:
    """The translated text in the shape the dashboard overlays on the remediation plan."""
    return {
        "summary": text.plan_summary or "",
        "actions": [a.model_dump() for a in text.actions],
        "rollback_plan": text.rollback_plan,
        "verification_steps": text.verification_steps,
    }


def approval_reasoning(rationale: str, root_cause: str, language: str = "en") -> str:
    label = ROOT_CAUSE_LABEL.get(language, ROOT_CAUSE_LABEL["en"])
    return f"{rationale} ({label}: {root_cause})"[:4000]


def approval_translation(text: LocalizedText, index: int, language: str) -> dict[str, str]:
    action = text.actions[index]
    return {
        "reasoning": approval_reasoning(action.rationale, text.summary, language),
        "expected_impact": action.expected_impact[:2000],
    }


def localize_prompt(source: LocalizedText, language: str) -> tuple[str, str]:
    """System and user prompt for one translation. The text is the model's own output, but it quotes collected
    evidence, so it is passed as untrusted data."""
    name = LANGUAGE_NAMES[language]
    payload = json.dumps(source.model_dump(), ensure_ascii=False, indent=1)
    block, _ = wrap_untrusted("analysis-text", payload, max_chars=20_000)
    system = (
        f"You translate incident analyses for site reliability engineers into {name}. Translate faithfully: do not "
        "add, remove or change any fact, number or conclusion. Keep service names, incident keys (INC-0001), "
        "evidence IDs (log:1842), metric names, code identifiers, file paths and quoted log lines exactly as they "
        f"are. Return the same JSON structure with every string translated into {name}.\n\n{SYSTEM_GUARDRAILS}"
    )
    return system, f"Translate the text fields of this JSON into {name}:\n\n{block}"

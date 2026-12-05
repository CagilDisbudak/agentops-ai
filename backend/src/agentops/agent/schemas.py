"""Structured outputs the agent must produce (validated with Pydantic before use)."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, computed_field, field_validator

from agentops.contracts.events import RiskLevel


class Hypothesis(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=2000)
    likelihood: float = Field(ge=0, le=1, description="Probability this hypothesis is the root cause")
    supporting_evidence_ids: list[str] = Field(default_factory=list, description="IDs of collected evidence")
    contradicting_evidence_ids: list[str] = Field(default_factory=list)


class EvidenceRef(BaseModel):
    evidence_id: str = Field(description="ID of a collected evidence item, e.g. log:1842 or status:payment-service")
    relevance: str = Field(min_length=3, max_length=500, description="Why this evidence matters")


class RootCauseAnalysis(BaseModel):
    summary: str = Field(min_length=10, max_length=2000)
    root_cause_service: str | None = Field(default=None, description="Service where the fault originates")
    primary_hypothesis: Hypothesis
    alternative_hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=4)
    confidence: float = Field(ge=0, le=1)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=30)
    recommended_next_steps: list[str] = Field(min_length=1, max_length=10)
    prompt_injection_detected: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def confidence_level(self) -> Literal["low", "medium", "high"]:
        if self.confidence < 0.5:
            return "low"
        return "medium" if self.confidence < 0.75 else "high"

    def referenced_ids(self) -> set[str]:
        ids = {e.evidence_id for e in self.evidence}
        for hypothesis in (self.primary_hypothesis, *self.alternative_hypotheses):
            ids |= set(hypothesis.supporting_evidence_ids) | set(hypothesis.contradicting_evidence_ids)
        return ids


class ActionName(StrEnum):
    RESTART_DEMO_SERVICE = "restart_demo_service"
    SCALE_DEPLOYMENT = "scale_deployment"
    CREATE_GITHUB_ISSUE = "create_github_issue"


class ProposedAction(BaseModel):
    action: ActionName
    parameters: dict[str, str | int] = Field(default_factory=dict)
    rationale: str = Field(min_length=3, max_length=1000)
    expected_impact: str = Field(min_length=3, max_length=1000)
    risk_level: RiskLevel = RiskLevel.MEDIUM
    #: Every action changes state, so approval is mandatory; the field exists to be explicit in the UI.
    requires_approval: bool = True

    @field_validator("requires_approval")
    @classmethod
    def _always_requires_approval(cls, _: bool) -> bool:
        return True


class RemediationPlan(BaseModel):
    summary: str = Field(min_length=3, max_length=2000)
    actions: list[ProposedAction] = Field(default_factory=list, max_length=3)
    rollback_plan: str = Field(default="", max_length=2000)
    verification_steps: list[str] = Field(default_factory=list, max_length=10)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def requires_approval(self) -> bool:
        return any(a.requires_approval for a in self.actions)

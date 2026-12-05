// The AI writes in English; the agent stores translations next to the original. These helpers overlay the
// translation for the user's language when it exists and matches the original's shape, else keep the English.
// Only text is overlaid: evidence IDs, confidence, actions and parameters always come from the original.

import type { Approval, RemediationPlan, RootCauseAnalysis } from "@/api/types";

export interface Localized<T> {
  value: T;
  /** True when the text shown is a translation (the UI says so and offers the original). */
  translated: boolean;
}

export function localizeAnalysis(analysis: RootCauseAnalysis, language: string): Localized<RootCauseAnalysis> {
  const t = language === "en" ? undefined : analysis.translations?.[language];
  if (
    !t ||
    t.alternative_hypotheses.length !== analysis.alternative_hypotheses.length ||
    t.evidence.length !== analysis.evidence.length ||
    t.recommended_next_steps.length !== analysis.recommended_next_steps.length
  ) {
    return { value: analysis, translated: false };
  }
  return {
    translated: true,
    value: {
      ...analysis,
      summary: t.summary,
      primary_hypothesis: { ...analysis.primary_hypothesis, ...t.primary_hypothesis },
      alternative_hypotheses: analysis.alternative_hypotheses.map((h, i) => ({ ...h, ...t.alternative_hypotheses[i] })),
      evidence: analysis.evidence.map((e, i) => ({ ...e, relevance: t.evidence[i]?.relevance ?? e.relevance })),
      recommended_next_steps: t.recommended_next_steps,
    },
  };
}

export function localizePlan(plan: RemediationPlan, language: string): Localized<RemediationPlan> {
  const t = language === "en" ? undefined : plan.translations?.[language];
  if (!t || t.actions.length !== plan.actions.length) return { value: plan, translated: false };
  return {
    translated: true,
    value: {
      ...plan,
      summary: t.summary,
      actions: plan.actions.map((a, i) => ({ ...a, ...t.actions[i] })),
      rollback_plan: t.rollback_plan,
      verification_steps: t.verification_steps,
    },
  };
}

export function localizeApproval(approval: Approval, language: string): Localized<Approval> {
  const t = language === "en" ? undefined : approval.translations?.[language];
  if (!t) return { value: approval, translated: false };
  return { translated: true, value: { ...approval, reasoning: t.reasoning, expected_impact: t.expected_impact } };
}

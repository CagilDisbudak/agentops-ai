// The incident report in the reader's language. The stored report is the English record (also used for the
// Markdown and PDF downloads); its structured facts (severity, services, rule, times, decisions, executions) are
// enough to write the summary, the fix and the outcome in any language, and the AI's own text (root cause,
// recommendations) comes from the translation stored with the analysis.

import type { Incident, Severity } from "@/api/types";
import type { Translate } from "@/i18n";
import { formatDateTime, formatSpan } from "@/lib/format";
import { localizeAnalysis } from "@/lib/localize";
import { actionSentence, actorName, resolutionText, ruleName, SEVERITY_KEYS, STATUS_KEYS } from "@/lib/narrative";

interface ReportApproval {
  action: string;
  parameters?: Record<string, unknown> | null;
  status: string;
  decided_by?: string | null;
  comment?: string | null;
  executed_at?: string | null;
  result?: Record<string, unknown> | null;
}

export interface ReportFacts {
  severity?: string;
  status?: string;
  affected_services?: string[];
  rule_id?: string | null;
  created_at?: string | null;
  time_to_resolve_seconds?: number | null;
  root_cause?: { summary?: string | null; confidence?: number | null } | null;
  remediation?: { approvals?: ReportApproval[] } | null;
  resolution_summary?: string | null;
  preventive_recommendations?: string[];
}

export interface ReportText {
  summary: string;
  fix: string[];
  outcome: string;
  prevention: string[];
}

const isPerson = (actor: string) => actor.includes("@");

export function reportText(facts: ReportFacts, incident: Incident, t: Translate, language: string): ReportText {
  const analysis = incident.ai_analysis;
  // The incident's current analysis is the one the report quotes when the English texts match; only then is its
  // translation the right one to show.
  const localized = analysis ? localizeAnalysis(analysis, language).value : null;
  const recordedCause = facts.root_cause?.summary ?? null;
  const cause = recordedCause && analysis?.summary === recordedCause && localized ? localized.summary : recordedCause;

  const severityKey = SEVERITY_KEYS[(facts.severity ?? incident.severity) as Severity];
  const severity = severityKey ? t(severityKey) : String(facts.severity ?? "");
  const serviceList = facts.affected_services ?? incident.affected_services;
  const services = serviceList.join(", ") || "–";
  const rule = facts.rule_id ?? incident.rule_id;
  const detection = rule ? t("report.text.byRule", { rule: ruleName(rule, t) }) : t("report.text.manual");
  const confidence = facts.root_cause?.confidence;
  const summary = [
    t(serviceList.length === 1 ? "report.text.summary.one" : "report.text.summary", {
      severity,
      severityLower: severity.toLocaleLowerCase(language),
      services,
      detection,
      at: formatDateTime(facts.created_at ?? incident.created_at),
    }),
    cause
      ? t("report.text.cause", { cause: cause.replace(/\.$/, ""), confidence: typeof confidence === "number" ? t("incident.confidence", { n: Math.round(confidence * 100) }) : "–" })
      : t("report.text.noCause"),
  ].join(" ");

  const resolution = facts.resolution_summary ?? incident.resolution_summary;
  const approvals = facts.remediation?.approvals ?? [];
  const fix = approvals.map((a) => {
    const action = actionSentence(a.action, a.parameters ?? {}, t);
    const who = actorName(a.decided_by ?? "?", t);
    // A person's note is quoted as written; the platform's own reasons are not repeated.
    const note = a.comment && a.decided_by && isPerson(a.decided_by) ? ` (“${a.comment}”)` : "";
    const at = a.executed_at ? formatDateTime(a.executed_at) : "–";
    switch (a.status) {
      case "executed":
        return t("report.fix.executed", { action, who, note, at });
      case "failed":
        return t("report.fix.failed", { action, who, note, at, error: String(a.result?.error ?? "–") });
      case "rejected":
        return t("report.fix.rejected", { action, who, note });
      case "expired":
        return t("report.fix.expired", { action });
      case "approved":
      case "executing":
        return t("report.fix.approved", { action, who, note });
      default:
        return t("report.fix.pending", { action });
    }
  });
  const resolved = (facts.status ?? incident.status) === "RESOLVED";
  if (resolved) {
    const verified = /Recovery verified: (.+) healthy\.$/.exec(resolution ?? "");
    if (verified) fix.push(t("report.fix.verified", { services: verified[1]! }));
    else if (!approvals.some((a) => a.status === "executed")) fix.push(t("report.fix.manual", { summary: resolution || "–" }));
  }

  const status = facts.status ?? incident.status;
  const statusKey = STATUS_KEYS[status as keyof typeof STATUS_KEYS];
  const outcome = resolved
    ? [t("report.text.resolved", { duration: formatSpan(facts.time_to_resolve_seconds ?? null) }), resolution ? resolutionText(resolution, t) : ""].filter(Boolean).join(" ")
    : t("report.text.open", { status: statusKey ? t(statusKey) : status });

  const recorded = facts.preventive_recommendations ?? [];
  const sameSteps = !!analysis && JSON.stringify(analysis.recommended_next_steps) === JSON.stringify(recorded);
  const prevention = sameSteps && localized ? localized.recommended_next_steps : recorded;

  return { summary, fix, outcome, prevention };
}

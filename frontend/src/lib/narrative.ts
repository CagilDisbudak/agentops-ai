// Plain-language interpretation of platform state: incident stages, next steps, confidence, actions, evidence.
// Everything returns translated text through the given `t`, so pages stay free of wording logic.

import type { Approval, Incident, IncidentStatus, ServiceStatus, Severity } from "@/api/types";
import type { CalloutTone, Step, Tone } from "@/components/ui";
import type { MessageKey, Translate } from "@/i18n";

// -- incident stages ----------------------------------------------------------------------------------
const STAGE_INDEX: Record<IncidentStatus, number> = {
  OPEN: 0,
  INVESTIGATING: 1,
  AWAITING_APPROVAL: 2,
  RESOLVING: 3,
  RESOLVED: 4,
  FAILED: 3,
};

export function incidentSteps(t: Translate): Step[] {
  return [
    { label: t("stage.detected") },
    { label: t("stage.investigating") },
    { label: t("stage.decision") },
    { label: t("stage.fixing") },
    { label: t("stage.resolved") },
  ];
}

export function stageIndex(status: IncidentStatus): number {
  // A resolved incident has completed every stage.
  return status === "RESOLVED" ? 5 : STAGE_INDEX[status];
}

export const STATUS_KEYS: Record<IncidentStatus, MessageKey> = {
  OPEN: "status.open",
  INVESTIGATING: "status.investigating",
  AWAITING_APPROVAL: "status.awaitingApproval",
  RESOLVING: "status.resolving",
  RESOLVED: "status.resolved",
  FAILED: "status.failed",
};

export const SEVERITY_KEYS: Record<Severity, MessageKey> = {
  low: "severity.low",
  medium: "severity.medium",
  high: "severity.high",
  critical: "severity.critical",
};

export const SERVICE_STATUS_KEYS: Record<ServiceStatus, MessageKey> = {
  healthy: "service.healthy",
  degraded: "service.degraded",
  down: "service.down",
  unknown: "service.unknown",
};

export interface NextStep {
  tone: CalloutTone;
  title: string;
  body: string;
  /** What the primary button does, if any. */
  action?: "decide" | "investigate" | "report";
}

/** What is happening with an incident right now and who has to do what. */
export function nextStep(
  incident: Incident,
  t: Translate,
  opts: { canDecide: boolean; hasPendingApproval: boolean; fixApproved?: boolean },
): NextStep {
  switch (incident.status) {
    case "AWAITING_APPROVAL":
      // Between the approval and the start of the execution the incident still waits, but nobody has to act.
      if (!opts.hasPendingApproval && opts.fixApproved) {
        return { tone: "info", title: t("next.approved.title"), body: t("next.approved.body") };
      }
      return opts.hasPendingApproval
        ? {
            tone: "warn",
            title: t(opts.canDecide ? "next.decide.title" : "next.decideOther.title"),
            body: t(opts.canDecide ? "next.decide.body" : "next.decideOther.body"),
            action: opts.canDecide ? "decide" : undefined,
          }
        : { tone: "info", title: t("next.handedBack.title"), body: t("next.handedBack.body") };
    case "INVESTIGATING":
      return { tone: "info", title: t("next.investigating.title"), body: t("next.investigating.body") };
    case "RESOLVING":
      return { tone: "info", title: t("next.fixing.title"), body: t("next.fixing.body") };
    case "RESOLVED":
      return {
        tone: "ok",
        title: t("next.resolved.title"),
        body: incident.resolution_summary ? humanizeActions(incident.resolution_summary, t) : t("next.resolved.body"),
        action: "report",
      };
    case "FAILED":
      return { tone: "bad", title: t("next.failed.title"), body: t("next.failed.body"), action: "investigate" };
    case "OPEN":
    default:
      return incident.ai_analysis
        ? { tone: "info", title: t("next.analysed.title"), body: t("next.analysed.body"), action: "investigate" }
        : { tone: "info", title: t("next.open.title"), body: t("next.open.body"), action: "investigate" };
  }
}

// -- confidence, risk ----------------------------------------------------------------------------------
export function confidenceWords(value: number, t: Translate): { label: string; tone: Tone } {
  if (value >= 0.85) return { label: t("confidence.veryLikely"), tone: "ok" };
  if (value >= 0.65) return { label: t("confidence.likely"), tone: "ok" };
  if (value >= 0.4) return { label: t("confidence.possible"), tone: "warn" };
  return { label: t("confidence.uncertain"), tone: "bad" };
}

export function riskWords(risk: "low" | "medium" | "high", t: Translate): { label: string; explanation: string; tone: Tone } {
  return {
    low: { label: t("risk.low"), explanation: t("risk.low.explain"), tone: "info" as Tone },
    medium: { label: t("risk.medium"), explanation: t("risk.medium.explain"), tone: "warn" as Tone },
    high: { label: t("risk.high"), explanation: t("risk.high.explain"), tone: "bad" as Tone },
  }[risk];
}

// -- actions -----------------------------------------------------------------------------------------
/** "Restart payment-service", "Scale payment-service to 3 instances", ... */
export function actionSentence(action: string, parameters: Record<string, unknown>, t: Translate): string {
  const service = String(parameters.service ?? "");
  switch (action) {
    case "restart_demo_service":
      return t("action.restart", { service });
    case "scale_deployment":
      return t("action.scale", { service, replicas: String(parameters.replicas ?? "?") });
    case "create_github_issue":
      return t("action.issue", { repo: String(parameters.repo ?? "GitHub") });
    default:
      return action.replace(/_/g, " ");
  }
}

export function approvalSentence(approval: Approval, t: Translate): string {
  return actionSentence(approval.action, approval.parameters, t);
}

/** Replace machine notation such as `restart_demo_service {"service": "x"}` in backend text with plain sentences. */
export function humanizeActions(text: string, t: Translate): string {
  return text.replace(/\b(restart_demo_service|scale_deployment|create_github_issue) (\{[^}]*\})/g, (match, action: string, json: string) => {
    try {
      return actionSentence(action, JSON.parse(json) as Record<string, unknown>, t);
    } catch {
      return match;
    }
  });
}

// -- detection texts ------------------------------------------------------------------------------------
// Incident titles are written by the detection rules from fixed English templates (incidents/domain.py); the
// service name and exception type are the only variable parts, so they can be shown in the user's language.
const TITLE_PATTERNS: [RegExp, MessageKey][] = [
  [/^High HTTP 5xx error rate on ([a-z0-9-]+)$/, "title.http5xx"],
  [/^([a-z0-9-]+) is unavailable$/, "title.unavailable"],
  [/^Database connection failures in ([a-z0-9-]+)$/, "title.database"],
  [/^High CPU usage on ([a-z0-9-]+)$/, "title.cpu"],
  [/^High memory usage on ([a-z0-9-]+)$/, "title.memory"],
  [/^Excessive response latency on ([a-z0-9-]+)$/, "title.latency"],
  [/^Kafka consumer lag on ([a-z0-9-]+)$/, "title.consumerLag"],
];
const REPEATED = /^Repeated (\S+) in ([a-z0-9-]+)$/;

/** An incident title in the user's language when it comes from a detection rule; manual titles are kept. */
export function incidentTitle(title: string, t: Translate): string {
  for (const [pattern, key] of TITLE_PATTERNS) {
    const match = pattern.exec(title);
    if (match) return t(key, { service: match[1] ?? "" });
  }
  const repeated = REPEATED.exec(title);
  if (repeated) return t("title.repeated", { exception: repeated[1] ?? "", service: repeated[2] ?? "" });
  return title;
}

const RULE_KEYS: Record<string, MessageKey> = {
  http_5xx_rate: "rule.http_5xx_rate",
  service_unavailable: "rule.service_unavailable",
  db_connection_failure: "rule.db_connection_failure",
  high_cpu: "rule.high_cpu",
  high_memory: "rule.high_memory",
  high_latency: "rule.high_latency",
  kafka_consumer_lag: "rule.kafka_consumer_lag",
  repeated_exceptions: "rule.repeated_exceptions",
};

/** The name of a built-in detection rule; unknown ids are shown as written. */
export function ruleName(ruleId: string, t: Translate): string {
  const key = RULE_KEYS[ruleId];
  return key ? t(key) : ruleId.replace(/_/g, " ");
}

// -- evidence ----------------------------------------------------------------------------------------
const EVIDENCE_KINDS: [string, MessageKey][] = [
  ["log:", "evidence.log"],
  ["metric:", "evidence.metric"],
  ["status:", "evidence.status"],
  ["doc:", "evidence.doc"],
  ["history:", "evidence.history"],
  ["incident_evidence:", "evidence.detection"],
  ["incident:", "evidence.incident"],
];

export function evidenceKind(evidenceId: string, t: Translate): string {
  const match = EVIDENCE_KINDS.find(([prefix]) => evidenceId.startsWith(prefix));
  return match ? t(match[1]) : t("evidence.other");
}

/** Evidence items with the same explanation, shown once with a count. */
export function groupEvidence<E extends { evidence_id: string; relevance: string }>(items: E[]): { item: E; count: number }[] {
  const groups = new Map<string, { item: E; count: number }>();
  for (const item of items) {
    const key = item.relevance.trim().toLowerCase();
    const group = groups.get(key);
    if (group) group.count += 1;
    else groups.set(key, { item, count: 1 });
  }
  return [...groups.values()];
}

// Plain-language interpretation of platform state: incident stages, next steps, confidence, actions, evidence.
// Everything returns translated text through the given `t`, so pages stay free of wording logic.

import type { Approval, Incident, IncidentStatus, ServiceStatus, Severity, TimelineEvent } from "@/api/types";
import type { CalloutTone, Step, Tone } from "@/components/ui";
import type { MessageKey, Translate } from "@/i18n";
import { en } from "@/i18n/en";
import { formatNumber, percentText } from "@/lib/format";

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
        body: incident.resolution_summary ? resolutionText(incident.resolution_summary, t) : t("next.resolved.body"),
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

/** Knowledge-base sources as they open a document's evidence summary ("Runbook: …", older "incident: …"). */
const DOCUMENT_SOURCES: [RegExp, MessageKey][] = [
  [/^(?:Past incident|incident):\s*/i, "evidence.pastIncident"],
  [/^(?:Architecture note|architecture):\s*/i, "evidence.architecture"],
  [/^runbook:\s*/i, "evidence.doc"],
];

/** The label and text of one piece of evidence as the analysis cites it: knowledge-base documents are named by
 *  their source (runbook, past incident) and the source prefix and repeated headings are dropped from the text. */
export function evidenceCard(evidenceId: string, relevance: string, t: Translate): { kind: string; text: string } {
  if (evidenceId.startsWith("doc:")) {
    for (const [pattern, key] of DOCUMENT_SOURCES) {
      if (pattern.test(relevance)) return { kind: t(key), text: documentTitle(dropRepeat(relevance.replace(pattern, "").replace(/ > [^>]+$/, "")), t) };
    }
  }
  return { kind: evidenceKind(evidenceId, t), text: evidenceText(relevance, t) };
}

/** A knowledge-base document title; past incidents ("INC-0019: Excessive response latency on order-service") are
 *  written in the reader's language like any incident title. */
export function documentTitle(title: string, t: Translate): string {
  const incident = /^(INC-\d+): (.+)$/.exec(title);
  return incident ? `${incident[1]}: ${incidentTitle(incident[2]!, t)}` : title;
}

/** "A — A" → "A" (a section heading that only repeats the document title). */
function dropRepeat(text: string): string {
  const [first, ...rest] = text.split(" — ");
  return rest.length === 1 && rest[0]!.trim() === first!.trim() ? first!.trim() : text;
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

// -- timeline -------------------------------------------------------------------------------------------
const ACTOR_KEYS: Record<string, MessageKey> = {
  detector: "actor.detector",
  system: "actor.system",
  "AI Agent Service": "actor.agent",
  "MCP Server (approval checks)": "actor.mcp",
};

/** Platform components get a translated name; people (and unknown actors) are shown as recorded. */
export function actorName(actor: string, t: Translate): string {
  const key = ACTOR_KEYS[actor];
  return key ? t(key) : actor;
}

const isPerson = (actor: string) => actor.includes("@");

const str = (value: unknown) => (typeof value === "string" ? value : "");

/** "restart_demo_service {"service": "x"}" at the start of a backend message, as a plain sentence. */
function messageAction(message: string, t: Translate): string | null {
  const match = /^(?:Approval requested: |Executing approved action )?([a-z_]+) (\{.*\})/.exec(message);
  if (!match) return null;
  try {
    return actionSentence(match[1]!, JSON.parse(match[2]!) as Record<string, unknown>, t);
  } catch {
    return null;
  }
}

/** The text after the first ": " of a backend message (a reason or a person's comment). */
function messageTail(message: string): string {
  const at = message.indexOf(": ");
  return at >= 0 ? message.slice(at + 2).trim() : "";
}

/**
 * One timeline event as a sentence in the reader's language, built from its type and structured data. The
 * backend's English message is the fallback for unknown types; a person's own words (comments, decision notes)
 * are kept as written, while the platform's English explanations are shown to English readers only.
 */
export function eventText(event: TimelineEvent, t: Translate, language: string): string {
  const data = (event.data ?? {}) as Record<string, unknown>;
  const english = language === "en";
  const rule = str(data.rule_id) ? ruleName(str(data.rule_id), t) : "";
  const service = str(data.service);
  const status = (value: unknown) => (STATUS_KEYS[value as IncidentStatus] ? t(STATUS_KEYS[value as IncidentStatus]) : str(value));
  const severity = (value: unknown) => (SEVERITY_KEYS[value as Severity] ? t(SEVERITY_KEYS[value as Severity]) : str(value));
  const withNote = (text: string, note: string) => (note ? `${text}: ${note}` : text);
  const action = () => messageAction(event.message, t) ?? actionSentence(str(data.action) || event.message.split(" ")[0]!, { service: str((data.result as Record<string, unknown> | undefined)?.service) }, t);
  switch (event.type) {
    case "created":
      if (!rule) return t("event.createdManual", { actor: event.actor });
      return withNote(t("event.created", { rule }), english ? messageTail(event.message) : "");
    case "status_changed": {
      const text = t("event.status", { from: status(data.from), to: status(data.to) });
      return withNote(text, isPerson(event.actor) ? messageTail(event.message.replace(/^Status changed from [A-Z_]+ to [A-Z_]+/, "")) : "");
    }
    case "analysis_ready": {
      const confidence = typeof data.confidence === "number" ? t("incident.confidence", { n: Math.round(data.confidence * 100) }) : "";
      const text = confidence ? t("event.analysis", { confidence }) : t("next.analysed.title");
      return withNote(text, english ? messageTail(event.message) : "");
    }
    case "approval_requested":
      return t("event.approvalRequested", { action: action() });
    case "approval_approved":
    case "approval_rejected":
      return withNote(t(event.type === "approval_approved" ? "event.approved" : "event.rejected"), isPerson(event.actor) ? messageTail(event.message) : "");
    case "approval_expired":
      return t("event.expired");
    case "approval_cancelled":
      return t("event.cancelled");
    case "remediation_started":
      return t("event.fixStarted", { action: action() });
    case "remediation_executed":
      return t("event.fixSucceeded", { action: action() });
    case "remediation_failed":
      return withNote(t("event.fixFailed", { action: action() }), messageTail(event.message));
    case "signal_correlated":
      return t("event.correlated", { rule, service });
    case "signal_repeated":
      return t("event.repeated", { rule, service });
    case "severity_changed":
      return t("event.severity", { from: severity(data.from), to: severity(data.to) });
    case "condition_cleared":
      return t("event.cleared", { rule, service });
    case "report_generated":
      return t("event.report", { n: String(data.version ?? 1) });
    default:
      return humanizeActions(event.message, t);
  }
}

/** The AI agent's resolution summary in the reader's language; a person's own summary is kept as written. */
export function resolutionText(summary: string, t: Translate): string {
  const match = /^Resolved by the AI agent after human approval: (.+)\. Recovery verified: (.+) healthy\.$/.exec(summary);
  if (!match) return humanizeActions(summary, t);
  const actions = match[1]!.split("; ").map((part) => {
    const one = /^([a-z_]+) (\{.*?\}) succeeded \(approved by (.+)\)$/.exec(part);
    if (!one) return humanizeActions(part, t);
    try {
      return t("resolution.action", { action: actionSentence(one[1]!, JSON.parse(one[2]!) as Record<string, unknown>, t), who: one[3]! });
    } catch {
      return humanizeActions(part, t);
    }
  });
  return t("resolution.ai", { actions: actions.join("; "), services: match[2]! });
}

// -- evidence texts --------------------------------------------------------------------------------------
const METRIC_KEYS: Record<string, MessageKey> = {
  request_rate: "services.chart.requests",
  error_rate: "services.chart.errors",
  latency_p95_ms: "services.chart.latency",
  cpu_percent: "services.chart.cpu",
  memory_mb: "services.chart.memory",
  consumer_lag: "services.chart.lag",
};
/** Detection rules by their English name, as written into the detector's evidence summaries. */
const RULE_BY_NAME = new Map<string, string>(Object.entries(RULE_KEYS).map(([id, key]) => [en[key], id]));
const number = (raw: string) => (Number.isFinite(Number(raw)) ? formatNumber(Number(raw), Math.abs(Number(raw)) < 10 ? 2 : 0) : raw);

/**
 * Evidence summaries written by the detector and the evidence collector in fixed English shapes ("Excessive
 * response latency: 2297.8 ms (threshold 1500.0 ms, 2 consecutive checks)", "latency_p95_ms for order-service:
 * latest=1e+04 max=1e+04", "order-service status=healthy"), in the reader's language. Log lines, document titles
 * and anything else are returned unchanged.
 */
export function evidenceText(text: string, t: Translate): string {
  const breach = /^(.+): (-?[\d.]+%?)( ms| MB| messages|%)? \(threshold (-?[\d.]+%?)( ms| MB| messages|%)?, (\d+) consecutive checks\)$/.exec(text);
  if (breach) {
    const id = RULE_BY_NAME.get(breach[1]!);
    if (id) {
      const unit = (u: string | undefined) => (u ?? "").trim() === "messages" ? "" : (u ?? "");
      return t("evidence.text.breach", {
        rule: ruleName(id, t),
        value: `${breach[2]!}${unit(breach[3])}`,
        threshold: `${breach[4]!}${unit(breach[5])}`,
        n: breach[6]!,
      });
    }
  }
  const unreachable = /^Service unreachable for (\d+) consecutive checks$/.exec(text);
  if (unreachable) return t("evidence.text.unreachable", { n: unreachable[1]! });
  const series = /^([a-z0-9_]+) for ([a-z0-9-]+): latest=(\S+) max=(\S+)$/.exec(text);
  if (series && METRIC_KEYS[series[1]!]) {
    return t("evidence.text.series", { metric: t(METRIC_KEYS[series[1]!]!), service: series[2]!, latest: number(series[3]!), max: number(series[4]!) });
  }
  const status = /^([a-z0-9-]+) status=(healthy|degraded|down|unknown)$/.exec(text);
  if (status) return t("evidence.text.status", { service: status[1]!, status: t(SERVICE_STATUS_KEYS[status[2] as ServiceStatus]) });
  return text;
}

// -- incident descriptions ----------------------------------------------------------------------------------

/** A detection rule's incident description (domain.describe) in the reader's language; manual text is kept. */
export function incidentDescription(text: string, t: Translate): string {
  let m: RegExpExecArray | null;
  if ((m = /^5xx error rate ([\d.]+%) exceeded ([\d.]+%) for (\d+) consecutive checks\.$/.exec(text)))
    return t("desc.errorRate", { value: percentText(m[1]!), threshold: percentText(m[2]!), n: m[3]! });
  if ((m = /^Readiness probe failed for (\d+) consecutive checks\.$/.exec(text))) return t("desc.down", { n: m[1]! });
  if ((m = /^(\d+) database connection errors within (\d+)s\.$/.exec(text))) return t("desc.db", { count: m[1]!, window: m[2]! });
  if ((m = /^CPU (\d+%) above (\d+%) for (\d+) consecutive checks\.$/.exec(text)))
    return t("desc.cpu", { value: percentText(m[1]!), threshold: percentText(m[2]!), n: m[3]! });
  if ((m = /^Resident memory (\d+) MB above (\d+) MB for (\d+) consecutive checks\.$/.exec(text)))
    return t("desc.memory", { value: m[1]!, threshold: m[2]!, n: m[3]! });
  if ((m = /^p95 latency (\d+) ms above (\d+) ms for (\d+) consecutive checks\.$/.exec(text)))
    return t("desc.latency", { value: m[1]!, threshold: m[2]!, n: m[3]! });
  if ((m = /^Consumer is (\d+) messages behind \(threshold (\d+)\)\.$/.exec(text))) return t("desc.lag", { value: m[1]!, threshold: m[2]! });
  if ((m = /^(\d+) occurrences within (\d+)s: ([\s\S]*)$/.exec(text))) return t("desc.repeated", { count: m[1]!, window: m[2]!, message: m[3]! });
  return text;
}

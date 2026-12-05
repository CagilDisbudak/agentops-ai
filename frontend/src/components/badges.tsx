import type { ApprovalStatus, IncidentStatus, LogLevel, RunStatus, ServiceStatus, Severity } from "@/api/types";
import { Badge, Dot, type Tone } from "@/components/ui";
import { humanize } from "@/lib/format";

export const severityTone: Record<Severity, Tone> = { low: "info", medium: "warn", high: "bad", critical: "critical" };

export function SeverityBadge({ severity }: { severity: Severity }) {
  return <Badge tone={severityTone[severity]}>{severity.toUpperCase()}</Badge>;
}

const incidentTone: Record<IncidentStatus, Tone> = {
  OPEN: "bad",
  INVESTIGATING: "accent",
  AWAITING_APPROVAL: "warn",
  RESOLVING: "info",
  RESOLVED: "ok",
  FAILED: "critical",
};

export function IncidentStatusBadge({ status }: { status: IncidentStatus }) {
  return <Badge tone={incidentTone[status]}>{status.replace("_", " ")}</Badge>;
}

export const serviceTone: Record<ServiceStatus, Tone> = { healthy: "ok", degraded: "warn", down: "bad", unknown: "neutral" };

export function ServiceStatusBadge({ status }: { status: ServiceStatus }) {
  return (
    <Badge tone={serviceTone[status] ?? "neutral"}>
      <Dot tone={serviceTone[status] ?? "neutral"} />
      {status}
    </Badge>
  );
}

const approvalTone: Record<ApprovalStatus, Tone> = {
  pending: "warn",
  approved: "accent",
  rejected: "neutral",
  expired: "neutral",
  executing: "info",
  executed: "ok",
  failed: "bad",
};

export function ApprovalStatusBadge({ status }: { status: ApprovalStatus }) {
  return <Badge tone={approvalTone[status]}>{status}</Badge>;
}

const runTone: Record<RunStatus, Tone> = {
  running: "accent",
  awaiting_approval: "warn",
  completed: "ok",
  failed: "bad",
  timed_out: "bad",
  cancelled: "neutral",
};

export function RunStatusBadge({ status }: { status: RunStatus }) {
  return <Badge tone={runTone[status]}>{humanize(status)}</Badge>;
}

const levelTone: Record<LogLevel, Tone> = { DEBUG: "neutral", INFO: "info", WARNING: "warn", ERROR: "bad", CRITICAL: "critical" };

export function LogLevelBadge({ level }: { level: LogLevel }) {
  return <Badge tone={levelTone[level]} className="font-mono">{level}</Badge>;
}

export function RiskBadge({ risk }: { risk: "low" | "medium" | "high" }) {
  return <Badge tone={risk === "high" ? "bad" : risk === "medium" ? "warn" : "info"}>{risk} risk</Badge>;
}

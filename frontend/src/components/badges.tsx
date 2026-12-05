import type { ApprovalStatus, IncidentStatus, LogLevel, RunStatus, ServiceStatus, Severity } from "@/api/types";
import { Badge, StatusText, type Tone } from "@/components/ui";
import { type MessageKey, useT } from "@/i18n";
import { SERVICE_STATUS_KEYS, SEVERITY_KEYS, STATUS_KEYS } from "@/lib/narrative";

export const severityTone: Record<Severity, Tone> = { low: "neutral", medium: "warn", high: "bad", critical: "critical" };

export function SeverityBadge({ severity }: { severity: Severity }) {
  const t = useT();
  return <StatusText tone={severityTone[severity]}>{t(SEVERITY_KEYS[severity])}</StatusText>;
}

export const incidentTone: Record<IncidentStatus, Tone> = {
  OPEN: "bad",
  INVESTIGATING: "info",
  AWAITING_APPROVAL: "warn",
  RESOLVING: "info",
  RESOLVED: "ok",
  FAILED: "critical",
};

export function IncidentStatusBadge({ status }: { status: IncidentStatus }) {
  const t = useT();
  return <StatusText tone={incidentTone[status]}>{t(STATUS_KEYS[status])}</StatusText>;
}

export const serviceTone: Record<ServiceStatus, Tone> = { healthy: "ok", degraded: "warn", down: "bad", unknown: "neutral" };

export function ServiceStatusBadge({ status }: { status: ServiceStatus }) {
  const t = useT();
  return <StatusText tone={serviceTone[status] ?? "neutral"}>{t(SERVICE_STATUS_KEYS[status] ?? "service.unknown")}</StatusText>;
}

const approvalTone: Record<ApprovalStatus, Tone> = {
  pending: "warn",
  approved: "info",
  rejected: "neutral",
  expired: "neutral",
  executing: "info",
  executed: "ok",
  failed: "bad",
};

export function ApprovalStatusBadge({ status }: { status: ApprovalStatus }) {
  const t = useT();
  return <StatusText tone={approvalTone[status]}>{t(`approval.status.${status}` as MessageKey)}</StatusText>;
}

const runTone: Record<RunStatus, Tone> = {
  running: "info",
  awaiting_approval: "warn",
  completed: "ok",
  failed: "bad",
  timed_out: "bad",
  cancelled: "neutral",
};

export function RunStatusBadge({ status }: { status: RunStatus }) {
  const t = useT();
  return <StatusText tone={runTone[status]}>{t(`run.status.${status}` as MessageKey)}</StatusText>;
}

const levelTone: Record<LogLevel, Tone> = { DEBUG: "neutral", INFO: "neutral", WARNING: "warn", ERROR: "bad", CRITICAL: "critical" };

export function LogLevelBadge({ level }: { level: LogLevel }) {
  return <Badge tone={levelTone[level]} className="font-mono">{level}</Badge>;
}

export function RiskBadge({ risk }: { risk: "low" | "medium" | "high" }) {
  const t = useT();
  return <StatusText tone={risk === "high" ? "bad" : risk === "medium" ? "warn" : "neutral"}>{t(`risk.${risk}` as MessageKey)}</StatusText>;
}

import type { ApprovalStatus, IncidentStatus, LogLevel, RunStatus, ServiceStatus, Severity } from "@/api/types";
import { Badge, Dot, type Tone } from "@/components/ui";
import { type MessageKey, useT } from "@/i18n";
import { SERVICE_STATUS_KEYS, SEVERITY_KEYS, STATUS_KEYS } from "@/lib/narrative";

export const severityTone: Record<Severity, Tone> = { low: "info", medium: "warn", high: "bad", critical: "critical" };

export function SeverityBadge({ severity }: { severity: Severity }) {
  const t = useT();
  return <Badge tone={severityTone[severity]}>{t(SEVERITY_KEYS[severity])}</Badge>;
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
  const t = useT();
  return <Badge tone={incidentTone[status]}>{t(STATUS_KEYS[status])}</Badge>;
}

export const serviceTone: Record<ServiceStatus, Tone> = { healthy: "ok", degraded: "warn", down: "bad", unknown: "neutral" };

export function ServiceStatusBadge({ status }: { status: ServiceStatus }) {
  const t = useT();
  return (
    <Badge tone={serviceTone[status] ?? "neutral"}>
      <Dot tone={serviceTone[status] ?? "neutral"} />
      {t(SERVICE_STATUS_KEYS[status] ?? "service.unknown")}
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
  const t = useT();
  return <Badge tone={approvalTone[status]}>{t(`approval.status.${status}` as MessageKey)}</Badge>;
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
  const t = useT();
  return <Badge tone={runTone[status]}>{t(`run.status.${status}` as MessageKey)}</Badge>;
}

const levelTone: Record<LogLevel, Tone> = { DEBUG: "neutral", INFO: "info", WARNING: "warn", ERROR: "bad", CRITICAL: "critical" };

export function LogLevelBadge({ level }: { level: LogLevel }) {
  return <Badge tone={levelTone[level]} className="font-mono">{level}</Badge>;
}

export function RiskBadge({ risk }: { risk: "low" | "medium" | "high" }) {
  const t = useT();
  return <Badge tone={risk === "high" ? "bad" : risk === "medium" ? "warn" : "info"}>{t(`risk.${risk}` as MessageKey)}</Badge>;
}

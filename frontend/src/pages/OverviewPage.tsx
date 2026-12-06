import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Bot, Check, Clock, FileText, Loader2, ShieldCheck } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";

import { agent, approvals, incidents, keys, logs, notifications as notificationsApi, services } from "@/api/endpoints";
import type { Approval, Incident, Notification, Service, TimelineEvent } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { DecisionDialog } from "@/components/ApprovalCard";
import { StackedBars, TimeSeriesChart } from "@/components/charts";
import { DependencyGraph } from "@/components/DependencyGraph";
import { IncidentStatusBadge, SeverityBadge } from "@/components/badges";
import { ServiceMap } from "@/components/ServiceMap";
import {
  Badge,
  Band,
  BigValue,
  Button,
  Callout,
  type CalloutTone,
  Card,
  CardHeader,
  Collapsible,
  ConfidenceRing,
  Dot,
  EmptyState,
  ErrorState,
  Eyebrow,
  InfoTip,
  LiveDot,
  QueryView,
  Skeleton,
  type Tone,
} from "@/components/ui";
import { useChannel, useLiveInvalidate } from "@/hooks/useLive";
import { type Translate, useI18n, useT } from "@/i18n";
import { cn } from "@/lib/cn";
import {
  formatClock,
  formatCompact,
  formatDayTime,
  formatDuration,
  formatNumber,
  formatPercent,
  formatPercentWhole,
  formatSpan,
  formatTime,
  timeAgo,
  timeUntil,
} from "@/lib/format";
import { localizeAnalysis, localizeApproval } from "@/lib/localize";
import {
  actionSentence,
  actorName,
  approvalSentence,
  evidenceCard,
  eventText,
  incidentDescription,
  incidentTitle,
  nextStep,
  resolutionText,
  riskWords,
  ruleName,
  SERVICE_STATUS_KEYS,
  SEVERITY_KEYS,
} from "@/lib/narrative";
import { notificationText } from "@/lib/notifications";
import { P } from "@/lib/permissions";
import { milestones, secondsBetween, SIGNAL_EVENTS, sortEvents } from "@/lib/story";

const LEVEL_COLORS: Record<string, string> = { INFO: "#9198a3", WARNING: "#ffb547", ERROR: "#ff5d5d", CRITICAL: "#ff6b9a" };

// -- small pieces ----------------------------------------------------------------------------------------
/** The current time, refreshed every `ms` milliseconds (clocks, waiting timers). */
function useNow(ms: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(id);
  }, [ms]);
  return now;
}

/** Puts a styled node in place of `{name}` in a translated sentence. */
function slot(template: string, name: string, node: ReactNode): ReactNode {
  const [before, after] = template.split(`{${name}}`);
  return (
    <>
      {before}
      {node}
      {after}
    </>
  );
}

function withPeriod(text: string): string {
  return /[.!?…]$/.test(text.trim()) ? text : `${text}.`;
}

/** The incident the front page talks about: the one waiting for a person first, then failures, then the rest. */
function primaryIncident(active: Incident[]): Incident | undefined {
  const order = ["AWAITING_APPROVAL", "FAILED", "INVESTIGATING", "RESOLVING", "OPEN"];
  const severity = ["critical", "high", "medium", "low"];
  return [...active].sort(
    (a, b) => order.indexOf(a.status) - order.indexOf(b.status) || severity.indexOf(a.severity) - severity.indexOf(b.severity),
  )[0];
}

const GLOW: Record<"ok" | "warn" | "bad", string> = {
  ok: "color-mix(in oklab, var(--color-ok) 11%, transparent)",
  warn: "color-mix(in oklab, var(--color-warn) 11%, transparent)",
  bad: "color-mix(in oklab, var(--color-bad) 14%, transparent)",
};

/** The full-width band behind the hero: a dotted grid and a soft glow in the colour of the situation. */
function HeroBand({ glow, children }: { glow: keyof typeof GLOW; children: ReactNode }) {
  return (
    <Band glow={GLOW[glow]} className="pb-12 lg:pb-16 lg:pt-14">
      <div className="grid items-center gap-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)] xl:gap-16">{children}</div>
    </Band>
  );
}

// -- headline numbers ------------------------------------------------------------------------------------
function Kpis({ open, pending }: { open: number | undefined; pending: number }) {
  const t = useT();
  const stats = useQuery({ queryKey: keys.incidentStats, queryFn: () => incidents.stats(24), refetchInterval: 60_000 });
  const items: { label: string; tip?: string; value: string; hint: string }[] = [
    { label: t("home.stat.open"), value: open === undefined ? "–" : formatNumber(open), hint: pending === 1 ? t("nav.pendingBadge.one") : pending > 0 ? t("nav.pendingBadge", { n: pending }) : t("home.kpi.noPending") },
    { label: t("kpi.mttd"), tip: t("kpi.mttd.tip"), value: formatDuration(stats.data?.mttd_seconds), hint: t("kpi.last24h") },
    { label: t("kpi.mttr"), tip: t("kpi.mttr.tip"), value: formatDuration(stats.data?.mttr_seconds), hint: t("kpi.last24h") },
  ];
  return (
    <dl className="grid gap-x-6 gap-y-5 border-t border-border pt-6 sm:grid-cols-3">
      {items.map((item) => (
        <div key={item.label} className="flex min-w-0 flex-col gap-2">
          <dt className="flex items-center gap-1.5 text-[13px] text-muted">
            {item.label}
            {item.tip && <InfoTip text={item.tip} />}
          </dt>
          <dd className="m-0">
            <BigValue text={item.value} className="text-[44px] text-fg" />
          </dd>
          <dd className={cn("m-0 text-xs", pending > 0 && item.label === t("home.stat.open") ? "text-warn" : "text-muted")}>{item.hint}</dd>
        </div>
      ))}
    </dl>
  );
}

// -- the hero when nothing is burning --------------------------------------------------------------------
function CalmHero({ list, open, pending, lastResolved }: { list: Service[]; open: number | undefined; pending: number; lastResolved?: Incident }) {
  const t = useT();
  const now = useNow(30_000);
  const unhealthy = list.filter((s) => s.status === "down" || s.status === "degraded");
  const healthy = list.filter((s) => s.status === "healthy").length;
  const watching = unhealthy.length > 0;
  return (
    <HeroBand glow={watching ? "warn" : "ok"}>
      <div className="flex min-w-0 flex-col gap-7">
        <Eyebrow>
          <LiveDot tone={watching ? "warn" : "ok"} />
          <span>
            {t("header.live")} · {formatDayTime(new Date(now))}
          </span>
        </Eyebrow>
        {watching ? (
          <>
            <h1 className="font-display text-[clamp(2.6rem,5vw,4.5rem)] font-semibold leading-[1] tracking-[-0.035em] text-balance">
              {unhealthy.length === 1 ? t("home.banner.watching.one") : t("home.banner.watching", { n: unhealthy.length })}
              <span className="text-warn">.</span>
            </h1>
            <p className="max-w-xl font-mono text-base leading-relaxed text-muted text-pretty">{unhealthy.map((s) => s.name).join(", ")}</p>
          </>
        ) : (
          <>
            <h1 className="font-display text-[clamp(3rem,6.4vw,5.75rem)] font-semibold leading-[0.95] tracking-[-0.04em] text-balance">
              {t("home.banner.ok")}
              <span className="text-ok">.</span>
            </h1>
            <p className="max-w-xl text-lg leading-relaxed text-muted text-pretty">
              {t("home.banner.ok.body", { healthy, total: list.length })}
              {lastResolved?.resolved_at && <span>. {t("home.hero.lastResolved", { when: timeAgo(lastResolved.resolved_at) })}</span>}
            </p>
          </>
        )}
        <Kpis open={open} pending={pending} />
      </div>
      <ServiceMap services={list} showLegend={watching} />
    </HeroBand>
  );
}

// -- the hero during an incident -------------------------------------------------------------------------
function AiFinding({ incident, events }: { incident: Incident; events: TimelineEvent[] | undefined }) {
  const t = useT();
  if (!incident.ai_analysis || incident.status === "INVESTIGATING") {
    // Only a running investigation gets the spinner; an incident nobody is looking at (or one where the agent gave
    // up) must not look as if the AI were still working on it.
    const running = incident.status === "INVESTIGATING";
    return (
      <div className={cn("flex items-center gap-4 rounded-2xl border px-5 py-4", running ? "border-ai/30 bg-ai/[0.06]" : "border-border bg-surface-1")}>
        <span className={cn("flex size-[60px] shrink-0 items-center justify-center rounded-full border-[5px]", running ? "border-ai/20" : "border-border")}>
          {running ? <Loader2 className="size-5 animate-spin text-ai" aria-hidden /> : <Bot className="size-5 text-muted" aria-hidden />}
        </span>
        <div className="min-w-0 space-y-1">
          <p className="text-base font-semibold">{running ? t("next.investigating.title") : t("home.hero.noAnalysis.title")}</p>
          <p className="text-[13px] text-muted">
            {running ? t("next.investigating.body") : incident.status === "FAILED" ? t("next.failed.body") : t("home.hero.noAnalysis.body")}
          </p>
        </div>
      </div>
    );
  }
  const analysis = incident.ai_analysis;
  const percent = Math.round(analysis.confidence * 100);
  const cause = events?.find((e) => e.type === "analysis_ready");
  const took = cause ? secondsBetween(incident.created_at, cause.occurred_at) : null;
  const kinds = new Map<string, number>();
  for (const e of analysis.evidence) {
    const kind = evidenceCard(e.evidence_id, e.relevance, t).kind;
    kinds.set(kind, (kinds.get(kind) ?? 0) + 1);
  }
  return (
    <div className="flex items-center gap-5 rounded-2xl border border-ai/30 bg-ai/[0.06] px-5 py-4">
      <ConfidenceRing value={analysis.confidence} label={formatPercentWhole(percent)} description={t("incident.confidence", { n: percent })} size={60} />
      <div className="min-w-0 space-y-1">
        <p className="text-base font-semibold">
          {took !== null ? slot(t("home.hero.aiFoundIn"), "duration", <span className="text-ai">{formatSpan(took)}</span>) : t("home.hero.aiFound")}
        </p>
        <p className="text-[13px] text-muted">
          {[...kinds.entries()].map(([kind, n], i) => (
            <span key={kind}>
              {i > 0 && " · "}
              {kind} <span className="font-mono text-fg">×{n}</span>
            </span>
          ))}
          {kinds.size === 0 && t("incident.confidence", { n: percent })}
        </p>
      </div>
    </div>
  );
}

function DecisionPanel({ approval: original }: { approval: Approval }) {
  const { can } = useAuth();
  const { t, language } = useI18n();
  const approval = localizeApproval(original, language).value;
  const now = useNow(1000);
  const [decision, setDecision] = useState<"approve" | "reject" | null>(null);
  const risk = riskWords(approval.risk_level, t);
  const waited = (now - Date.parse(approval.requested_at)) / 1000;
  return (
    <div className="flex flex-col gap-5 rounded-[22px] border border-warn/45 bg-surface-1 p-5 shadow-[0_0_0_6px_color-mix(in_oklab,var(--color-warn)_6%,transparent),0_30px_80px_rgba(0,0,0,0.45)] sm:p-7">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Eyebrow className="text-warn">
          <LiveDot tone="warn" />
          {can(P.approvalsDecide) ? t("next.decide.title") : t("next.decideOther.title")}
        </Eyebrow>
        <span className="flex items-center gap-1.5 font-mono text-[13px] text-fg" title={t("decision.expires", { when: timeUntil(approval.expires_at) })}>
          <Clock className="size-3.5 text-muted" aria-hidden />
          {formatClock(waited)}
        </span>
      </div>
      <div className="space-y-2">
        <h2 className="font-display text-2xl font-semibold leading-tight tracking-tight">{approvalSentence(approval, t)}</h2>
        {/* The root cause the backend appends to the reasoning is the summary printed right above the panel. */}
        <p className="text-[15px] leading-relaxed text-muted text-pretty">{approval.reasoning.replace(/\s*\((?:root cause|kök neden): [\s\S]*\)$/, "")}</p>
        <p className="text-[13px] leading-relaxed text-muted">
          <span className="text-fg">{t("incident.fix.impact")}</span> {approval.expected_impact}
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Badge tone={risk.tone} title={risk.explanation}>{risk.label}</Badge>
        <Badge>
          <ShieldCheck className="size-3" aria-hidden />
          {t("home.decision.once")}
        </Badge>
      </div>
      {can(P.approvalsDecide) ? (
        <div className="flex flex-wrap items-center gap-2.5">
          <Button variant="success" size="lg" icon={<Check />} onClick={() => setDecision("approve")}>
            {t("home.decision.approve")}
          </Button>
          <Button size="lg" onClick={() => setDecision("reject")}>
            {t("decision.reject")}
          </Button>
          <Link to={`/incidents/${approval.incident_id}`} className="ml-auto inline-flex min-h-11 items-center gap-2 text-sm text-muted hover:text-fg">
            {t("home.decision.review")}
            <ArrowRight className="size-4" aria-hidden />
          </Link>
        </div>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-[13px] text-muted">{t("decision.notAllowed")}</p>
          <Link to={`/incidents/${approval.incident_id}`} className="inline-flex items-center gap-2 text-sm text-muted hover:text-fg">
            {t("home.decision.review")}
            <ArrowRight className="size-4" aria-hidden />
          </Link>
        </div>
      )}
      {decision && <DecisionDialog approval={approval} decision={decision} onClose={() => setDecision(null)} />}
    </div>
  );
}

function IncidentHero({ incident, approval, fixApproved, list, events }: { incident: Incident; approval?: Approval; fixApproved: boolean; list: Service[]; events: TimelineEvent[] | undefined }) {
  const { t, language } = useI18n();
  const { can } = useAuth();
  const navigate = useNavigate();
  const analysis = incident.ai_analysis ? localizeAnalysis(incident.ai_analysis, language).value : null;
  const headline = withPeriod(analysis?.primary_hypothesis.title || incidentTitle(incident.title, t));
  const others = list.filter((s) => !incident.affected_services.includes(s.name) && s.status === "healthy").length;
  const step = nextStep(incident, t, { canDecide: can(P.approvalsDecide), hasPendingApproval: !!approval, fixApproved });
  const stepTone: CalloutTone = step.tone === "ok" || step.tone === "warn" || step.tone === "bad" || step.tone === "info" ? step.tone : "neutral";
  return (
    <HeroBand glow="bad">
      <div className="flex min-w-0 flex-col gap-6">
        <Eyebrow className="text-bad">
          <LiveDot tone="bad" />
          <span>
            {t("home.hero.incident")} · {incident.key} · {t(SEVERITY_KEYS[incident.severity])}
          </span>
          <span className="tracking-[0.06em] text-muted">{t("incident.detected", { when: timeAgo(incident.created_at) })}</span>
        </Eyebrow>
        <h1 className="font-display text-[clamp(2.4rem,4.6vw,4.1rem)] font-semibold leading-[1.02] tracking-[-0.035em] text-balance">{headline}</h1>
        <p className="max-w-xl text-lg leading-relaxed text-muted text-pretty">
          {analysis?.summary || incidentDescription(incident.description, t)}
          {others > 0 && <span> {others === 1 ? t("home.hero.othersHealthy.one") : t("home.hero.othersHealthy", { n: others })}</span>}
        </p>
        <AiFinding incident={incident} events={events} />
        {/* While the AI investigates, the finding card above already says so; a second "investigating" box is noise. */}
        {approval ? (
          <DecisionPanel approval={approval} />
        ) : incident.status === "INVESTIGATING" ? null : (
          <Callout
            tone={stepTone}
            icon={incident.status === "RESOLVING" ? <Loader2 className="animate-spin" /> : <ShieldCheck />}
            title={step.title}
            actions={<Button onClick={() => navigate(`/incidents/${incident.id}`)}>{t("home.banner.open")}</Button>}
          >
            {step.body}
          </Callout>
        )}
      </div>
      <ServiceMap services={list} affected={incident.affected_services} showLegend />
    </HeroBand>
  );
}

// -- below the hero during an incident -------------------------------------------------------------------
const EVENT_DOT: Record<string, string> = {
  created: "bg-bad",
  analysis_ready: "bg-ai",
  approval_requested: "bg-ai",
  approval_approved: "bg-warn",
  approval_rejected: "bg-warn",
  remediation_executed: "bg-ok",
  remediation_failed: "bg-bad",
  report_generated: "bg-ok",
};

function eventDot(e: TimelineEvent): string {
  if (e.type === "status_changed") return e.data?.to === "INVESTIGATING" ? "bg-ai" : e.data?.to === "RESOLVED" ? "bg-ok" : "bg-muted/60";
  return EVENT_DOT[e.type] ?? "";
}

function IncidentTrace({ incident, events, waiting }: { incident: Incident; events: TimelineEvent[] | undefined; waiting: boolean }) {
  const { t, language } = useI18n();
  const { can } = useAuth();
  // The detection itself, then the latest steps. Repeated and correlated detector signals arrive every few minutes
  // and would push the AI's own steps out of view; they stay on the incident page.
  const sorted = events ? sortEvents(events).filter((e) => !SIGNAL_EVENTS.has(e.type)) : [];
  const shown = sorted.length > 9 ? [sorted[0]!, ...sorted.slice(-8)] : sorted;
  const working = incident.status === "INVESTIGATING" || incident.status === "RESOLVING";
  return (
    <Card className="min-w-0 flex-[2_1_560px] p-5 sm:p-7">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-display text-[22px] font-semibold tracking-tight">{t("home.trace.title")}</h2>
        <span className="flex items-center gap-2 font-mono text-xs text-muted">
          <Dot tone="bad" />
          {t("home.trace.live")}
        </span>
      </div>
      {!events ? (
        <div className="space-y-3"><Skeleton className="h-5" /><Skeleton className="h-5" /><Skeleton className="h-5" /></div>
      ) : (
        <ol className="flex flex-col">
          {shown.map((e) => {
            const signal = SIGNAL_EVENTS.has(e.type);
            const dot = eventDot(e);
            return (
              <li key={e.id} className="grid grid-cols-[72px_16px_minmax(0,1fr)] items-start gap-x-3 pb-4">
                <span className="pt-0.5 font-mono text-xs text-muted" title={timeAgo(e.occurred_at)}>{formatTime(e.occurred_at)}</span>
                <span className="flex justify-center pt-1.5">
                  {dot ? <span className={cn("size-2.5 rounded-full", dot)} /> : <span className="size-2.5 rounded-full border-2 border-border-strong" />}
                </span>
                <span className={cn("text-[15px] leading-snug", signal ? "text-muted" : "text-fg")}>
                  {eventText(e, t, language)}
                  <span className="text-muted"> · {actorName(e.actor, t)}</span>
                </span>
              </li>
            );
          })}
          {(waiting || working) && (
            <li className="grid grid-cols-[72px_16px_minmax(0,1fr)] items-center gap-x-3 border-t border-dashed border-border-strong pt-4">
              <span className={cn("font-mono text-xs", waiting ? "text-warn" : "text-ai")}>{t("home.trace.now")}</span>
              <span className="flex justify-center">
                <LiveDot tone={waiting ? "warn" : "info"} className={cn(!waiting && "bg-ai text-ai")} />
              </span>
              <span className={cn("text-[15px] font-semibold", waiting ? "text-warn" : "text-ai")}>
                {waiting ? (can(P.approvalsDecide) ? t("home.trace.waiting") : t("home.trace.waitingOther")) : incident.status === "RESOLVING" ? t("next.fixing.title") : t("next.investigating.title")}
              </span>
            </li>
          )}
        </ol>
      )}
    </Card>
  );
}

function Impact({ incident, list }: { incident: Incident; list: Service[] }) {
  const t = useT();
  const affected = incident.affected_services;
  const others = list.filter((s) => !affected.includes(s.name));
  const othersHealthy = others.every((s) => s.status === "healthy");
  const othersWorst = others.some((s) => s.status === "down") ? "down" : others.some((s) => s.status === "degraded") ? "degraded" : others.some((s) => s.status === "unknown") ? "unknown" : "healthy";
  return (
    <Card className="min-w-0 flex-[1_1_320px] p-5 sm:p-7">
      <h2 className="font-display text-[22px] font-semibold tracking-tight">{t("home.impact.title")}</h2>
      <div className="mt-4 flex items-baseline gap-3">
        <span className="font-display text-[64px] font-medium leading-none tracking-[-0.04em]">
          {affected.length}
          <span className="text-muted/60">/{list.length}</span>
        </span>
        <span className="text-sm text-muted">{t("home.impact.services")}</span>
      </div>
      <ul className="mt-5">
        {affected.map((name) => {
          const s = list.find((x) => x.name === name);
          const tone: Tone = s?.status === "down" ? "bad" : "warn";
          return (
            <li key={name} className="flex items-center justify-between gap-3 border-t border-border py-3">
              <span className="flex min-w-0 items-center gap-2.5 font-mono text-[13px]">
                <Dot tone={tone} />
                <span className="truncate">{name}</span>
              </span>
              <span className={cn("text-[13px]", tone === "bad" ? "text-bad" : "text-warn")}>
                {s ? t(SERVICE_STATUS_KEYS[s.status === "healthy" ? "degraded" : s.status]) : t(SERVICE_STATUS_KEYS.unknown)}
              </span>
            </li>
          );
        })}
        {others.length > 0 && (
          <li className="flex items-center justify-between gap-3 border-t border-border py-3">
            <span className="flex items-center gap-2.5 text-[13px] text-muted">
              <Dot tone={othersHealthy ? "ok" : othersWorst === "down" ? "bad" : "warn"} />
              {others.length === 1 ? t("home.impact.others.one") : t("home.impact.others", { n: others.length })}
            </span>
            <span className={cn("text-[13px]", othersHealthy ? "text-ok" : othersWorst === "down" ? "text-bad" : "text-warn")}>{t(SERVICE_STATUS_KEYS[othersWorst])}</span>
          </li>
        )}
      </ul>
      <p className="mt-3 text-[13px] leading-relaxed text-muted">{t("incident.fix.safety")}</p>
    </Card>
  );
}

function OtherIncidents({ items }: { items: Incident[] }) {
  const t = useT();
  if (items.length === 0) return null;
  return (
    <Card className="min-w-0 basis-full overflow-hidden">
      <CardHeader title={t("home.incidents.title")} />
      <ul>
        {items.map((i) => (
          <li key={i.id} className="border-b border-border last:border-b-0">
            <Link to={`/incidents/${i.id}`} className="flex flex-wrap items-center gap-x-5 gap-y-1 px-5 py-3.5 hover:bg-surface-2/60">
              <span className="font-mono text-xs text-muted">{i.key}</span>
              <span className="min-w-0 flex-[1_1_260px] truncate font-medium">{incidentTitle(i.title, t)}</span>
              <SeverityBadge severity={i.severity} />
              <IncidentStatusBadge status={i.status} />
              <span className="font-mono text-xs text-muted">{timeAgo(i.created_at)}</span>
            </Link>
          </li>
        ))}
      </ul>
    </Card>
  );
}

// -- the last resolved incident, told start to finish ----------------------------------------------------
interface StoryStep {
  key: string;
  at: string;
  label: string;
  detail: string;
  dot: string;
  /** Colour of the line towards the next step: who was working in between. */
  rail?: string;
}

function storySteps(incident: Incident, events: TimelineEvent[], t: Translate): StoryStep[] {
  const m = milestones(incident, events);
  const steps: StoryStep[] = [
    { key: "detected", at: m.detected, label: t("stage.detected"), detail: incident.rule_id ? ruleName(incident.rule_id, t) : "", dot: "bg-bad" },
  ];
  if (m.cause) {
    const n = incident.ai_analysis ? Math.round(incident.ai_analysis.confidence * 100) : null;
    steps.push({ key: "cause", at: m.cause.occurred_at, label: t("story.cause"), detail: n !== null ? t("incident.confidence", { n }) : actorName(m.cause.actor, t), dot: "bg-ai" });
  }
  if (m.decided) {
    const approved = m.decided.type === "approval_approved";
    steps.push({ key: "decided", at: m.decided.occurred_at, label: approved ? t("story.approved") : t("story.rejected"), detail: actorName(m.decided.actor, t), dot: "bg-warn" });
  }
  if (m.executed) {
    const ok = m.executed.type === "remediation_executed";
    steps.push({ key: "executed", at: m.executed.occurred_at, label: ok ? t("story.fixed") : t("story.fixFailed"), detail: actorName(m.executed.actor, t), dot: ok ? "bg-ok" : "bg-bad" });
  }
  if (m.resolved) {
    // "Recovery verified" only after a fix that ran; an incident closed by hand is simply resolved, by whom it says.
    const closedBy = [...events].reverse().find((e) => e.type === "status_changed" && e.data?.to === "RESOLVED")?.actor;
    // The services the agent checked after the fix (not simply the first affected one).
    const verified = /Recovery verified: (.+) healthy\.$/.exec(incident.resolution_summary ?? "")?.[1] ?? incident.affected_services[0];
    steps.push(
      m.fixed
        ? { key: "resolved", at: m.resolved, label: t("story.verified"), detail: verified ? t("story.verifiedBody", { service: verified }) : "", dot: "bg-ok" }
        : { key: "resolved", at: m.resolved, label: t("stage.resolved"), detail: closedBy ? actorName(closedBy, t) : "", dot: "bg-ok" },
    );
  }
  const railFor: Record<string, string> = { cause: "bg-ai/50", decided: "bg-warn/45", executed: "bg-ok/40", resolved: "bg-ok/40" };
  return steps.map((step, i) => ({ ...step, rail: steps[i + 1] ? railFor[steps[i + 1]!.key] ?? "bg-border-strong" : undefined }));
}

function LastIncidentStory() {
  const t = useT();
  const resolved = useQuery({
    queryKey: keys.incidents({ status: ["RESOLVED"], sort: "resolved", limit: 3 }),
    queryFn: () => incidents.search({ status: ["RESOLVED"], sort: "resolved", limit: 3 }),
  });
  const items = Array.isArray(resolved.data?.items) ? resolved.data.items : [];
  const last = items[0];
  const timeline = useQuery({
    queryKey: keys.timeline(last?.id ?? "none"),
    queryFn: () => incidents.timeline(last!.id),
    enabled: !!last,
  });
  if (!last) return null;
  const events = Array.isArray(timeline.data) ? timeline.data : [];
  const steps = storySteps(last, events, t);
  const total = secondsBetween(last.created_at, last.resolved_at);
  const fixed = milestones(last, events).fixed;
  const fix = fixed ? last.suggested_remediation?.actions[0] : undefined;
  return (
    <section className="flex flex-col gap-5">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
        <div className="space-y-1.5">
          <h2 className="font-display text-[30px] font-semibold leading-tight tracking-[-0.025em]">{t("home.story.title")}</h2>
          <p className="text-[15px] text-muted">{fixed ? t("home.story.subtitle") : t("home.story.subtitleOther")}</p>
        </div>
        <Link to="/incidents" className="inline-flex min-h-11 items-center gap-2 text-sm text-muted hover:text-fg">
          {t("home.story.all")}
          <ArrowRight className="size-4" aria-hidden />
        </Link>
      </div>

      <article className="flex flex-col gap-10 rounded-[22px] border border-border bg-surface-1 p-6 sm:p-10">
        <div className="flex flex-wrap items-start justify-between gap-x-10 gap-y-5">
          <div className="flex min-w-0 flex-[1_1_420px] flex-col gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="mr-1 font-mono text-[13px] text-muted">{last.key}</span>
              <SeverityBadge severity={last.severity} />
              <Badge tone="ok">
                <Check className="size-3" aria-hidden />
                {t("status.resolved")}
              </Badge>
            </div>
            <h3 className="font-display text-[clamp(1.5rem,2.4vw,2rem)] font-semibold leading-tight tracking-[-0.02em] text-balance">{incidentTitle(last.title, t)}</h3>
            <p className="text-[15px] text-muted">{last.affected_services.join(", ")}</p>
          </div>
          {total !== null && (
            <div className="flex flex-col items-start gap-1.5 sm:items-end">
              <BigValue text={formatSpan(total)} className="text-[56px] text-ok" />
              <span className="text-[13px] text-muted">{fixed ? t("home.story.total") : t("home.story.totalResolved")}</span>
            </div>
          )}
        </div>

        {timeline.isPending ? (
          <Skeleton className="h-20" />
        ) : (
          <ol className="flex flex-col gap-7 lg:flex-row lg:gap-0">
            {steps.map((step, i) => {
              const next = steps[i + 1];
              const final = step.key === "resolved";
              return (
                <li key={step.key} className="flex min-w-0 flex-col gap-3.5 lg:flex-1">
                  <div className="flex h-7 items-center">
                    {final ? (
                      <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-ok text-primary-fg">
                        <Check className="size-4" strokeWidth={3} aria-hidden />
                      </span>
                    ) : (
                      <span className={cn("size-3.5 shrink-0 rounded-full ring-[5px] ring-current/15", step.dot, step.dot.replace("bg-", "text-"))} />
                    )}
                    {next && (
                      <>
                        <span className={cn("ml-2.5 h-0.5 flex-1", step.rail)} />
                        <span className="px-2.5 font-mono text-xs text-fg">{formatSpan(secondsBetween(step.at, next.at))}</span>
                      </>
                    )}
                  </div>
                  <div className="flex flex-col gap-1 pr-5">
                    <span className="font-mono text-xs text-muted">{formatTime(step.at)}</span>
                    <span className="text-base font-semibold">{step.label}</span>
                    {step.detail && <span className="truncate text-[13px] text-muted">{step.detail}</span>}
                  </div>
                </li>
              );
            })}
          </ol>
        )}

        <div className="flex flex-wrap items-center justify-between gap-4 border-t border-border pt-6">
          <p className="max-w-2xl text-sm text-muted">
            {fix ? (
              <>
                {t("home.story.fix")} <span className="text-fg">{actionSentence(fix.action, fix.parameters, t)}</span>
              </>
            ) : (
              last.resolution_summary && resolutionText(last.resolution_summary, t)
            )}
          </p>
          <div className="flex flex-wrap gap-2.5">
            <Link to={`/incidents/${last.id}?tab=report`} className="inline-flex h-11 items-center gap-2 rounded-xl border border-border-strong px-4 text-sm font-medium text-fg hover:bg-surface-2">
              <FileText className="size-4" aria-hidden />
              {t("next.resolved.action")}
            </Link>
            <Link to={`/incidents/${last.id}`} className="inline-flex h-11 items-center gap-2 rounded-xl bg-primary px-4 text-sm font-semibold text-primary-fg hover:opacity-90">
              {t("home.story.open")}
              <ArrowRight className="size-4" aria-hidden />
            </Link>
          </div>
        </div>
      </article>

      {items.slice(1).map((i) => (
        <Link
          key={i.id}
          to={`/incidents/${i.id}`}
          className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-2xl border border-border bg-surface-1/60 px-6 py-4 hover:border-border-strong"
        >
          <span className="font-mono text-[13px] text-muted">{i.key}</span>
          <span className="min-w-0 flex-[1_1_280px] font-medium">{incidentTitle(i.title, t)}</span>
          <Badge tone="ok">{t("status.resolved")}</Badge>
          <span className="font-mono text-[13px] text-muted">{i.resolved_at ? timeAgo(i.resolved_at) : "–"}</span>
        </Link>
      ))}
    </section>
  );
}

// -- recent activity, for whoever wants every line --------------------------------------------------------
const ACTIVITY_TONE: Record<string, "bad" | "ok" | "warn" | "info" | "neutral"> = {
  "incident.created": "bad",
  "incident.escalated": "bad",
  "incident.failed": "bad",
  "incident.resolved": "ok",
  "approval.requested": "warn",
  "approval.decided": "info",
  "remediation.executed": "ok",
  "remediation.failed": "bad",
};

function RecentActivity() {
  const { t, language } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const feed = useQuery({ queryKey: ["notifications", "feed"], queryFn: () => notificationsApi.inbox({ limit: 8 }) });
  useChannel("notifications", () => void queryClient.invalidateQueries({ queryKey: ["notifications", "feed"] }));
  return (
    <Card className="overflow-hidden">
      <CardHeader title={t("home.activity.title")} />
      <QueryView query={feed} skeleton={<div className="space-y-2 p-4"><Skeleton className="h-5" /><Skeleton className="h-5" /></div>}>
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState title={t("home.activity.empty")} description={t("home.activity.emptyHint")} />
          ) : (
            <ol>
              {page.items.map((n: Notification) => (
                <li key={n.id} className="border-b border-border last:border-b-0">
                  <button
                    className="flex w-full items-baseline gap-3 px-5 py-2.5 text-left text-[13px] hover:bg-surface-2/60 disabled:cursor-default disabled:hover:bg-transparent"
                    disabled={!n.incident_id}
                    onClick={() => n.incident_id && navigate(`/incidents/${n.incident_id}`)}
                  >
                    <span className="w-14 shrink-0 font-mono text-xs text-muted" title={timeAgo(n.created_at)}>{formatTime(n.created_at).slice(0, 5)}</span>
                    <Dot tone={ACTIVITY_TONE[n.type] ?? "neutral"} className="translate-y-[-1px]" />
                    <span className="min-w-0 flex-1 truncate">
                      <span className="text-fg">{notificationText(n, t, language).title}</span>
                      <span className="text-muted"> · {notificationText(n, t, language).body}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ol>
          )
        }
      </QueryView>
    </Card>
  );
}

// -- charts for engineers, collapsed by default -------------------------------------------------------
function Metrics({ demoServices }: { demoServices: string[] }) {
  const t = useT();
  const navigate = useNavigate();
  const summary = useQuery({ queryKey: keys.summary, queryFn: services.summary, refetchInterval: 30_000 });
  const usage = useQuery({ queryKey: keys.usage(7), queryFn: () => agent.usage(7) });
  const logStats = useQuery({ queryKey: keys.logStats, queryFn: () => logs.stats(60), refetchInterval: 30_000 });
  const topology = useQuery({ queryKey: keys.topology, queryFn: services.topology, refetchInterval: 30_000 });
  const errorSeries = useQueries({
    queries: demoServices.map((name) => ({
      queryKey: keys.series(name, "error_rate", 60),
      queryFn: () => services.series(name, "error_rate", 60, 60),
      refetchInterval: 30_000,
    })),
  });
  const s = summary.data;
  const levelRows = (logStats.data?.series ?? []).map((row) => ({ minute: formatTime(row.minute).slice(0, 5), ...row.counts }));
  const numbers = [
    { label: t("kpi.errorRate"), value: formatPercent(s?.error_rate) },
    { label: t("kpi.latency"), value: s?.avg_latency_p95_ms != null ? `${formatNumber(s.avg_latency_p95_ms)} ms` : "–" },
    { label: t("kpi.requests"), value: s ? `${formatNumber(s.request_rate, 1)}/s` : "–" },
    { label: usage.data?.estimated ? t("kpi.tokens.estimated") : t("kpi.tokens"), value: formatCompact(usage.data?.total_tokens) },
  ];
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-[13px] lg:grid-cols-4">
        {numbers.map((n) => (
          <div key={n.label} className="flex items-baseline justify-between gap-3 border-b border-border pb-2">
            <dt className="text-muted">{n.label}</dt>
            <dd className="font-mono font-medium tabular-nums">{n.value}</dd>
          </div>
        ))}
      </dl>
      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader title={t("chart.errorRate.title")} description={t("chart.errorRate.description")} />
          <div className="p-3">
            {errorSeries.some((q) => q.isPending) ? (
              <Skeleton className="h-52 w-full" />
            ) : (
              <TimeSeriesChart
                format={(v) => formatPercent(v, 0)}
                series={errorSeries.flatMap((q) => (q.data ? [{ key: q.data.service, label: q.data.service, points: q.data.points }] : []))}
              />
            )}
          </div>
        </Card>
        <Card>
          <CardHeader title={t("chart.logVolume.title")} description={t("chart.logVolume.description")} />
          <div className="p-3">
            {logStats.error ? (
              <ErrorState error={logStats.error} />
            ) : logStats.isPending ? (
              <Skeleton className="h-52 w-full" />
            ) : (
              <StackedBars xKey="minute" data={levelRows} keys={["INFO", "WARNING", "ERROR", "CRITICAL"].map((l) => ({ key: l, label: l, color: LEVEL_COLORS[l] }))} />
            )}
          </div>
        </Card>
        <Card>
          <CardHeader title={t("chart.tokens.title")} description={t("chart.tokens.description")} />
          <div className="p-3">
            <QueryView query={usage} skeleton={<Skeleton className="h-52" />}>
              {(u) => (
                <StackedBars
                  xKey="date"
                  data={u.per_day.map((d) => ({ date: d.date.slice(5), prompt: d.prompt_tokens, completion: d.completion_tokens }))}
                  keys={[{ key: "prompt", label: t("chart.tokens.prompt") }, { key: "completion", label: t("chart.tokens.completion") }]}
                />
              )}
            </QueryView>
          </div>
        </Card>
        <Card>
          <CardHeader title={t("chart.dependencies.title")} description={t("chart.dependencies.description")} />
          <div className="p-3">
            <QueryView query={topology} skeleton={<Skeleton className="h-48" />}>
              {(topo) => <DependencyGraph topology={topo} onSelect={(id) => navigate(`/services?service=${id}`)} />}
            </QueryView>
          </div>
        </Card>
      </div>
    </div>
  );
}

export default function OverviewPage() {
  const t = useT();
  useLiveInvalidate(["incidents", "services", "metrics", "agent", "approvals"], [
    keys.incidentStats,
    ["incidents", "list"],
    ["incidents", "timeline"],
    keys.services,
    keys.summary,
    ["agent", "usage"],
    ["approvals"],
  ]);
  const active = useQuery({
    queryKey: keys.incidents({ active: true, limit: 10 }),
    queryFn: () => incidents.search({ active: true, limit: 10 }),
  });
  const pending = useQuery({
    queryKey: keys.approvals({ status: "pending", limit: 10 }),
    queryFn: () => approvals.list({ status: "pending", limit: 10 }),
  });
  const lastResolved = useQuery({
    queryKey: keys.incidents({ status: ["RESOLVED"], sort: "resolved", limit: 3 }),
    queryFn: () => incidents.search({ status: ["RESOLVED"], sort: "resolved", limit: 3 }),
  });
  const serviceList = useQuery({ queryKey: keys.services, queryFn: services.list, refetchInterval: 30_000 });
  const list = Array.isArray(serviceList.data) ? serviceList.data : undefined;
  const activeItems = Array.isArray(active.data?.items) ? active.data.items : undefined;
  const primary = activeItems ? primaryIncident(activeItems) : undefined;
  const timeline = useQuery({
    queryKey: keys.timeline(primary?.id ?? "none"),
    queryFn: () => incidents.timeline(primary!.id),
    enabled: !!primary,
  });
  const pendingItems = Array.isArray(pending.data?.items) ? pending.data.items : [];
  const pendingCount = pending.data?.total ?? 0;
  const approval = primary ? pendingItems.find((a) => a.incident_id === primary.id && a.status === "pending") : undefined;
  // Between "approve" and the start of the fix the incident still awaits approval, but nobody has to act any more.
  const primaryApprovals = useQuery({
    queryKey: keys.approvals({ incident_id: primary?.id }),
    queryFn: () => approvals.list({ incident_id: primary!.id, limit: 50 }),
    enabled: !!primary && primary.status === "AWAITING_APPROVAL" && !approval,
  });
  const fixApproved = (primaryApprovals.data?.items ?? []).some((a) => a.status === "approved" || a.status === "executing");
  const demoServices = (list ?? []).filter((s) => s.kind === "demo").map((s) => s.name);
  const events = Array.isArray(timeline.data) ? timeline.data : undefined;

  return (
    <div className="flex flex-col gap-12">
      {serviceList.error || active.error ? (
        <ErrorState error={serviceList.error ?? active.error} onRetry={() => void (serviceList.error ? serviceList.refetch() : active.refetch())} />
      ) : !list || !activeItems || (primary && pending.isPending) ? (
        <div className="grid gap-12 py-8 lg:grid-cols-2">
          <div className="space-y-6">
            <Skeleton className="h-4 w-48" />
            <Skeleton className="h-28 w-4/5" />
            <Skeleton className="h-6 w-3/5" />
            <Skeleton className="h-24" />
          </div>
          <Skeleton className="h-[420px]" />
        </div>
      ) : primary ? (
        <IncidentHero incident={primary} approval={approval} fixApproved={fixApproved} list={list} events={events} />
      ) : (
        <CalmHero list={list} open={active.data?.total} pending={pendingCount} lastResolved={lastResolved.data?.items?.[0]} />
      )}

      {primary && list ? (
        <div className="flex flex-wrap items-start gap-6">
          <IncidentTrace incident={primary} events={events} waiting={!!approval} />
          <Impact incident={primary} list={list} />
          <OtherIncidents items={(activeItems ?? []).filter((i) => i.id !== primary.id)} />
        </div>
      ) : (
        <LastIncidentStory />
      )}

      <Collapsible title={t("home.technical.title")} hint={t("home.technical.hint")} lazy>
        <div className="space-y-4">
          <RecentActivity />
          <Metrics demoServices={demoServices} />
        </div>
      </Collapsible>
    </div>
  );
}

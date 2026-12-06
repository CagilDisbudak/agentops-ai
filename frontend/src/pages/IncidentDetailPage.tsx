import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Bot, Check, CheckCircle2, ChevronDown, ChevronRight, FileDown, FileText, Languages, Loader2, MessageSquare, ShieldAlert, ShieldCheck } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { agent, approvals, incidents, keys, reports } from "@/api/endpoints";
import type { Approval, Incident, IncidentStatus, RemediationPlan, RootCauseAnalysis, TimelineEvent } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { ApprovalCard } from "@/components/ApprovalCard";
import { IncidentStatusBadge, RunStatusBadge, SeverityBadge } from "@/components/badges";
import {
  Badge,
  Band,
  BigValue,
  Button,
  Callout,
  Card,
  CardHeader,
  ConfidenceRing,
  Dialog,
  EmptyState,
  ErrorState,
  Field,
  InfoTip,
  InlineError,
  KeyValue,
  QueryView,
  Section,
  Select,
  Skeleton,
  Spinner,
  StatusText,
  Stepper,
  Tabs,
  Textarea,
} from "@/components/ui";
import { useLiveInvalidate } from "@/hooks/useLive";
import { type MessageKey, useI18n, useT } from "@/i18n";
import { cn } from "@/lib/cn";
import { formatDateTime, formatDuration, formatPercentWhole, formatSpan, formatTime, timeAgo } from "@/lib/format";
import { localizeAnalysis, localizePlan } from "@/lib/localize";
import { TRANSITIONS } from "@/lib/incidents";
import { type ReportFacts, reportText } from "@/lib/report";
import { actionSentence, actorName, confidenceWords, evidenceCard, evidenceText, eventText, groupEvidence, incidentDescription, incidentSteps, incidentTitle, nextStep, resolutionText, riskWords, ruleName, stageIndex, STATUS_KEYS } from "@/lib/narrative";
import { P } from "@/lib/permissions";
import { groupPhases, milestones, type Phase, type PhaseGroup, secondsBetween, SIGNAL_EVENTS } from "@/lib/story";

type Tab = "timeline" | "evidence" | "approvals" | "report" | "runs";
const TABS: Tab[] = ["timeline", "evidence", "approvals", "report", "runs"];

// -- the AI analysis ---------------------------------------------------------------------------------------
/** Says whether the AI text is a translation and switches between it and the English original. */
function TranslationSwitch({ available, original, onToggle }: { available: boolean; original: boolean; onToggle: () => void }) {
  const t = useT();
  if (!available) {
    return (
      <span className="flex items-center gap-1.5 text-xs text-muted">
        <Bot className="size-3.5" aria-hidden />
        {t("incident.aiCaption")}
      </span>
    );
  }
  return (
    <span className="flex items-center gap-1.5 text-xs text-muted">
      <Languages className="size-3.5" aria-hidden />
      {original ? t("ai.original") : t("ai.translated")}
      <span aria-hidden>·</span>
      <button type="button" className="text-fg underline-offset-2 hover:underline" onClick={onToggle}>
        {original ? t("ai.showTranslation") : t("ai.showOriginal")}
      </button>
    </span>
  );
}

function Analysis({ incident, language, onInvestigate, investigating, translationSwitch }: {
  incident: Incident;
  language: string;
  onInvestigate?: () => void;
  investigating: boolean;
  translationSwitch: ReactNode;
}) {
  const t = useT();
  const analysis = incident.ai_analysis ? localizeAnalysis(incident.ai_analysis, language).value : null;
  if (!analysis) {
    return (
      <Card>
        <CardHeader title={t("incident.analysis.title")} />
        <div className="space-y-4 p-4">
          <Section title={t("incident.whatHappened")}>
            <p>{incident.description ? incidentDescription(incident.description, t) : incidentTitle(incident.title, t)}</p>
          </Section>
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-md bg-surface-0 px-3 py-2.5">
            <p className="flex items-center gap-2 text-[13px] text-muted">
              {incident.status === "INVESTIGATING" ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Bot className="size-4" aria-hidden />}
              {incident.status === "INVESTIGATING" ? t("incident.noAnalysis.running") : t("incident.noAnalysis.title")}
            </p>
            {onInvestigate && incident.status !== "INVESTIGATING" && (
              <Button icon={<Bot />} loading={investigating} onClick={onInvestigate}>
                {t("incident.investigate")}
              </Button>
            )}
          </div>
        </div>
      </Card>
    );
  }
  const words = confidenceWords(analysis.confidence, t);
  const percent = Math.round(analysis.confidence * 100);
  const grouped = groupEvidence(analysis.evidence);
  const topEvidence = grouped.slice(0, 6);
  const hiddenEvidence = grouped.slice(6).reduce((n, g) => n + g.count, 0);
  return (
    <Card className="flex flex-col gap-8 p-5 sm:p-8">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <h2 className="flex items-center gap-2.5 font-display text-[22px] font-semibold tracking-tight">
          <span className="flex size-7 items-center justify-center rounded-lg bg-ai/15 text-ai">
            <Bot className="size-4" aria-hidden />
          </span>
          {t("incident.analysis.title")}
        </h2>
        {translationSwitch}
      </div>
      {analysis.prompt_injection_detected && (
        <p className="flex items-start gap-2 rounded-xl border border-warn/30 bg-warn/5 px-3.5 py-2.5 text-[13px]">
          <ShieldAlert className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
          <span>{t("incident.injection")}</span>
        </p>
      )}
      <Section title={t("incident.whatHappened")}>
        <p className="text-lg leading-relaxed text-pretty">{analysis.summary}</p>
      </Section>
      <section className="flex flex-wrap items-center gap-x-7 gap-y-4 rounded-[18px] border border-ai/30 bg-ai/[0.06] p-5 sm:p-6">
        <ConfidenceRing value={analysis.confidence} label={formatPercentWhole(percent)} description={t("incident.confidence", { n: percent })} size={88} />
        <div className="flex min-w-0 flex-[1_1_280px] flex-col gap-1.5">
          <h3 className="flex items-center gap-1.5 font-mono text-[11px] font-medium uppercase tracking-[0.14em] text-ai">
            {t("incident.likelyCause")}
            <InfoTip text={t("incident.likelyCause.tip")} />
          </h3>
          <p className="font-display text-2xl font-semibold leading-tight tracking-tight">{analysis.primary_hypothesis.title}</p>
          {analysis.primary_hypothesis.description !== analysis.summary && (
            <p className="text-sm text-muted">{analysis.primary_hypothesis.description}</p>
          )}
          <p className="flex flex-wrap items-center gap-x-1.5 text-[13px] tabular-nums">
            <span>{t("incident.confidence", { n: percent })}</span> · <span className="text-muted">{words.label}</span>
            <InfoTip text={t("incident.confidence.tip")} />
          </p>
        </div>
      </section>
      {topEvidence.length > 0 && (
        <Section title={t("incident.why")} tip={t("incident.why.tip")}>
          <ul className="mt-1 grid gap-3 sm:grid-cols-2">
            {topEvidence.map(({ item, count }, index) => {
              const card = evidenceCard(item.evidence_id, item.relevance, t);
              return (
                <li key={index} className="flex flex-col gap-2 rounded-[14px] border border-border bg-surface-0 p-4">
                  <span className="flex items-center justify-between gap-2">
                    <span className={cn("text-xs font-medium", evidenceColor(item.evidence_id))}>{card.kind}</span>
                    {count > 1 && <span className="font-mono text-xs tabular-nums text-muted">×{count}</span>}
                  </span>
                  <span className="text-sm leading-relaxed">{card.text}</span>
                </li>
              );
            })}
          </ul>
          {hiddenEvidence > 0 && <p className="mt-2 text-xs text-muted">{t("incident.moreEvidence", { n: hiddenEvidence })}</p>}
        </Section>
      )}
      {analysis.alternative_hypotheses.length > 0 && (
        <details className="group text-[13px]">
          <summary className="flex min-h-11 cursor-pointer list-none items-center gap-1.5 text-sm text-muted hover:text-fg [&::-webkit-details-marker]:hidden">
            <ChevronRight className="size-4 transition-transform group-open:rotate-90" aria-hidden />
            {t("incident.alternatives", { n: analysis.alternative_hypotheses.length })}
          </summary>
          <ul className="mt-2 space-y-3">
            {analysis.alternative_hypotheses.map((h) => (
              <li key={h.title} className="rounded-xl border border-border px-4 py-3">
                <span className="font-medium">{h.title}</span>
                {h.likelihood !== undefined && <span className="ml-2 font-mono text-xs text-muted">{t("incident.likelihood", { n: Math.round(h.likelihood * 100) })}</span>}
                <p className="mt-0.5 text-muted">{h.description}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </Card>
  );
}

/** Colour of an evidence label: problems red, measurements blue, knowledge (runbooks, past incidents) violet. */
function evidenceColor(evidenceId: string): string {
  if (evidenceId.startsWith("log:") || evidenceId.startsWith("incident_evidence:")) return "text-bad";
  if (evidenceId.startsWith("metric:")) return "text-info";
  if (evidenceId.startsWith("status:")) return "text-warn";
  return "text-ai";
}

// -- right column ------------------------------------------------------------------------------------------
/** The AI's proposal; once a fix has run it is shown as the fix that was applied, and on an incident closed without
 *  running it the proposal is marked as not applied. */
function ProposedFix({ plan: original, resolved, applied, language }: { plan: RemediationPlan | null; resolved: boolean; applied: boolean; language: string }) {
  const t = useT();
  const plan = original ? localizePlan(original, language).value : null;
  return (
    <Card>
      <CardHeader
        title={applied ? t("incident.fix.appliedTitle") : t("incident.fix.title")}
        actions={applied && plan && plan.actions.length > 0 && (
          <Badge tone="ok">
            <Check className="size-3" aria-hidden />
            {t("incident.fix.success")}
          </Badge>
        )}
      />
      <div className="p-5">
        {!plan || plan.actions.length === 0 ? (
          <p className="text-[13px] text-muted">{t("incident.fix.none")}</p>
        ) : (
          <ul className="space-y-4">
            {plan.actions.map((a, i) => {
              const risk = a.risk_level ? riskWords(a.risk_level, t) : null;
              return (
                <li key={i} className="space-y-2 text-[13px]">
                  <p className="text-base font-semibold leading-snug">{actionSentence(a.action, a.parameters, t)}</p>
                  <p className="text-muted">{a.rationale}</p>
                  <p>
                    <span className="text-muted">{applied ? t("incident.fix.impactDone") : t("incident.fix.impact")}</span> {a.expected_impact}
                  </p>
                  {risk && <StatusText tone={risk.tone} title={risk.explanation}>{risk.label}</StatusText>}
                </li>
              );
            })}
          </ul>
        )}
        {resolved && !applied && plan && plan.actions.length > 0 && (
          <p className="mt-4 border-t border-border pt-3 text-xs text-muted">{t("incident.fix.notApplied")}</p>
        )}
        {!resolved && (
          <p className="mt-4 flex items-start gap-1.5 border-t border-border pt-3 text-xs text-muted">
            <ShieldCheck className="mt-px size-3.5 shrink-0" aria-hidden />
            {t("incident.fix.safety")}
          </p>
        )}
      </div>
    </Card>
  );
}

function NextSteps({ analysis: original, language }: { analysis: RootCauseAnalysis | null; language: string }) {
  const t = useT();
  const analysis = original ? localizeAnalysis(original, language).value : null;
  if (!analysis || analysis.recommended_next_steps.length === 0) return null;
  return (
    <Card>
      <CardHeader title={t("incident.nextSteps")} />
      <ol className="space-y-3 p-5">
        {analysis.recommended_next_steps.map((step, i) => (
          <li key={step} className="flex items-start gap-3 text-[13px] leading-relaxed">
            <span className="flex size-6 shrink-0 items-center justify-center rounded-md bg-surface-2 font-mono text-xs text-muted">{i + 1}</span>
            <span className="pt-0.5">{step}</span>
          </li>
        ))}
      </ol>
    </Card>
  );
}

function Details({ incident }: { incident: Incident }) {
  const t = useT();
  return (
    <Card>
      <CardHeader title={t("incident.details")} />
      <div className="p-5">
        <KeyValue
          items={[
            [t("incident.facts.detectedBy"), incident.rule_id ? ruleName(incident.rule_id, t) : t("incident.facts.manual", { by: incident.created_by ?? "?" })],
            [t("incident.facts.created"), formatDateTime(incident.created_at)],
            [t("incident.facts.signals"), t("incident.facts.signalsValue", { n: incident.occurrence_count, when: timeAgo(incident.last_occurrence_at) })],
            [t("incident.facts.services"), incident.affected_services.join(", ") || "–"],
          ]}
        />
      </div>
    </Card>
  );
}

/**
 * The answer to "what fixed it?" at the top of a resolved incident: the problem the AI found, the action that ran
 * (who approved it, when, with what result) or the person's own resolution, and the verified result.
 */
function SolutionCard({ incident, approvals, language, onReport }: { incident: Incident; approvals: Approval[]; language: string; onReport: () => void }) {
  const t = useT();
  const analysis = incident.ai_analysis ? localizeAnalysis(incident.ai_analysis, language).value : null;
  const ran = approvals.filter((a) => a.status === "executed" || a.status === "failed");
  const verified = /Recovery verified: (.+) healthy\.$/.exec(incident.resolution_summary ?? "")?.[1];
  const took = secondsBetween(incident.created_at, incident.resolved_at);
  const rows: { label: string; main: string; detail?: string; tone: string }[] = [
    {
      label: t("solution.problem"),
      main: analysis ? withoutPeriod(analysis.primary_hypothesis.title) : incidentTitle(incident.title, t),
      detail: analysis ? t("incident.confidence", { n: Math.round(analysis.confidence * 100) }) : undefined,
      tone: "bg-ai",
    },
    ...(ran.length > 0
      ? ran.map((a) => ({
          label: t("solution.done"),
          main: actionSentence(a.action, a.parameters, t),
          detail: t("solution.approvedRun", {
            who: actorName(a.decided_by ?? "?", t),
            at: a.executed_at ? formatTime(a.executed_at) : "–",
            result: a.status === "executed" ? t("solution.succeeded") : t("solution.failed", { error: String(a.execution_result?.error ?? "–") }),
          }),
          tone: a.status === "executed" ? "bg-ok" : "bg-bad",
        }))
      : [{ label: t("solution.done"), main: t("solution.manual"), detail: incident.resolution_summary ? resolutionText(incident.resolution_summary, t) : undefined, tone: "bg-warn" }]),
    {
      label: t("solution.result"),
      main: verified ? t("solution.verified", { services: verified }) : t("solution.closed"),
      detail: took !== null ? t("solution.took", { duration: formatSpan(took) }) : undefined,
      tone: "bg-ok",
    },
  ];
  return (
    <section className="mb-6 rounded-[18px] border border-ok/30 bg-ok/[0.05] p-5 sm:p-6" aria-labelledby="solution-title">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h2 id="solution-title" className="flex items-center gap-2 font-display text-xl font-semibold tracking-tight">
          <CheckCircle2 className="size-5 text-ok" aria-hidden />
          {t("solution.title")}
        </h2>
        <Button icon={<FileText />} onClick={onReport}>{t("next.resolved.action")}</Button>
      </div>
      <ol className="flex flex-col gap-4">
        {rows.map((row, i) => (
          <li key={i} className="grid grid-cols-[22px_minmax(0,1fr)] gap-x-3 sm:grid-cols-[22px_150px_minmax(0,1fr)]">
            <span className={cn("mt-1 flex size-[22px] items-center justify-center rounded-full font-mono text-[11px] font-semibold text-primary-fg", row.tone)}>{i + 1}</span>
            <span className="pt-0.5 text-[13px] text-muted max-sm:col-start-2">{row.label}</span>
            <span className="min-w-0 max-sm:col-start-2">
              <span className="block text-base font-semibold leading-snug">{row.main}</span>
              {row.detail && <span className="mt-0.5 block text-[13px] text-muted">{row.detail}</span>}
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

const withoutPeriod = (text: string) => text.replace(/\.$/, "");

// -- tabs --------------------------------------------------------------------------------------------------
const PHASE_DOT: Record<Phase, string> = { detect: "bg-bad text-bad", investigate: "bg-ai text-ai", decide: "bg-warn text-warn", fix: "bg-ok text-ok", verify: "bg-ok text-ok" };

function EventLine({ event, quiet }: { event: TimelineEvent; quiet?: boolean }) {
  const { t, language } = useI18n();
  return (
    <p className={cn("flex gap-3 leading-relaxed", quiet ? "text-[13px] text-muted" : "text-[15px] text-fg")}>
      <span className="w-[4.5rem] shrink-0 pt-0.5 font-mono text-xs text-muted" title={formatDateTime(event.occurred_at)}>{formatTime(event.occurred_at)}</span>
      <span className="min-w-0">
        {eventText(event, t, language)}
        <span className="text-muted"> · {actorName(event.actor, t)}</span>
      </span>
    </p>
  );
}

/** One phase of the incident: its key events, with repeated detector signals folded away. */
function PhaseRow({ group }: { group: PhaseGroup }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const main = group.events.filter((e) => !SIGNAL_EVENTS.has(e.type));
  const signals = group.events.filter((e) => SIGNAL_EVENTS.has(e.type));
  const shownMain = main.length > 0 ? main : signals.slice(0, 1);
  const folded = main.length > 0 ? signals : signals.slice(1);
  const duration = secondsBetween(group.start, group.end);
  return (
    <li className="flex flex-wrap gap-x-8 gap-y-3 border-t border-border py-6 first:border-t-0 first:pt-0 last:pb-0">
      <div className="flex flex-[0_1_260px] items-start gap-3.5">
        <span className={cn("mt-1.5 size-3 shrink-0 rounded-full ring-[5px] ring-current/15", PHASE_DOT[group.phase])} aria-hidden />
        <span className="flex flex-col gap-0.5">
          <span className="text-base font-semibold">{t(`phase.${group.phase}` as MessageKey)}</span>
          <span className="font-mono text-xs text-muted">
            {formatTime(group.start)}
            {duration !== null && duration >= 1 && ` → ${formatTime(group.end)} · ${formatSpan(duration)}`}
          </span>
        </span>
      </div>
      <div className="flex min-w-0 flex-[999_1_420px] flex-col items-start gap-2">
        {shownMain.map((e) => (
          <EventLine key={e.id} event={e} quiet={SIGNAL_EVENTS.has(e.type)} />
        ))}
        {open && folded.map((e) => <EventLine key={e.id} event={e} quiet />)}
        {folded.length > 0 && (
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            className="mt-1 inline-flex min-h-9 items-center gap-2 rounded-full border border-dashed border-border-strong px-3 text-[13px] text-muted hover:border-fg/30 hover:text-fg"
          >
            <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} aria-hidden />
            {open ? t("phase.hideSignals") : folded.length === 1 ? t("phase.signals.one") : t("phase.signals", { n: folded.length })}
          </button>
        )}
      </div>
    </li>
  );
}

function TimelinePanel({ incident }: { incident: Incident }) {
  const { can } = useAuth();
  const t = useT();
  const queryClient = useQueryClient();
  const [comment, setComment] = useState("");
  const timeline = useQuery({ queryKey: keys.timeline(incident.id), queryFn: () => incidents.timeline(incident.id) });
  const add = useMutation({
    mutationFn: () => incidents.comment(incident.id, comment.trim()),
    onSuccess: () => {
      setComment("");
      void queryClient.invalidateQueries({ queryKey: keys.timeline(incident.id) });
    },
  });
  return (
    <Card className="overflow-hidden">
      <QueryView query={timeline}>
        {(events) =>
          events.length === 0 ? (
            <EmptyState title={t("incident.tab.timeline")} />
          ) : (
            <ol className="p-5 sm:p-8">
              {groupPhases(events).map((group) => (
                <PhaseRow key={`${group.phase}-${group.start}`} group={group} />
              ))}
            </ol>
          )
        }
      </QueryView>
      {can(P.incidentsWrite) && (
        <div className="space-y-2.5 border-t border-border bg-surface-0/60 p-5 sm:px-8">
          <Textarea aria-label={t("incident.comment")} placeholder={t("incident.comment.placeholder")} value={comment} onChange={(e) => setComment(e.target.value)} />
          <InlineError error={add.error} />
          <Button icon={<MessageSquare />} disabled={!comment.trim()} loading={add.isPending} onClick={() => add.mutate()}>
            {t("incident.comment")}
          </Button>
        </div>
      )}
    </Card>
  );
}

/** How the time from detection to verified recovery was spent, as one proportional bar. */
function DurationStrip({ incident, events, fallback }: { incident: Incident; events: TimelineEvent[]; fallback: ReactNode }) {
  const t = useT();
  const m = milestones(incident, events);
  const segments = [
    { key: "ai", label: t("strip.ai"), from: m.detected, to: m.cause?.occurred_at, bar: "bg-ai", swatch: "bg-ai" },
    { key: "decision", label: t("strip.decision"), from: m.requested?.occurred_at ?? m.cause?.occurred_at, to: m.decided?.occurred_at, bar: "bg-warn/85", swatch: "bg-warn" },
    { key: "fix", label: t("strip.fix"), from: m.decided?.occurred_at, to: m.executed?.occurred_at, bar: "bg-ok", swatch: "bg-ok" },
    { key: "verify", label: t("strip.verify"), from: m.executed?.occurred_at, to: m.resolved, bar: "ao-sweep bg-ok/55", swatch: "bg-ok/55" },
  ]
    .map((segment) => ({ ...segment, seconds: secondsBetween(segment.from, segment.to) }))
    .filter((segment): segment is typeof segment & { seconds: number } => segment.seconds !== null);
  // Without at least two measured steps (for example an incident resolved by hand) the stage stepper says more.
  if (!m.resolved || segments.length < 2) return <>{fallback}</>;
  return (
    <figure className="m-0 flex flex-col gap-3.5">
      <figcaption className="flex justify-between gap-3 font-mono text-xs text-muted">
        <span>{formatTime(m.detected)} · {t("strip.detected")}</span>
        <span>{formatTime(m.resolved)} · {m.fixed ? t("strip.verified") : t("status.resolved").toLocaleLowerCase()}</span>
      </figcaption>
      <div role="img" aria-label={segments.map((s) => `${s.label} ${formatSpan(s.seconds)}`).join(", ")} className="flex h-3.5 gap-1">
        {segments.map((s, i) => (
          <span
            key={s.key}
            className={cn("min-w-[18px] rounded-[3px]", s.bar, i === 0 && "rounded-l-full", i === segments.length - 1 && "rounded-r-full")}
            style={{ flex: `${Math.max(s.seconds, 0.5)} 1 0` }}
          />
        ))}
      </div>
      <div className="flex flex-wrap gap-x-8 gap-y-2">
        {segments.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-2 text-sm text-muted">
            <span className={cn("size-2.5 rounded-[3px]", s.swatch)} />
            {s.label}
            <b className="font-mono font-medium text-fg">{formatSpan(s.seconds)}</b>
          </span>
        ))}
      </div>
    </figure>
  );
}

function EvidencePanel({ incident }: { incident: Incident }) {
  const t = useT();
  const evidence = useQuery({ queryKey: keys.evidence(incident.id), queryFn: () => incidents.evidence(incident.id) });
  return (
    <Card>
      <QueryView query={evidence}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState title={t("incident.evidence.empty")} description={t("incident.evidence.emptyHint")} />
          ) : (
            <ul>
              {items.map((e) => (
                <li key={e.id} className="flex items-baseline gap-3 border-b border-border px-4 py-2 last:border-b-0">
                  <Badge className="w-14 shrink-0 justify-center">{e.kind}</Badge>
                  <div className="min-w-0 flex-1">
                    <p className="break-all font-mono text-xs">{evidenceText(e.summary, t)}</p>
                    <p className="mt-0.5 text-xs text-muted">{e.service} · {formatDateTime(e.observed_at)}{e.ref_id ? ` · #${e.ref_id}` : ""}</p>
                  </div>
                </li>
              ))}
            </ul>
          )
        }
      </QueryView>
    </Card>
  );
}

function ApprovalsPanel({ incident }: { incident: Incident }) {
  const t = useT();
  const list = useQuery({
    queryKey: keys.approvals({ incident_id: incident.id }),
    queryFn: () => approvals.list({ incident_id: incident.id, limit: 50 }),
  });
  return (
    <QueryView query={list}>
      {(page) =>
        page.items.length === 0 ? (
          <Card><EmptyState title={t("incident.approvals.empty")} description={t("incident.approvals.emptyHint")} /></Card>
        ) : (
          <div className="space-y-3">{page.items.map((a) => <ApprovalCard key={a.id} approval={a} showIncident={false} />)}</div>
        )
      }
    </QueryView>
  );
}

function ReportPanel({ incident }: { incident: Incident }) {
  const { can } = useAuth();
  const { t, language } = useI18n();
  const queryClient = useQueryClient();
  const report = useQuery({ queryKey: keys.report(incident.id), queryFn: () => reports.latest(incident.id), retry: false });
  const generate = useMutation({
    mutationFn: () => reports.generate(incident.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.report(incident.id) }),
  });
  // Downloads follow the UI language, like the report on screen.
  const exporting = useMutation({ mutationFn: (format: "md" | "pdf") => reports.export(incident.id, incident.key, format, language === "tr" ? "tr" : "en") });
  const missing = report.error && (report.error as { status?: number }).status === 404;
  const text = report.data ? reportText((report.data.structured ?? {}) as ReportFacts, incident, t, language) : null;
  return (
    <Card>
      <CardHeader
        title={report.data ? t("report.titleVersion", { n: report.data.version }) : t("report.title")}
        description={report.data ? t("report.generated", { by: actorName(report.data.generated_by, t), at: formatDateTime(report.data.generated_at) }) : t("report.factsOnly")}
        actions={
          <>
            {can(P.incidentsWrite) && (
              <Button size="sm" icon={<FileText />} loading={generate.isPending} onClick={() => generate.mutate()}>
                {report.data ? t("report.regenerate") : t("report.generate")}
              </Button>
            )}
            {report.data && (
              <>
                <Button size="sm" icon={<FileDown />} onClick={() => exporting.mutate("md")}>Markdown</Button>
                <Button size="sm" icon={<FileDown />} onClick={() => exporting.mutate("pdf")}>PDF</Button>
              </>
            )}
          </>
        }
      />
      <div className="p-4">
        <InlineError error={generate.error ?? exporting.error} />
        {report.isPending ? (
          <Spinner />
        ) : missing ? (
          <EmptyState title={t("report.empty")} description={t("report.emptyHint")} />
        ) : report.error ? (
          <ErrorState error={report.error} onRetry={() => report.refetch()} />
        ) : text && (
          <div className="space-y-4">
            <Section title={t("report.summary")}>
              <p>{text.summary}</p>
            </Section>
            <Section title={t("report.fix")}>
              <ul className="list-disc pl-5">
                {text.fix.map((step, i) => <li key={i}>{step}</li>)}
                {text.fix.length === 0 && <li className="text-muted">{t("report.noneRecorded")}</li>}
              </ul>
            </Section>
            <Section title={t("report.outcome")}>
              <p>{text.outcome}</p>
            </Section>
            <Section title={t("report.prevention")}>
              <ul className="list-disc pl-5">
                {text.prevention.map((r, i) => <li key={i}>{r}</li>)}
                {text.prevention.length === 0 && <li className="text-muted">{t("report.noneRecorded")}</li>}
              </ul>
            </Section>
            <details className="group text-[13px]">
              <summary className="flex cursor-pointer list-none items-center gap-1 text-muted hover:text-fg [&::-webkit-details-marker]:hidden">
                <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" aria-hidden />
                {t("report.fullMarkdown")}
              </summary>
              <pre className="mt-2 max-h-[32rem] overflow-auto whitespace-pre-wrap rounded-md bg-surface-0 p-3 font-mono text-xs">{report.data?.content_markdown}</pre>
            </details>
          </div>
        )}
      </div>
    </Card>
  );
}

function RunsPanel({ incident }: { incident: Incident }) {
  const t = useT();
  const runs = useQuery({ queryKey: keys.runs({ incident_id: incident.id }), queryFn: () => agent.runs({ incident_id: incident.id, limit: 20 }) });
  return (
    <Card>
      <QueryView query={runs}>
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState title={t("incident.runs.empty")} />
          ) : (
            <ul>
              {page.items.map((r) => (
                <li key={r.id} className="border-b border-border last:border-b-0">
                  <Link to={`/agent/${r.id}`} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2.5 text-[13px] hover:bg-surface-0">
                    <RunStatusBadge status={r.status} />
                    <span className="flex-1">{r.trigger === "auto" ? t("runs.automatic") : t("runs.manual", { by: r.triggered_by ?? "" })} · <span className="text-muted">{r.provider}/{r.model}</span></span>
                    <span className="text-xs text-muted">{t("runs.stats", { tools: r.tool_calls, tokens: r.total_tokens })} · {formatDuration(r.duration_seconds)}</span>
                    <span className="text-xs text-muted">{timeAgo(r.started_at)}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )
        }
      </QueryView>
    </Card>
  );
}

function StatusDialog({ incident, target, onClose }: { incident: Incident; target: IncidentStatus; onClose: () => void }) {
  const queryClient = useQueryClient();
  const t = useT();
  const [text, setText] = useState("");
  const resolving = target === "RESOLVED";
  const update = useMutation({
    mutationFn: () =>
      incidents.update(incident.id, { status: target, comment: text || undefined, resolution_summary: resolving ? text : undefined }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["incidents"] });
      void queryClient.invalidateQueries({ queryKey: ["approvals"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("incident.status.dialog", { status: t(STATUS_KEYS[target]) })}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={update.isPending} disabled={resolving && !text.trim()} onClick={() => update.mutate()}>{t("common.confirm")}</Button>
        </>
      }
    >
      <div className="space-y-3">
        {resolving && <p className="text-[13px] text-muted">{t("incident.status.resolveNote")}</p>}
        <Field label={resolving ? t("incident.status.summary") : t("common.commentOptional")}>
          {(id) => <Textarea id={id} value={text} onChange={(e) => setText(e.target.value)} />}
        </Field>
        <InlineError error={update.error} />
      </div>
    </Dialog>
  );
}

export default function IncidentDetailPage() {
  const { ref = "" } = useParams();
  const navigate = useNavigate();
  const { can } = useAuth();
  const { t, language } = useI18n();
  const [searchParams] = useSearchParams();
  const requestedTab = searchParams.get("tab") as Tab | null;
  const [tab, setTab] = useState<Tab>(requestedTab && TABS.includes(requestedTab) ? requestedTab : "timeline");
  const [target, setTarget] = useState<IncidentStatus | null>(null);
  const [showOriginal, setShowOriginal] = useState(false);
  useLiveInvalidate(["incidents", "approvals", "agent"], [
    keys.incident(ref),
    ["incidents", "timeline"],
    ["approvals"],
    ["agent", "runs"],
    ["reports"],
  ]);
  const incident = useQuery({ queryKey: keys.incident(ref), queryFn: () => incidents.get(ref) });
  const incidentId = incident.data?.id;
  // Same query as the approvals panel (shared cache): pending ones are shown as decisions, and an approved one
  // tells the page that the fix is about to run rather than handed back.
  const approvalList = useQuery({
    queryKey: keys.approvals({ incident_id: incidentId }),
    queryFn: () => approvals.list({ incident_id: incidentId, limit: 50 }),
    enabled: !!incidentId,
  });
  // Same query as the timeline tab (shared cache): it also tells the story of how the time was spent.
  const timeline = useQuery({
    queryKey: keys.timeline(incidentId ?? ref),
    queryFn: () => incidents.timeline(incidentId!),
    enabled: !!incidentId,
  });
  const investigate = useMutation({
    mutationFn: (id: string) => agent.start(id),
    onSuccess: (run) => navigate(`/agent/${run.id}`),
  });

  if (incident.isPending) return <Skeleton className="h-64" />;
  if (incident.error || !incident.data) return <ErrorState error={incident.error} onRetry={() => incident.refetch()} />;
  const i = incident.data;
  const transitions = TRANSITIONS[i.status];
  const incidentApprovals = approvalList.data?.items ?? [];
  const pendingApprovals = incidentApprovals.filter((a) => a.status === "pending");
  const step = nextStep(i, t, {
    canDecide: can(P.approvalsDecide),
    hasPendingApproval: pendingApprovals.length > 0,
    fixApproved: incidentApprovals.some((a) => a.status === "approved" || a.status === "executing"),
  });
  const canInvestigate = can(P.agentRun) && i.status !== "RESOLVED" && i.status !== "INVESTIGATING";
  const scrollTo = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
  const textLanguage = showOriginal ? "en" : language;
  const hasTranslation = !!i.ai_analysis && localizeAnalysis(i.ai_analysis, language).translated;
  const translationSwitch = (
    <TranslationSwitch available={hasTranslation} original={showOriginal} onToggle={() => setShowOriginal((v) => !v)} />
  );
  const stepIcon = step.tone === "ok" ? <CheckCircle2 /> : step.tone === "bad" ? <AlertTriangle /> : i.status === "INVESTIGATING" || i.status === "RESOLVING" ? <Loader2 className="animate-spin" /> : <Bot />;

  const resolvedIn = i.status === "RESOLVED" ? secondsBetween(i.created_at, i.resolved_at) : null;
  const events = Array.isArray(timeline.data) ? timeline.data : [];
  const fixApplied = incidentApprovals.some((a) => a.status === "executed");
  const stepper = (
    <div className="rounded-2xl border border-border bg-surface-1/80 px-5 py-4">
      <Stepper steps={incidentSteps(t)} current={stageIndex(i.status)} failed={i.status === "FAILED"} />
    </div>
  );

  return (
    <>
      <Band glow={i.status === "RESOLVED" ? "color-mix(in oklab, var(--color-ok) 9%, transparent)" : i.status === "AWAITING_APPROVAL" ? "color-mix(in oklab, var(--color-warn) 9%, transparent)" : "color-mix(in oklab, var(--color-bad) 10%, transparent)"} className="mb-8 lg:pb-12">
        <nav className="mb-6 flex items-center gap-1.5 text-[13px] text-muted" aria-label={t("incident.back")}>
          <Link to="/incidents" className="hover:text-fg">{t("nav.incidents")}</Link>
          <span aria-hidden className="text-muted/60">/</span>
          <span className="font-mono text-xs text-fg">{i.key}</span>
        </nav>
        <div className="flex flex-wrap items-end justify-between gap-x-12 gap-y-6">
          <div className="flex min-w-0 flex-[1_1_560px] flex-col gap-4">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[13px] text-muted">
              <SeverityBadge severity={i.severity} />
              <IncidentStatusBadge status={i.status} />
              <span className="font-mono text-xs">{i.affected_services.join(", ") || "–"}</span>
              <span title={formatDateTime(i.created_at)}>{t("incident.detected", { when: timeAgo(i.created_at) })}</span>
            </div>
            <h1 className="font-display text-[clamp(2rem,4vw,3.5rem)] font-semibold leading-[1.04] tracking-[-0.035em] text-balance">{incidentTitle(i.title, t)}</h1>
          </div>
          <div className="flex flex-col items-start gap-4 sm:items-end">
            {resolvedIn !== null && (
              <div className="flex flex-col items-start gap-1.5 sm:items-end">
                <BigValue text={formatSpan(resolvedIn)} className="text-[60px] text-ok" />
                <span className="text-[13px] text-muted">{fixApplied ? t("home.story.total") : t("home.story.totalResolved")}</span>
              </div>
            )}
            <div className="flex flex-wrap items-center gap-2">
              {canInvestigate && (
                <Button icon={<Bot />} loading={investigate.isPending} onClick={() => investigate.mutate(i.id)}>
                  {t("incident.investigate")}
                </Button>
              )}
              {can(P.incidentsWrite) && transitions.length > 0 && (
                <Select aria-label={t("incident.status.change")} className="w-auto" value="" onChange={(e) => e.target.value && setTarget(e.target.value as IncidentStatus)}>
                  <option value="">{t("incident.status.change")}</option>
                  {transitions.map((st) => <option key={st} value={st}>{t(STATUS_KEYS[st])}</option>)}
                </Select>
              )}
            </div>
          </div>
        </div>
        <div className="mt-9">
          {i.status === "RESOLVED" && events.length > 0 ? <DurationStrip incident={i} events={events} fallback={stepper} /> : stepper}
        </div>
      </Band>

      {/* A pending approval below already says what is needed, so the status line is shown only without one. */}
      {i.status === "RESOLVED" && (
        <SolutionCard incident={i} approvals={incidentApprovals} language={textLanguage} onReport={() => { setTab("report"); scrollTo("details"); }} />
      )}
      {pendingApprovals.length === 0 && i.status !== "RESOLVED" && (
        <Callout
          className="mb-6"
          tone={step.tone}
          icon={stepIcon}
          title={step.title}
          actions={
            step.action === "report" && (
              <Button icon={<FileText />} onClick={() => { setTab("report"); scrollTo("details"); }}>{t("next.resolved.action")}</Button>
            )
          }
        >
          {step.body}
        </Callout>
      )}
      <InlineError error={investigate.error} />

      {pendingApprovals.length > 0 && (
        <div id="decision" className="mb-6 scroll-mt-6 space-y-3">
          {pendingApprovals.map((a) => <ApprovalCard key={a.id} approval={a} showIncident={false} textLanguage={textLanguage} />)}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_360px]">
        <Analysis
          incident={i}
          language={textLanguage}
          translationSwitch={translationSwitch}
          onInvestigate={canInvestigate ? () => investigate.mutate(i.id) : undefined}
          investigating={investigate.isPending}
        />
        <div className="space-y-6">
          {/* Once a fix has run, the solution card at the top already says what was done. */}
          {pendingApprovals.length === 0 && !(i.status === "RESOLVED" && fixApplied) && <ProposedFix plan={i.suggested_remediation} resolved={i.status === "RESOLVED"} applied={fixApplied} language={textLanguage} />}
          <NextSteps analysis={i.ai_analysis} language={textLanguage} />
          <Details incident={i} />
        </div>
      </div>

      <div id="details" className="mt-10 scroll-mt-6 space-y-4">
        <Tabs<Tab>
          value={tab}
          onChange={setTab}
          items={[
            { value: "timeline", label: t("incident.tab.timeline") },
            { value: "evidence", label: t("incident.tab.evidence") },
            { value: "approvals", label: t("incident.tab.approvals") },
            { value: "report", label: t("incident.tab.report") },
            { value: "runs", label: t("incident.tab.runs") },
          ]}
        />
        {tab === "timeline" && <TimelinePanel incident={i} />}
        {tab === "evidence" && <EvidencePanel incident={i} />}
        {tab === "approvals" && <ApprovalsPanel incident={i} />}
        {tab === "report" && <ReportPanel incident={i} />}
        {tab === "runs" && <RunsPanel incident={i} />}
      </div>
      {target && <StatusDialog incident={i} target={target} onClose={() => setTarget(null)} />}
    </>
  );
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Bot, CheckCircle2, ChevronRight, FileDown, FileText, Languages, Loader2, MessageSquare, ShieldAlert, ShieldCheck } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { agent, approvals, incidents, keys, reports } from "@/api/endpoints";
import type { Incident, IncidentStatus, RemediationPlan, RootCauseAnalysis } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { ApprovalCard } from "@/components/ApprovalCard";
import { IncidentStatusBadge, RunStatusBadge, SeverityBadge } from "@/components/badges";
import {
  Badge,
  Button,
  Callout,
  Card,
  CardHeader,
  Dialog,
  Dot,
  EmptyState,
  ErrorState,
  Field,
  InfoTip,
  InlineError,
  KeyValue,
  Meter,
  QueryView,
  Section,
  Select,
  Skeleton,
  Spinner,
  StatusText,
  Stepper,
  Tabs,
  Textarea,
  type Tone,
} from "@/components/ui";
import { useLiveInvalidate } from "@/hooks/useLive";
import { useI18n, useT } from "@/i18n";
import { formatDateTime, formatDuration, formatTime, timeAgo } from "@/lib/format";
import { localizeAnalysis, localizePlan } from "@/lib/localize";
import { TRANSITIONS } from "@/lib/incidents";
import { actionSentence, confidenceWords, evidenceKind, groupEvidence, humanizeActions, incidentSteps, incidentTitle, nextStep, riskWords, ruleName, stageIndex, STATUS_KEYS } from "@/lib/narrative";
import { P } from "@/lib/permissions";

type Tab = "timeline" | "evidence" | "approvals" | "report" | "runs";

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
            <p>{incident.description || incidentTitle(incident.title, t)}</p>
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
  const grouped = groupEvidence(analysis.evidence);
  const topEvidence = grouped.slice(0, 5);
  const hiddenEvidence = grouped.slice(5).reduce((n, g) => n + g.count, 0);
  return (
    <Card>
      <CardHeader title={t("incident.analysis.title")} actions={translationSwitch} />
      <div className="space-y-5 p-4">
        {analysis.prompt_injection_detected && (
          <p className="flex items-start gap-2 rounded-md border border-warn/30 bg-warn/5 px-3 py-2 text-[13px]">
            <ShieldAlert className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
            <span>{t("incident.injection")}</span>
          </p>
        )}
        <Section title={t("incident.whatHappened")}>
          <p>{analysis.summary}</p>
        </Section>
        <Section title={t("incident.likelyCause")} tip={t("incident.likelyCause.tip")}>
          <p className="font-medium">{analysis.primary_hypothesis.title}</p>
          {analysis.primary_hypothesis.description !== analysis.summary && (
            <p className="mt-0.5 text-muted">{analysis.primary_hypothesis.description}</p>
          )}
          <div className="mt-2 flex items-center gap-3">
            <Meter value={analysis.confidence} tone={words.tone === "ok" ? "neutral" : words.tone} className="w-28" />
            <span className="text-[13px] tabular-nums">
              {t("incident.confidence", { n: Math.round(analysis.confidence * 100) })} · <span className="text-muted">{words.label}</span>
            </span>
            <InfoTip text={t("incident.confidence.tip")} />
          </div>
        </Section>
        {topEvidence.length > 0 && (
          <Section title={t("incident.why")} tip={t("incident.why.tip")}>
            <ul className="divide-y divide-border rounded-md border border-border">
              {topEvidence.map(({ item, count }) => (
                <li key={item.evidence_id} className="flex items-baseline gap-3 px-3 py-2 text-[13px]">
                  <Badge className="w-20 shrink-0 justify-center">{evidenceKind(item.evidence_id, t)}</Badge>
                  <span className="min-w-0 flex-1">{item.relevance}</span>
                  {count > 1 && <span className="shrink-0 text-xs tabular-nums text-muted">×{count}</span>}
                </li>
              ))}
            </ul>
            {hiddenEvidence > 0 && <p className="mt-1.5 text-xs text-muted">{t("incident.moreEvidence", { n: hiddenEvidence })}</p>}
          </Section>
        )}
        {analysis.alternative_hypotheses.length > 0 && (
          <details className="group text-[13px]">
            <summary className="flex cursor-pointer list-none items-center gap-1 text-muted hover:text-fg [&::-webkit-details-marker]:hidden">
              <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" aria-hidden />
              {t("incident.alternatives", { n: analysis.alternative_hypotheses.length })}
            </summary>
            <ul className="mt-2 space-y-2 border-l border-border pl-4">
              {analysis.alternative_hypotheses.map((h) => (
                <li key={h.title}>
                  <span className="font-medium">{h.title}</span>
                  {h.likelihood !== undefined && <span className="ml-2 text-muted">{t("incident.likelihood", { n: Math.round(h.likelihood * 100) })}</span>}
                  <p className="text-muted">{h.description}</p>
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </Card>
  );
}

// -- right column ------------------------------------------------------------------------------------------
function ProposedFix({ plan: original, resolved, language }: { plan: RemediationPlan | null; resolved: boolean; language: string }) {
  const t = useT();
  const plan = original ? localizePlan(original, language).value : null;
  return (
    <Card>
      <CardHeader title={resolved ? t("incident.fix.appliedTitle") : t("incident.fix.title")} />
      <div className="p-4">
        {!plan || plan.actions.length === 0 ? (
          <p className="text-[13px] text-muted">{t("incident.fix.none")}</p>
        ) : (
          <ul className="space-y-4">
            {plan.actions.map((a, i) => {
              const risk = a.risk_level ? riskWords(a.risk_level, t) : null;
              return (
                <li key={i} className="space-y-1.5 text-[13px]">
                  <p className="text-sm font-medium">{actionSentence(a.action, a.parameters, t)}</p>
                  <p className="text-muted">{a.rationale}</p>
                  <p>
                    <span className="text-muted">{t("incident.fix.impact")}</span> {a.expected_impact}
                  </p>
                  {risk && <StatusText tone={risk.tone} title={risk.explanation}>{risk.label}</StatusText>}
                </li>
              );
            })}
          </ul>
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
      <ol className="list-decimal space-y-1 py-3 pl-8 pr-4 text-[13px]">
        {analysis.recommended_next_steps.map((step) => <li key={step}>{step}</li>)}
      </ol>
    </Card>
  );
}

function Details({ incident }: { incident: Incident }) {
  const t = useT();
  return (
    <Card>
      <CardHeader title={t("incident.details")} />
      <div className="p-4">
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

// -- tabs --------------------------------------------------------------------------------------------------
const EVENT_TONE: Record<string, Tone> = {
  created: "bad",
  status_changed: "info",
  severity_changed: "warn",
  analysis_ready: "info",
  approval_requested: "warn",
  approval_approved: "ok",
  approval_rejected: "neutral",
  remediation_executed: "ok",
  remediation_failed: "bad",
  report_generated: "neutral",
  comment: "neutral",
};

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
    <Card>
      <QueryView query={timeline}>
        {(events) => (
          <ol>
            {events.map((e) => (
              <li key={e.id} className="flex items-baseline gap-3 border-b border-border px-4 py-2 text-[13px] last:border-b-0">
                <span className="w-16 shrink-0 font-mono text-xs text-muted" title={formatDateTime(e.occurred_at)}>{formatTime(e.occurred_at)}</span>
                <Dot tone={EVENT_TONE[e.type] ?? "neutral"} className="translate-y-[-1px]" />
                <span className="min-w-0 flex-1">
                  {e.message}
                  <span className="text-muted"> · {e.actor}</span>
                </span>
              </li>
            ))}
          </ol>
        )}
      </QueryView>
      {can(P.incidentsWrite) && (
        <div className="space-y-2 border-t border-border p-4">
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
                    <p className="break-all font-mono text-xs">{e.summary}</p>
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
  const t = useT();
  const queryClient = useQueryClient();
  const report = useQuery({ queryKey: keys.report(incident.id), queryFn: () => reports.latest(incident.id), retry: false });
  const generate = useMutation({
    mutationFn: () => reports.generate(incident.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.report(incident.id) }),
  });
  const exporting = useMutation({ mutationFn: (format: "md" | "pdf") => reports.export(incident.id, incident.key, format) });
  const missing = report.error && (report.error as { status?: number }).status === 404;
  const s = (report.data?.structured ?? {}) as Record<string, unknown>;
  return (
    <Card>
      <CardHeader
        title={report.data ? t("report.titleVersion", { n: report.data.version }) : t("report.title")}
        description={report.data ? t("report.generated", { by: report.data.generated_by, at: formatDateTime(report.data.generated_at) }) : t("report.factsOnly")}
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
        ) : (
          <div className="space-y-4">
            <Section title={t("report.summary")}>
              <p>{humanizeActions(String(s.executive_summary ?? ""), t)}</p>
            </Section>
            <Section title={t("report.outcome")}>
              <p>{humanizeActions(String(s.resolution_outcome ?? ""), t)}</p>
            </Section>
            <Section title={t("report.prevention")}>
              <ul className="list-disc pl-5">
                {((s.preventive_recommendations as string[] | undefined) ?? []).map((r) => <li key={r}>{r}</li>)}
                {!((s.preventive_recommendations as string[] | undefined) ?? []).length && <li className="text-muted">{t("report.noneRecorded")}</li>}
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
  const [tab, setTab] = useState<Tab>("timeline");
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

  return (
    <>
      <nav className="mb-2 flex items-center gap-1 text-[13px] text-muted" aria-label={t("incident.back")}>
        <Link to="/incidents" className="hover:text-fg">{t("nav.incidents")}</Link>
        <ChevronRight className="size-3.5" aria-hidden />
        <span className="font-mono text-xs text-fg">{i.key}</span>
      </nav>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold tracking-tight">{incidentTitle(i.title, t)}</h1>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-muted">
            <SeverityBadge severity={i.severity} />
            <IncidentStatusBadge status={i.status} />
            <span>{i.affected_services.join(", ") || "–"}</span>
            <span title={formatDateTime(i.created_at)}>{t("incident.detected", { when: timeAgo(i.created_at) })}</span>
          </div>
        </div>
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

      <div className="mb-4 rounded-lg border border-border bg-surface-1 px-4 py-3">
        <Stepper steps={incidentSteps(t)} current={stageIndex(i.status)} failed={i.status === "FAILED"} />
      </div>

      {/* A pending approval below already says what is needed, so the status line is shown only without one. */}
      {pendingApprovals.length === 0 && (
        <Callout
          className="mb-4"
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
        <div id="decision" className="mb-4 scroll-mt-6 space-y-3">
          {pendingApprovals.map((a) => <ApprovalCard key={a.id} approval={a} showIncident={false} textLanguage={textLanguage} />)}
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <Analysis
          incident={i}
          language={textLanguage}
          translationSwitch={translationSwitch}
          onInvestigate={canInvestigate ? () => investigate.mutate(i.id) : undefined}
          investigating={investigate.isPending}
        />
        <div className="space-y-4">
          {pendingApprovals.length === 0 && <ProposedFix plan={i.suggested_remediation} resolved={i.status === "RESOLVED"} language={textLanguage} />}
          <NextSteps analysis={i.ai_analysis} language={textLanguage} />
          <Details incident={i} />
        </div>
      </div>

      <div id="details" className="mt-6 scroll-mt-6 space-y-3">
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

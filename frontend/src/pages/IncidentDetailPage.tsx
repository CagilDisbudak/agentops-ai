import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, Bot, CheckCircle2, ChevronDown, FileDown, FileText, Hand, MessageSquare, ShieldAlert, ShieldCheck, Sparkles } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { agent, approvals, incidents, keys, reports } from "@/api/endpoints";
import type { Incident, IncidentStatus, RemediationPlan, RootCauseAnalysis } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { ApprovalCard } from "@/components/ApprovalCard";
import { RunStatusBadge, SeverityBadge } from "@/components/badges";
import {
  Badge,
  Button,
  Callout,
  Card,
  CardHeader,
  Collapsible,
  Dialog,
  EmptyState,
  ErrorState,
  Field,
  InfoTip,
  InlineError,
  KeyValue,
  QueryView,
  RadialGauge,
  Section,
  Select,
  Skeleton,
  Spinner,
  Stepper,
  Tabs,
  Textarea,
} from "@/components/ui";
import { useLiveInvalidate } from "@/hooks/useLive";
import { useT } from "@/i18n";
import { cn } from "@/lib/cn";
import { formatDateTime, formatDuration, formatTime, humanize, timeAgo } from "@/lib/format";
import { TRANSITIONS } from "@/lib/incidents";
import { actionSentence, confidenceWords, evidenceKind, groupEvidence, humanizeActions, incidentSteps, nextStep, riskWords, stageIndex, STATUS_KEYS } from "@/lib/narrative";
import { P } from "@/lib/permissions";

type Tab = "timeline" | "evidence" | "approvals" | "report" | "runs";

function ConfidenceMeter({ value }: { value: number }) {
  const t = useT();
  const words = confidenceWords(value, t);
  return (
    <div className="flex items-center gap-4">
      <RadialGauge
        value={value}
        max={1}
        size={84}
        tone={words.tone === "ok" ? "brand" : words.tone === "warn" ? "warn" : "bad"}
        label={<span className="text-lg">{Math.round(value * 100)}%</span>}
      />
      <div>
        <Badge tone={words.tone}>{words.label}</Badge>
        <p className="mt-1.5 flex items-center gap-1 text-sm text-muted">
          {t("incident.confidence", { n: Math.round(value * 100) })} <InfoTip text={t("incident.confidence.tip")} />
        </p>
      </div>
    </div>
  );
}

function AnalysisStory({ incident, onInvestigate, investigating }: {
  incident: Incident;
  onInvestigate?: () => void;
  investigating: boolean;
}) {
  const t = useT();
  const analysis = incident.ai_analysis;
  if (!analysis) {
    return (
      <Card className="p-6 lg:col-span-2">
        <Section title={t("incident.whatHappened")}>
          <p>{incident.description || incident.title}</p>
        </Section>
        <div className="mt-6 rounded-xl border border-dashed border-border p-5 text-center">
          <Bot className="mx-auto size-7 text-muted" aria-hidden />
          <p className="mt-2 text-[15px] font-medium">
            {incident.status === "INVESTIGATING" ? t("incident.noAnalysis.running") : t("incident.noAnalysis.title")}
          </p>
          <p className="mt-1 text-sm text-muted">{t("incident.noAnalysis.body")}</p>
          {onInvestigate && incident.status !== "INVESTIGATING" && (
            <Button className="mt-4" variant="primary" icon={<Bot className="size-4" />} loading={investigating} onClick={onInvestigate}>
              {t("incident.investigate")}
            </Button>
          )}
        </div>
      </Card>
    );
  }
  const grouped = groupEvidence(analysis.evidence);
  const topEvidence = grouped.slice(0, 4);
  const hiddenEvidence = grouped.slice(4).reduce((n, g) => n + g.count, 0);
  return (
    <div className="border-gradient card-shadow space-y-7 rounded-2xl p-6 lg:col-span-2">
      <div className="flex items-center gap-3">
        <span className="bg-brand flex size-9 items-center justify-center rounded-xl text-white shadow-[0_8px_20px_-8px_rgba(79,70,229,0.7)]">
          <Sparkles className="size-[18px]" aria-hidden />
        </span>
        <div>
          <p className="text-gradient text-sm font-bold uppercase tracking-wider">{t("incident.aiLabel")}</p>
          <p className="text-xs text-muted">{t("incident.aiCaption")}</p>
        </div>
      </div>
      {analysis.prompt_injection_detected && (
        <p className="flex items-start gap-2 rounded-xl border border-warn/40 bg-warn/[0.08] px-4 py-3 text-sm">
          <ShieldAlert className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
          <span>{t("incident.injection")}</span>
        </p>
      )}
      <Section title={t("incident.whatHappened")}>
        <p>{analysis.summary}</p>
      </Section>
      <Section title={t("incident.likelyCause")} tip={t("incident.likelyCause.tip")}>
        <p className="text-lg font-semibold">{analysis.primary_hypothesis.title}</p>
        <p className="mt-1 text-muted">{analysis.primary_hypothesis.description}</p>
        <div className="mt-3"><ConfidenceMeter value={analysis.confidence} /></div>
      </Section>
      {topEvidence.length > 0 && (
        <Section title={t("incident.why")} tip={t("incident.why.tip")}>
          <ul className="space-y-2">
            {topEvidence.map(({ item, count }) => (
              <li key={item.evidence_id} className="flex gap-3 rounded-xl bg-surface-0 px-4 py-3">
                <Badge tone="neutral" className="mt-0.5 shrink-0">{evidenceKind(item.evidence_id, t)}</Badge>
                <span className="text-[15px]">{item.relevance}</span>
                {count > 1 && <span className="ml-auto shrink-0 text-sm text-muted">×{count}</span>}
              </li>
            ))}
          </ul>
          {hiddenEvidence > 0 && <p className="mt-2 text-sm text-muted">{t("incident.moreEvidence", { n: hiddenEvidence })}</p>}
        </Section>
      )}
      {analysis.alternative_hypotheses.length > 0 && (
        <details className="group rounded-xl border border-border">
          <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-3 text-sm font-medium [&::-webkit-details-marker]:hidden">
            <ChevronDown className="size-4 text-muted transition-transform group-open:rotate-180" aria-hidden />
            {t("incident.alternatives", { n: analysis.alternative_hypotheses.length })}
          </summary>
          <ul className="space-y-3 border-t border-border px-4 py-3">
            {analysis.alternative_hypotheses.map((h) => (
              <li key={h.title} className="text-sm">
                <span className="font-medium">{h.title}</span>
                {h.likelihood !== undefined && <span className="ml-2 text-muted">{t("incident.likelihood", { n: Math.round(h.likelihood * 100) })}</span>}
                <p className="text-muted">{h.description}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function ProposedFix({ plan, analysis, resolved }: { plan: RemediationPlan | null; analysis: RootCauseAnalysis | null; resolved: boolean }) {
  const t = useT();
  return (
    <div className="space-y-6">
      <Card className="p-6">
        <h2 className="text-base font-semibold">{resolved ? t("incident.fix.appliedTitle") : t("incident.fix.title")}</h2>
        {!plan || plan.actions.length === 0 ? (
          <p className="mt-2 text-[15px] text-muted">{t("incident.fix.none")}</p>
        ) : (
          <ul className="mt-3 space-y-4">
            {plan.actions.map((a, i) => {
              const risk = a.risk_level ? riskWords(a.risk_level, t) : null;
              return (
                <li key={i} className="space-y-2">
                  <p className="text-lg font-semibold text-accent">{actionSentence(a.action, a.parameters, t)}</p>
                  <p className="text-[15px]">{a.rationale}</p>
                  <p className="text-sm text-muted"><span className="font-medium text-fg">{t("incident.fix.impact")}</span> {a.expected_impact}</p>
                  {risk && (
                    <p className="flex flex-wrap items-center gap-2 text-sm">
                      <Badge tone={risk.tone}>{risk.label}</Badge>
                      <span className="text-muted">{risk.explanation}</span>
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        {!resolved && (
          <p className="mt-4 flex items-start gap-2 rounded-xl bg-surface-0 px-3 py-2.5 text-sm text-muted">
            <ShieldCheck className="mt-0.5 size-4 shrink-0 text-ok" aria-hidden />
            {t("incident.fix.safety")}
          </p>
        )}
      </Card>
      {analysis && analysis.recommended_next_steps.length > 0 && (
        <Card className="p-6">
          <h2 className="text-base font-semibold">{t("incident.nextSteps")}</h2>
          <ol className="mt-3 list-decimal space-y-1.5 pl-5 text-[15px]">
            {analysis.recommended_next_steps.map((step) => <li key={step}>{step}</li>)}
          </ol>
        </Card>
      )}
    </div>
  );
}

const EVENT_TONE: Record<string, string> = {
  created: "bg-bad",
  status_changed: "bg-accent",
  severity_changed: "bg-warn",
  analysis_ready: "bg-info",
  approval_requested: "bg-warn",
  approval_approved: "bg-ok",
  approval_rejected: "bg-muted",
  remediation_executed: "bg-ok",
  remediation_failed: "bg-bad",
  report_generated: "bg-info",
  comment: "bg-muted",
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
    <Card className="p-5">
      <QueryView query={timeline}>
        {(events) => (
          <ol className="relative space-y-4 border-l border-border pl-6">
            {events.map((e) => (
              <li key={e.id}>
                <span className={cn("absolute -left-[5px] mt-1.5 size-2.5 rounded-full", EVENT_TONE[e.type] ?? "bg-muted")} />
                <div className="flex flex-wrap items-baseline gap-x-3">
                  <span className="text-[15px]">{e.message}</span>
                </div>
                <p className="text-xs text-muted">
                  {humanize(e.type)} · {e.actor} · <span title={formatDateTime(e.occurred_at)}>{formatTime(e.occurred_at)}</span>
                </p>
              </li>
            ))}
          </ol>
        )}
      </QueryView>
      {can(P.incidentsWrite) && (
        <div className="mt-6 space-y-2">
          <Textarea aria-label={t("incident.comment")} placeholder={t("incident.comment.placeholder")} value={comment} onChange={(e) => setComment(e.target.value)} />
          <InlineError error={add.error} />
          <Button icon={<MessageSquare className="size-4" />} disabled={!comment.trim()} loading={add.isPending} onClick={() => add.mutate()}>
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
            <ul className="divide-y divide-border/60">
              {items.map((e) => (
                <li key={e.id} className="flex gap-3 px-5 py-3">
                  <Badge tone={e.kind === "log" ? "bad" : "info"}>{e.kind}</Badge>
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
              <Button size="sm" icon={<FileText className="size-3.5" />} loading={generate.isPending} onClick={() => generate.mutate()}>
                {report.data ? t("report.regenerate") : t("report.generate")}
              </Button>
            )}
            {report.data && (
              <>
                <Button size="sm" icon={<FileDown className="size-3.5" />} onClick={() => exporting.mutate("md")}>Markdown</Button>
                <Button size="sm" icon={<FileDown className="size-3.5" />} onClick={() => exporting.mutate("pdf")}>PDF</Button>
              </>
            )}
          </>
        }
      />
      <div className="p-5">
        <InlineError error={generate.error ?? exporting.error} />
        {report.isPending ? (
          <Spinner />
        ) : missing ? (
          <EmptyState title={t("report.empty")} description={t("report.emptyHint")} />
        ) : report.error ? (
          <ErrorState error={report.error} onRetry={() => report.refetch()} />
        ) : (
          <div className="space-y-6">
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
            <details className="rounded-xl border border-border">
              <summary className="cursor-pointer px-4 py-2.5 text-sm text-muted">{t("report.fullMarkdown")}</summary>
              <pre className="max-h-[32rem] overflow-auto whitespace-pre-wrap px-4 pb-4 font-mono text-xs">{report.data?.content_markdown}</pre>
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
            <ul className="divide-y divide-border/60">
              {page.items.map((r) => (
                <li key={r.id}>
                  <Link to={`/agent/${r.id}`} className="flex items-center gap-3 px-5 py-3 hover:bg-surface-2">
                    <RunStatusBadge status={r.status} />
                    <span className="flex-1 text-sm">{r.trigger === "auto" ? t("runs.automatic") : t("runs.manual", { by: r.triggered_by ?? "" })} · {r.provider}/{r.model}</span>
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
        {resolving && <p className="text-sm text-muted">{t("incident.status.resolveNote")}</p>}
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
  const t = useT();
  const [tab, setTab] = useState<Tab>("timeline");
  const [target, setTarget] = useState<IncidentStatus | null>(null);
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

  return (
    <>
      <Link to="/incidents" className="mb-5 inline-flex items-center gap-1 text-sm text-muted hover:text-fg">
        <ArrowLeft className="size-4" /> {t("incident.back")}
      </Link>
      <div className="mb-6">
        <div className="flex flex-wrap items-center gap-2 text-sm text-muted">
          <SeverityBadge severity={i.severity} />
          <span>{t("incident.affects", { services: i.affected_services.join(", ") || "–" })}</span>
          <span aria-hidden>·</span>
          <span title={formatDateTime(i.created_at)}>{t("incident.detected", { when: timeAgo(i.created_at) })}</span>
          <span aria-hidden>·</span>
          <span className="font-mono text-xs">{i.key}</span>
        </div>
        <h1 className="mt-2 text-2xl font-semibold tracking-tight">{i.title}</h1>
      </div>

      <Card className="mb-6 p-6">
        <Stepper steps={incidentSteps(t)} current={stageIndex(i.status)} failed={i.status === "FAILED"} />
      </Card>

      <Callout
        className="mb-6"
        tone={step.tone}
        icon={step.tone === "ok" ? <CheckCircle2 className="size-5" /> : step.tone === "bad" ? <AlertTriangle className="size-5" /> : step.action === "decide" ? <Hand className="size-5" /> : <Bot className="size-5" />}
        title={step.title}
        actions={
          <>
            {step.action === "decide" && <Button size="lg" variant="primary" onClick={() => scrollTo("decision")}>{t("next.decide.action")}</Button>}
            {step.action === "investigate" && canInvestigate && (
              <Button size="lg" variant="primary" icon={<Bot className="size-4" />} loading={investigate.isPending} onClick={() => investigate.mutate(i.id)}>
                {t("incident.investigate")}
              </Button>
            )}
            {step.action === "report" && (
              <Button size="lg" icon={<FileText className="size-4" />} onClick={() => { setTab("report"); scrollTo("technical"); }}>{t("next.resolved.action")}</Button>
            )}
          </>
        }
      >
        {step.body}
      </Callout>
      <InlineError error={investigate.error} />

      {pendingApprovals.length > 0 && (
        <div id="decision" className="mb-6 scroll-mt-6 space-y-4">
          {pendingApprovals.map((a) => <ApprovalCard key={a.id} approval={a} showIncident={false} />)}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <AnalysisStory incident={i} onInvestigate={canInvestigate ? () => investigate.mutate(i.id) : undefined} investigating={investigate.isPending} />
        <ProposedFix plan={i.suggested_remediation} analysis={i.ai_analysis} resolved={i.status === "RESOLVED"} />
      </div>

      <div id="technical" className="mt-8 scroll-mt-6">
        <Collapsible title={t("incident.technical")} hint={t("incident.technical.hint")} defaultOpen={i.status === "RESOLVED"}>
          <div className="mb-5 grid gap-4 md:grid-cols-2">
            <KeyValue
              items={[
                [t("incident.facts.detectedBy"), i.rule_id ? t("incident.facts.rule", { rule: humanize(i.rule_id) }) : t("incident.facts.manual", { by: i.created_by ?? "?" })],
                [t("incident.facts.created"), formatDateTime(i.created_at)],
                [t("incident.facts.signals"), t("incident.facts.signalsValue", { n: i.occurrence_count, when: timeAgo(i.last_occurrence_at) })],
                [t("incident.facts.status"), t(STATUS_KEYS[i.status])],
              ]}
            />
            {can(P.incidentsWrite) && transitions.length > 0 && (
              <div className="md:justify-self-end">
                <Select aria-label={t("incident.status.change")} className="w-64" value="" onChange={(e) => e.target.value && setTarget(e.target.value as IncidentStatus)}>
                  <option value="">{t("incident.status.change")}</option>
                  {transitions.map((st) => <option key={st} value={st}>{t(STATUS_KEYS[st])}</option>)}
                </Select>
              </div>
            )}
          </div>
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
          <div className="mt-4">
            {tab === "timeline" && <TimelinePanel incident={i} />}
            {tab === "evidence" && <EvidencePanel incident={i} />}
            {tab === "approvals" && <ApprovalsPanel incident={i} />}
            {tab === "report" && <ReportPanel incident={i} />}
            {tab === "runs" && <RunsPanel incident={i} />}
          </div>
        </Collapsible>
      </div>
      {target && <StatusDialog incident={i} target={target} onClose={() => setTarget(null)} />}
    </>
  );
}

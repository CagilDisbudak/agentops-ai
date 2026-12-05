import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, Bot, FileDown, FileText, MessageSquare } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { agent, approvals, incidents, keys, reports } from "@/api/endpoints";
import type { Incident, IncidentStatus, RemediationPlan, RootCauseAnalysis } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { ApprovalCard } from "@/components/ApprovalCard";
import { IncidentStatusBadge, RiskBadge, RunStatusBadge, SeverityBadge } from "@/components/badges";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  Dialog,
  EmptyState,
  ErrorState,
  Field,
  InlineError,
  KeyValue,
  QueryView,
  Select,
  Skeleton,
  Spinner,
  Tabs,
  Textarea,
} from "@/components/ui";
import { useLiveInvalidate } from "@/hooks/useLive";
import { cn } from "@/lib/cn";
import { formatDateTime, formatDuration, formatTime, humanize, timeAgo } from "@/lib/format";
import { TRANSITIONS } from "@/lib/incidents";
import { P } from "@/lib/permissions";

type Tab = "analysis" | "timeline" | "evidence" | "approvals" | "report" | "runs";

function Confidence({ value, level }: { value: number; level: string }) {
  const tone = value >= 0.75 ? "bg-ok" : value >= 0.5 ? "bg-warn" : "bg-bad";
  return (
    <div className="flex items-center gap-3">
      <div className="h-2 w-40 overflow-hidden rounded-full bg-surface-3">
        <div className={cn("h-full rounded-full", tone)} style={{ width: `${Math.round(value * 100)}%` }} />
      </div>
      <span className="text-sm tabular-nums">{Math.round(value * 100)}%</span>
      <Badge tone="neutral">{level} confidence</Badge>
    </div>
  );
}

function AnalysisPanel({ analysis, plan }: { analysis: RootCauseAnalysis | null; plan: RemediationPlan | null }) {
  if (!analysis) {
    return <EmptyState title="No AI analysis yet" description="Start an investigation, or wait for the automatic one on new incidents." />;
  }
  return (
    <div className="grid gap-4 xl:grid-cols-3">
      <Card className="p-5 xl:col-span-2">
        <h3 className="text-sm font-semibold">Root cause analysis</h3>
        {analysis.prompt_injection_detected && (
          <p className="mt-3 flex items-center gap-2 rounded-md border border-warn/30 bg-warn/10 px-3 py-2 text-xs text-warn">
            <AlertTriangle className="size-4" /> Possible prompt-injection content was found in the analysed data and was treated as untrusted.
          </p>
        )}
        <p className="mt-3 text-sm leading-relaxed">{analysis.summary}</p>
        <div className="mt-4"><Confidence value={analysis.confidence} level={analysis.confidence_level} /></div>
        <div className="mt-5 rounded-lg border border-accent/30 bg-accent/5 p-4">
          <p className="text-[11px] font-medium uppercase tracking-wide text-accent">Primary hypothesis</p>
          <p className="mt-1 text-sm font-medium">{analysis.primary_hypothesis.title}</p>
          <p className="mt-1 text-sm text-muted">{analysis.primary_hypothesis.description}</p>
        </div>
        {analysis.alternative_hypotheses.length > 0 && (
          <div className="mt-4">
            <p className="text-[11px] font-medium uppercase tracking-wide text-muted">Alternative explanations</p>
            <ul className="mt-2 space-y-2">
              {analysis.alternative_hypotheses.map((h) => (
                <li key={h.title} className="rounded-md bg-surface-0 px-3 py-2 text-sm">
                  <span className="font-medium">{h.title}</span>
                  {h.likelihood !== undefined && <span className="ml-2 text-xs text-muted">likelihood {Math.round(h.likelihood * 100)}%</span>}
                  <p className="text-xs text-muted">{h.description}</p>
                </li>
              ))}
            </ul>
          </div>
        )}
        <div className="mt-4">
          <p className="text-[11px] font-medium uppercase tracking-wide text-muted">Supporting evidence</p>
          <ul className="mt-2 space-y-1">
            {analysis.evidence.map((e) => (
              <li key={e.evidence_id} className="text-xs">
                <span className="font-mono text-accent">{e.evidence_id}</span> <span className="text-muted">{e.relevance}</span>
              </li>
            ))}
          </ul>
        </div>
      </Card>
      <div className="space-y-4">
        <Card className="p-5">
          <h3 className="text-sm font-semibold">Recommended next steps</h3>
          <ol className="mt-3 list-decimal space-y-1.5 pl-5 text-sm">
            {analysis.recommended_next_steps.map((s) => <li key={s}>{s}</li>)}
          </ol>
          {analysis.root_cause_service && (
            <p className="mt-4 text-xs text-muted">Root cause service: <span className="text-fg">{analysis.root_cause_service}</span></p>
          )}
        </Card>
        <Card className="p-5">
          <h3 className="text-sm font-semibold">Proposed remediation</h3>
          {!plan || plan.actions.length === 0 ? (
            <p className="mt-3 text-xs text-muted">No state-changing action was proposed.</p>
          ) : (
            <>
              <p className="mt-2 text-xs text-muted">{plan.summary}</p>
              <ul className="mt-3 space-y-3">
                {plan.actions.map((a, i) => (
                  <li key={i} className="rounded-md bg-surface-0 p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-sm text-accent">{a.action}</span>
                      <span className="font-mono text-xs text-muted">{JSON.stringify(a.parameters)}</span>
                      {a.risk_level && <RiskBadge risk={a.risk_level} />}
                    </div>
                    <p className="mt-1 text-xs">{a.rationale}</p>
                    <p className="mt-1 text-xs text-muted">Impact: {a.expected_impact}</p>
                  </li>
                ))}
              </ul>
              <p className="mt-3 text-[11px] text-muted">Every action needs a human approval before it runs.</p>
            </>
          )}
        </Card>
      </div>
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
                  <span className="text-sm">{e.message}</span>
                </div>
                <p className="text-[11px] text-muted">
                  {humanize(e.type)} · {e.actor} · <span title={formatDateTime(e.occurred_at)}>{formatTime(e.occurred_at)}</span>
                </p>
              </li>
            ))}
          </ol>
        )}
      </QueryView>
      {can(P.incidentsWrite) && (
        <div className="mt-6 space-y-2">
          <Textarea aria-label="Comment" placeholder="Add a comment to the timeline" value={comment} onChange={(e) => setComment(e.target.value)} />
          <InlineError error={add.error} />
          <Button icon={<MessageSquare className="size-4" />} disabled={!comment.trim()} loading={add.isPending} onClick={() => add.mutate()}>
            Comment
          </Button>
        </div>
      )}
    </Card>
  );
}

function EvidencePanel({ incident }: { incident: Incident }) {
  const evidence = useQuery({ queryKey: keys.evidence(incident.id), queryFn: () => incidents.evidence(incident.id) });
  return (
    <Card>
      <QueryView query={evidence}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState title="No evidence collected" description="Detection attaches the log lines and metric samples that fired its rules." />
          ) : (
            <ul className="divide-y divide-border/60">
              {items.map((e) => (
                <li key={e.id} className="flex gap-3 px-5 py-3">
                  <Badge tone={e.kind === "log" ? "bad" : "info"}>{e.kind}</Badge>
                  <div className="min-w-0 flex-1">
                    <p className="break-all font-mono text-xs">{e.summary}</p>
                    <p className="mt-0.5 text-[11px] text-muted">{e.service} · {formatDateTime(e.observed_at)}{e.ref_id ? ` · #${e.ref_id}` : ""}</p>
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
  const list = useQuery({
    queryKey: keys.approvals({ incident_id: incident.id }),
    queryFn: () => approvals.list({ incident_id: incident.id, limit: 50 }),
  });
  return (
    <QueryView query={list}>
      {(page) =>
        page.items.length === 0 ? (
          <Card><EmptyState title="No approval requests" description="The agent requests approvals for every action it proposes." /></Card>
        ) : (
          <div className="space-y-3">{page.items.map((a) => <ApprovalCard key={a.id} approval={a} showIncident={false} />)}</div>
        )
      }
    </QueryView>
  );
}

function ReportPanel({ incident }: { incident: Incident }) {
  const { can } = useAuth();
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
        title={report.data ? `Report v${report.data.version}` : "Incident report"}
        description={report.data ? `generated by ${report.data.generated_by} · ${formatDateTime(report.data.generated_at)}` : "Composed only from stored facts"}
        actions={
          <>
            {can(P.incidentsWrite) && (
              <Button size="sm" icon={<FileText className="size-3.5" />} loading={generate.isPending} onClick={() => generate.mutate()}>
                {report.data ? "Regenerate" : "Generate"}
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
          <EmptyState title="No report yet" description="A report is generated automatically when the incident is resolved." />
        ) : report.error ? (
          <ErrorState error={report.error} onRetry={() => report.refetch()} />
        ) : (
          <div className="space-y-5 text-sm">
            <section>
              <h3 className="text-[11px] font-medium uppercase tracking-wide text-muted">Executive summary</h3>
              <p className="mt-1 leading-relaxed">{String(s.executive_summary ?? "")}</p>
            </section>
            <section>
              <h3 className="text-[11px] font-medium uppercase tracking-wide text-muted">Resolution outcome</h3>
              <p className="mt-1">{String(s.resolution_outcome ?? "")}</p>
            </section>
            <section>
              <h3 className="text-[11px] font-medium uppercase tracking-wide text-muted">Preventive recommendations</h3>
              <ul className="mt-1 list-disc pl-5">
                {((s.preventive_recommendations as string[] | undefined) ?? []).map((r) => <li key={r}>{r}</li>)}
                {!((s.preventive_recommendations as string[] | undefined) ?? []).length && <li className="text-muted">None recorded</li>}
              </ul>
            </section>
            <details className="rounded-md border border-border">
              <summary className="cursor-pointer px-3 py-2 text-xs text-muted">Full Markdown</summary>
              <pre className="max-h-[32rem] overflow-auto whitespace-pre-wrap px-4 pb-4 font-mono text-xs">{report.data?.content_markdown}</pre>
            </details>
          </div>
        )}
      </div>
    </Card>
  );
}

function RunsPanel({ incident }: { incident: Incident }) {
  const runs = useQuery({ queryKey: keys.runs({ incident_id: incident.id }), queryFn: () => agent.runs({ incident_id: incident.id, limit: 20 }) });
  return (
    <Card>
      <QueryView query={runs}>
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState title="No agent runs" />
          ) : (
            <ul className="divide-y divide-border/60">
              {page.items.map((r) => (
                <li key={r.id}>
                  <Link to={`/agent/${r.id}`} className="flex items-center gap-3 px-5 py-3 hover:bg-surface-2">
                    <RunStatusBadge status={r.status} />
                    <span className="flex-1 text-sm">{r.trigger === "auto" ? "Automatic" : `Manual (${r.triggered_by})`} · {r.provider}/{r.model}</span>
                    <span className="text-xs text-muted">{r.tool_calls} tools · {r.total_tokens} tokens · {formatDuration(r.duration_seconds)}</span>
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
      title={`Move ${incident.key} to ${target.replace("_", " ")}`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={update.isPending} disabled={resolving && !text.trim()} onClick={() => update.mutate()}>Confirm</Button>
        </>
      }
    >
      <div className="space-y-3">
        {resolving && <p className="text-xs text-muted">Resolving cancels open approvals and generates the incident report.</p>}
        <Field label={resolving ? "Resolution summary (required)" : "Comment (optional)"}>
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
  const [tab, setTab] = useState<Tab>("analysis");
  const [target, setTarget] = useState<IncidentStatus | null>(null);
  useLiveInvalidate(["incidents", "approvals", "agent"], [
    keys.incident(ref),
    ["incidents", "timeline"],
    ["approvals"],
    ["agent", "runs"],
    ["reports"],
  ]);
  const incident = useQuery({ queryKey: keys.incident(ref), queryFn: () => incidents.get(ref) });
  const investigate = useMutation({
    mutationFn: (id: string) => agent.start(id),
    onSuccess: (run) => navigate(`/agent/${run.id}`),
  });

  if (incident.isPending) return <Skeleton className="h-64" />;
  if (incident.error || !incident.data) return <ErrorState error={incident.error} onRetry={() => incident.refetch()} />;
  const i = incident.data;
  const transitions = TRANSITIONS[i.status];

  return (
    <>
      <Link to="/incidents" className="mb-4 inline-flex items-center gap-1 text-xs text-muted hover:text-fg">
        <ArrowLeft className="size-3.5" /> Incidents
      </Link>
      <Card className="mb-4 p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-sm text-muted">{i.key}</span>
              <SeverityBadge severity={i.severity} />
              <IncidentStatusBadge status={i.status} />
            </div>
            <h1 className="mt-2 text-lg font-semibold">{i.title}</h1>
            {i.description && <p className="mt-1 max-w-3xl text-sm text-muted">{i.description}</p>}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {can(P.agentRun) && i.status !== "RESOLVED" && (
              <Button variant="primary" icon={<Bot className="size-4" />} loading={investigate.isPending} onClick={() => investigate.mutate(i.id)}>
                Investigate with AI
              </Button>
            )}
            {can(P.incidentsWrite) && transitions.length > 0 && (
              <Select aria-label="Change status" className="w-44" value="" onChange={(e) => e.target.value && setTarget(e.target.value as IncidentStatus)}>
                <option value="">Change status…</option>
                {transitions.map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
              </Select>
            )}
          </div>
        </div>
        <InlineError error={investigate.error} />
        <div className="mt-5">
          <KeyValue
            items={[
              ["Affected services", i.affected_services.join(", ") || "–"],
              ["Detected by", i.rule_id ? `rule ${i.rule_id}` : `manual report by ${i.created_by ?? "unknown"}`],
              ["Created", `${formatDateTime(i.created_at)} (${timeAgo(i.created_at)})`],
              ["Signals", `${i.occurrence_count} · last ${timeAgo(i.last_occurrence_at)}`],
              ...(i.resolved_at ? ([["Resolved", `${formatDateTime(i.resolved_at)} — ${i.resolution_summary ?? ""}`]] as [string, string][]) : []),
            ]}
          />
        </div>
      </Card>
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        items={[
          { value: "analysis", label: "AI analysis" },
          { value: "timeline", label: "Timeline" },
          { value: "evidence", label: "Evidence" },
          { value: "approvals", label: "Approvals" },
          { value: "report", label: "Report" },
          { value: "runs", label: "Agent runs" },
        ]}
      />
      <div className="mt-4">
        {tab === "analysis" && <AnalysisPanel analysis={i.ai_analysis} plan={i.suggested_remediation} />}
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

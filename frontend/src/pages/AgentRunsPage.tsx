import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Brain, ChevronDown, ChevronRight, CircleDot, Wrench } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { agent, incidents, keys } from "@/api/endpoints";
import type { AgentRunDetail, AgentStep } from "@/api/types";
import { RunStatusBadge } from "@/components/badges";
import { Badge, Card, CardHeader, EmptyState, KeyValue, PageHeader, Pagination, QueryView, Select, Skeleton } from "@/components/ui";
import { useLiveInvalidate } from "@/hooks/useLive";
import { cn } from "@/lib/cn";
import { formatDateTime, formatDuration, formatNumber, formatPercentWhole, humanize, timeAgo } from "@/lib/format";
import { localizeAnalysis } from "@/lib/localize";
import { actionSentence, actorName, SERVICE_STATUS_KEYS } from "@/lib/narrative";
import { type MessageKey, type Translate, useI18n, useT } from "@/i18n";

const LIMIT = 20;
const STATUSES = ["running", "awaiting_approval", "completed", "failed", "timed_out", "cancelled"];

const OUTCOMES = ["resolved", "failed", "rejected", "handed_back", "analysis_only", "resolved_manually"];

function StepIcon({ step }: { step: AgentStep }) {
  const Icon = step.kind === "tool_call" ? Wrench : step.kind === "llm_call" ? Brain : CircleDot;
  return (
    <span
      className={cn(
        "flex size-7 shrink-0 items-center justify-center rounded-full border",
        step.status === "completed" ? "border-border bg-surface-2 text-muted" : "border-bad/40 bg-bad/10 text-bad",
      )}
    >
      <Icon className="size-3.5" aria-hidden />
    </span>
  );
}

/** A workflow stage in the reader's language; unknown stages are shown as written. */
function nodeName(name: string, t: Translate): string {
  const key = `runs.node.${name}` as MessageKey;
  const text = t(key);
  return text === key ? humanize(name) : text;
}

function StepRow({ step }: { step: AgentStep }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const tokens = step.prompt_tokens + step.completion_tokens;
  return (
    <li className="relative pl-10">
      <span className="absolute left-0 top-0"><StepIcon step={step} /></span>
      <button className="flex w-full flex-wrap items-center gap-2 text-left" onClick={() => setOpen((v) => !v)}>
        {open ? <ChevronDown className="size-3.5 text-muted" /> : <ChevronRight className="size-3.5 text-muted" />}
        <span className={cn("text-sm", step.kind === "node" ? "font-medium" : "font-mono text-xs")}>
          {step.kind === "node" ? nodeName(step.name, t) : step.name}
        </span>
        <Badge>{t(`runs.kind.${step.kind}` as MessageKey)}</Badge>
        {step.kind !== "node" && <span className="text-xs text-muted">{t("runs.inNode", { node: nodeName(step.node, t) })}</span>}
        <span className="ml-auto text-[11px] tabular-nums text-muted">
          {step.duration_ms} ms{tokens ? ` · ${formatNumber(tokens)} ${t("runs.tokensShort")}` : ""}
        </span>
      </button>
      {step.error && <p className="mt-1 text-xs text-bad">{step.error}</p>}
      {open && (
        <div className="mt-2 grid gap-2 md:grid-cols-2">
          <pre className="max-h-64 overflow-auto rounded-md bg-surface-0 p-3 font-mono text-[11px]">{JSON.stringify(step.input, null, 2)}</pre>
          <pre className="max-h-64 overflow-auto rounded-md bg-surface-0 p-3 font-mono text-[11px]">{JSON.stringify(step.output, null, 2)}</pre>
        </div>
      )}
    </li>
  );
}

function RunDetail({ run }: { run: AgentRunDetail }) {
  const { t, language } = useI18n();
  const result = run.result ?? {};
  // The translation is stored with the incident's analysis; use it when the run produced that same analysis.
  const incident = useQuery({ queryKey: keys.incident(run.incident_id), queryFn: () => incidents.get(run.incident_id), enabled: language !== "en" && !!result.analysis });
  const analysisSource = result.analysis && incident.data?.ai_analysis?.summary === result.analysis.summary ? incident.data.ai_analysis : result.analysis;
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader
          title={
            <span className="flex items-center gap-2">
              {t("runs.for")} <Link to={`/incidents/${run.incident_id}`} className="font-mono text-accent hover:underline">{run.incident_key ?? "incident"}</Link>
            </span>
          }
          description={`${run.trigger === "auto" ? t("runs.startedAuto") : t("runs.startedBy", { by: run.triggered_by ?? "" })} · ${formatDateTime(run.started_at)}`}
          actions={<RunStatusBadge status={run.status} />}
        />
        <div className="grid gap-6 p-5 md:grid-cols-2">
          <KeyValue
            items={[
              [t("runs.model"), `${run.provider} / ${run.model}`],
              [t("runs.duration"), run.finished_at ? formatDuration(run.duration_seconds) : run.status === "awaiting_approval" ? t("runs.paused") : t("runs.running")],
              [t("runs.iterations"), String(run.iterations)],
              [t("runs.toolCalls"), String(run.tool_calls)],
              [t("runs.tokens"), t(run.tokens_estimated ? "runs.tokensValueEstimated" : "runs.tokensValue", { prompt: formatNumber(run.prompt_tokens), completion: formatNumber(run.completion_tokens) })],
            ]}
          />
          <div className="space-y-2 text-sm">
            {result.outcome && (
              <p><span className="text-muted">{t("runs.outcome")} </span>{OUTCOMES.includes(result.outcome) ? t(`runs.outcome.${result.outcome}` as MessageKey) : humanize(result.outcome)}</p>
            )}
            {result.analysis && (
              <p><span className="text-muted">{t("runs.rootCause")} </span>{localizeAnalysis(analysisSource ?? result.analysis, language).value.primary_hypothesis.title} ({formatPercentWhole(Math.round(result.analysis.confidence * 100))})</p>
            )}
            {(result.approvals ?? []).map((a) => (
              <p key={a.id} className="text-xs">
                <span className="text-muted">{t("runs.approval")} </span>{actionSentence(a.action, a.parameters ?? {}, t)}: {t(`approval.status.${a.status}` as MessageKey)}{a.decided_by ? ` · ${actorName(a.decided_by, t)}` : ""}
              </p>
            ))}
            {(result.executions ?? []).map((e) => (
              <p key={e.approval_id} className={cn("text-xs", e.success ? "text-ok" : "text-bad")}>
                {t("runs.executed")} {actionSentence(e.action, e.parameters ?? {}, t)}: {e.success ? t("runs.succeeded") : e.error}
              </p>
            ))}
            {result.verification && (
              <p className={cn("text-xs", result.verification.verified ? "text-ok" : "text-bad")}>
                {result.verification.verified ? t("runs.verified") : t("runs.notVerified")}:{" "}
                {Object.entries(result.verification.services).map(([s, v]) => `${s} ${v.status && v.status in SERVICE_STATUS_KEYS ? t(SERVICE_STATUS_KEYS[v.status as keyof typeof SERVICE_STATUS_KEYS]).toLocaleLowerCase(language) : v.status ?? ""}`).join(", ")}
              </p>
            )}
            {run.error && <p className="text-xs text-bad">{run.error}</p>}
          </div>
        </div>
      </Card>
      <Card>
        <CardHeader title={t("runs.timeline")} description={t("runs.timeline.description", { n: run.steps.length })} />
        <ol className="space-y-4 p-5">{run.steps.map((s) => <StepRow key={s.seq} step={s} />)}</ol>
        {run.steps.length === 0 && <EmptyState title={t("runs.noSteps")} />}
      </Card>
    </div>
  );
}

export default function AgentRunsPage() {
  const t = useT();
  const { runId } = useParams();
  const navigate = useNavigate();
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  useLiveInvalidate(["agent"], [["agent"]]);
  const query = { status: status || undefined, limit: LIMIT, offset };
  const runs = useQuery({ queryKey: keys.runs(query), queryFn: () => agent.runs(query), placeholderData: keepPreviousData });
  const detail = useQuery({
    queryKey: keys.run(runId ?? ""),
    queryFn: () => agent.run(runId!),
    enabled: !!runId,
    refetchInterval: (q) => (q.state.data?.status === "running" ? 2000 : false),
  });
  // Next to the list there is room for the details: open the latest run instead of an empty panel.
  const latest = runs.data?.items?.[0]?.id;
  useEffect(() => {
    if (!runId && latest && window.matchMedia("(min-width: 1024px)").matches) navigate(`/agent/${latest}`, { replace: true });
  }, [runId, latest, navigate]);

  return (
    <>
      <PageHeader title={t("runs.title")} description={t("runs.description")} />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,22rem)_1fr]">
        <Card className="h-fit">
          <div className="border-b border-border p-3">
            <Select aria-label={t("runs.filter")} value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
              <option value="">{t("runs.all")}</option>
              {STATUSES.map((s) => <option key={s} value={s}>{t(`run.status.${s}` as MessageKey)}</option>)}
            </Select>
          </div>
          <QueryView query={runs} skeleton={<Skeleton className="m-3 h-64" />}>
            {(page) =>
              page.items.length === 0 ? (
                <EmptyState title={t("runs.empty")} description={t("runs.emptyHint")} />
              ) : (
                <>
                  <ul className="divide-y divide-border/60">
                    {page.items.map((r) => (
                      <li key={r.id}>
                        <button
                          onClick={() => navigate(`/agent/${r.id}`)}
                          className={cn("w-full px-4 py-3 text-left hover:bg-surface-2", r.id === runId && "bg-surface-2")}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono text-xs">{r.incident_key ?? r.incident_id.slice(0, 8)}</span>
                            <RunStatusBadge status={r.status} />
                          </div>
                          <p className="mt-1 text-[11px] text-muted">
                            {r.trigger === "auto" ? t("runs.automatic") : t("runs.manualShort")} · {t("runs.stats", { tools: r.tool_calls, tokens: formatNumber(r.total_tokens) })} · {timeAgo(r.started_at)}
                          </p>
                        </button>
                      </li>
                    ))}
                  </ul>
                  <Pagination total={page.total} limit={page.limit} offset={page.offset} onChange={setOffset} />
                </>
              )
            }
          </QueryView>
        </Card>
        <div>
          {!runId ? (
            <Card><EmptyState title={t("runs.select")} description={t("runs.selectHint")} /></Card>
          ) : (
            <QueryView query={detail} skeleton={<Skeleton className="h-96" />}>{(run) => <RunDetail run={run} />}</QueryView>
          )}
        </div>
      </div>
    </>
  );
}

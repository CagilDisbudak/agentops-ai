import { useQueries, useQuery } from "@tanstack/react-query";
import { Bot, Clock, Coins, Gauge, HeartPulse, Server, ServerCrash, Siren, Timer } from "lucide-react";
import { Link, useNavigate } from "react-router";

import { agent, incidents, keys, logs, services } from "@/api/endpoints";
import { IncidentStatusBadge, SeverityBadge } from "@/components/badges";
import { KpiCard, StackedBars, TimeSeriesChart } from "@/components/charts";
import { DependencyGraph } from "@/components/DependencyGraph";
import { Card, CardHeader, EmptyState, ErrorState, PageHeader, QueryView, Skeleton } from "@/components/ui";
import { useLiveInvalidate } from "@/hooks/useLive";
import { formatCompact, formatDuration, formatNumber, formatPercent, formatTime, timeAgo } from "@/lib/format";

const LEVEL_COLORS: Record<string, string> = { INFO: "#60a5fa", WARNING: "#fbbf24", ERROR: "#f87171", CRITICAL: "#f43f5e" };

export default function OverviewPage() {
  const navigate = useNavigate();
  useLiveInvalidate(["incidents", "services", "metrics", "agent"], [
    keys.incidentStats,
    ["incidents", "list"],
    keys.services,
    keys.summary,
    ["agent", "usage"],
  ]);
  const summary = useQuery({ queryKey: keys.summary, queryFn: services.summary, refetchInterval: 30_000 });
  const stats = useQuery({ queryKey: keys.incidentStats, queryFn: () => incidents.stats(24), refetchInterval: 60_000 });
  const usage = useQuery({ queryKey: keys.usage(7), queryFn: () => agent.usage(7) });
  const active = useQuery({
    queryKey: keys.incidents({ active: true, limit: 6 }),
    queryFn: () => incidents.search({ active: true, limit: 6 }),
  });
  const logStats = useQuery({ queryKey: keys.logStats, queryFn: () => logs.stats(60), refetchInterval: 30_000 });
  const topology = useQuery({ queryKey: keys.topology, queryFn: services.topology, refetchInterval: 30_000 });
  const serviceList = useQuery({ queryKey: keys.services, queryFn: services.list, refetchInterval: 30_000 });
  const demoServices = (serviceList.data ?? []).filter((s) => s.kind === "demo").map((s) => s.name);
  const errorSeries = useQueries({
    queries: demoServices.map((name) => ({
      queryKey: keys.series(name, "error_rate", 60),
      queryFn: () => services.series(name, "error_rate", 60, 60),
      refetchInterval: 30_000,
    })),
  });

  const s = summary.data;
  const st = stats.data;
  const failing = s ? s.down + s.degraded : undefined;
  const levelRows = (logStats.data?.series ?? []).map((row) => ({ minute: formatTime(row.minute).slice(0, 5), ...row.counts }));

  return (
    <>
      <PageHeader title="Overview" description="Platform health, incidents and AI activity, updated in real time." />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
        <KpiCard label="Active incidents" icon={<Siren className="size-4" />} loading={stats.isPending}
          value={formatNumber(st?.active_total)} tone={st && st.active_total > 0 ? "bad" : "ok"}
          hint={st ? `${st.created_in_window} opened · ${st.resolved_in_window} resolved (24h)` : undefined} />
        <KpiCard label="Healthy services" icon={<HeartPulse className="size-4" />} loading={summary.isPending}
          value={s ? `${s.healthy}/${s.services_total}` : "–"} tone={s && s.healthy === s.services_total ? "ok" : undefined} />
        <KpiCard label="Failed services" icon={<ServerCrash className="size-4" />} loading={summary.isPending}
          value={formatNumber(failing)} tone={failing ? "bad" : "ok"}
          hint={s ? `${s.down} down · ${s.degraded} degraded` : undefined} />
        <KpiCard label="Mean time to detect" icon={<Clock className="size-4" />} loading={stats.isPending}
          value={formatDuration(st?.mttd_seconds)} hint="first signal → incident (24h)" />
        <KpiCard label="Mean time to resolve" icon={<Timer className="size-4" />} loading={stats.isPending}
          value={formatDuration(st?.mttr_seconds)} hint="incident → resolution (24h)" />
        <KpiCard label="Error rate" icon={<Gauge className="size-4" />} loading={summary.isPending}
          value={formatPercent(s?.error_rate)} tone={s?.error_rate && s.error_rate > 0.05 ? "bad" : undefined} hint="5xx share, all services" />
        <KpiCard label="Avg latency (p95)" icon={<Server className="size-4" />} loading={summary.isPending}
          value={s?.avg_latency_p95_ms != null ? `${formatNumber(s.avg_latency_p95_ms)} ms` : "–"} />
        <KpiCard label="Agent executions" icon={<Bot className="size-4" />} loading={usage.isPending}
          value={formatNumber(usage.data?.runs)} hint={usage.data ? `last 7 days · avg ${formatDuration(usage.data.avg_duration_seconds)}` : undefined} />
        <KpiCard label="LLM tokens" icon={<Coins className="size-4" />} loading={usage.isPending}
          value={formatCompact(usage.data?.total_tokens)} hint={usage.data?.estimated ? "last 7 days · estimated (mock provider)" : "last 7 days"} />
        <KpiCard label="Request rate" loading={summary.isPending} value={s ? `${formatNumber(s.request_rate, 1)}/s` : "–"} hint="all services" />
      </div>

      <div className="mt-6 grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader title="Error rate by demo service" description="Share of 5xx responses, last 60 minutes" />
          <div className="p-4">
            {serviceList.isPending || errorSeries.some((q) => q.isPending) ? (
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
          <CardHeader title="Log volume" description="Records per minute by level, last 60 minutes" />
          <div className="p-4">
            {logStats.error ? (
              <ErrorState error={logStats.error} />
            ) : logStats.isPending ? (
              <Skeleton className="h-52 w-full" />
            ) : (
              <StackedBars
                xKey="minute"
                data={levelRows}
                keys={["INFO", "WARNING", "ERROR", "CRITICAL"].map((l) => ({ key: l, label: l, color: LEVEL_COLORS[l] }))}
              />
            )}
          </div>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <Card className="xl:col-span-3">
          <CardHeader title="Active incidents" actions={<Link to="/incidents" className="text-xs text-accent hover:underline">View all</Link>} />
          <QueryView query={active} skeleton={<Skeleton className="m-4 h-40" />}>
            {(page) =>
              page.items.length === 0 ? (
                <EmptyState title="No active incidents" description="All monitored services are within their detection thresholds." />
              ) : (
                <ul className="divide-y divide-border/60">
                  {page.items.map((i) => (
                    <li key={i.id}>
                      <button className="flex w-full items-center gap-3 px-5 py-3 text-left hover:bg-surface-2" onClick={() => navigate(`/incidents/${i.id}`)}>
                        <span className="w-20 shrink-0 font-mono text-xs text-muted">{i.key}</span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm">{i.title}</span>
                          <span className="text-[11px] text-muted">{i.affected_services.join(", ")} · {timeAgo(i.created_at)}</span>
                        </span>
                        <SeverityBadge severity={i.severity} />
                        <IncidentStatusBadge status={i.status} />
                      </button>
                    </li>
                  ))}
                </ul>
              )
            }
          </QueryView>
        </Card>
        <Card className="xl:col-span-2">
          <CardHeader title="LLM token consumption" description="Per day, last 7 days" />
          <div className="p-4">
            <QueryView query={usage} skeleton={<Skeleton className="h-52" />}>
              {(u) => (
                <StackedBars
                  xKey="date"
                  data={u.per_day.map((d) => ({ date: d.date.slice(5), prompt: d.prompt_tokens, completion: d.completion_tokens }))}
                  keys={[{ key: "prompt", label: "Prompt" }, { key: "completion", label: "Completion" }]}
                />
              )}
            </QueryView>
          </div>
        </Card>
      </div>

      <Card className="mt-4">
        <CardHeader title="Service dependencies" description="Callers on the left, the services they depend on to the right" />
        <div className="p-4">
          <QueryView query={topology} skeleton={<Skeleton className="h-48" />}>
            {(t) => <DependencyGraph topology={t} onSelect={(id) => navigate(`/services?service=${id}`)} />}
          </QueryView>
        </div>
      </Card>
    </>
  );
}

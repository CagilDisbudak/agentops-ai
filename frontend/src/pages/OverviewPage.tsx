import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Hand, type LucideIcon, Loader2, Siren, TriangleAlert } from "lucide-react";
import { Link, useNavigate } from "react-router";

import { agent, approvals, incidents, keys, logs, notifications as notificationsApi, services } from "@/api/endpoints";
import type { Incident, Notification, Service } from "@/api/types";
import { StackedBars, TimeSeriesChart } from "@/components/charts";
import { DependencyGraph } from "@/components/DependencyGraph";
import { IncidentStatusBadge, SeverityBadge, serviceTone } from "@/components/badges";
import {
  Button,
  Callout,
  type CalloutTone,
  Card,
  CardHeader,
  Collapsible,
  Dot,
  EmptyState,
  ErrorState,
  HeaderLink,
  InfoTip,
  QueryView,
  Skeleton,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { useChannel, useLiveInvalidate } from "@/hooks/useLive";
import { type Translate, useT } from "@/i18n";
import { humanizeActions, incidentTitle } from "@/lib/narrative";
import { cn } from "@/lib/cn";
import { formatCompact, formatDuration, formatNumber, formatPercent, formatTime, timeAgo } from "@/lib/format";

const LEVEL_COLORS: Record<string, string> = { INFO: "#a1a1aa", WARNING: "#d97706", ERROR: "#dc2626", CRITICAL: "#9f1239" };

// -- what is going on, in one line ----------------------------------------------------------------------
interface Situation {
  tone: CalloutTone;
  icon: LucideIcon;
  title: string;
  body: string;
  action?: { label: string; to: string };
}

function situation(active: Incident[], pending: number, list: Service[], t: Translate): Situation {
  const awaiting = active.find((i) => i.status === "AWAITING_APPROVAL");
  const failed = active.find((i) => i.status === "FAILED");
  const working = active.filter((i) => i.status === "INVESTIGATING" || i.status === "RESOLVING");
  const unhealthy = list.filter((s) => s.status === "down" || s.status === "degraded");
  const healthy = list.filter((s) => s.status === "healthy").length;
  if (pending > 0 && awaiting) {
    return {
      tone: "warn",
      icon: Hand,
      title: t(pending === 1 ? "home.banner.decide.one" : "home.banner.decide.many", { n: pending }),
      body: t("home.banner.decide.body", { title: incidentTitle(awaiting.title, t) }),
      action: { label: t("home.banner.decide.action"), to: `/incidents/${awaiting.id}` },
    };
  }
  if (failed) {
    return {
      tone: "bad",
      icon: AlertTriangle,
      title: t("home.banner.failed"),
      body: t("home.banner.failed.body", { title: incidentTitle(failed.title, t) }),
      action: { label: t("home.banner.open"), to: `/incidents/${failed.id}` },
    };
  }
  if (working[0]) {
    return {
      tone: "info",
      icon: Loader2,
      title: t(working.length === 1 ? "home.banner.working.one" : "home.banner.working.many", { n: working.length }),
      body: t("home.banner.working.body"),
      action: { label: t("home.banner.follow"), to: `/incidents/${working[0].id}` },
    };
  }
  if (active[0]) {
    return {
      tone: "warn",
      icon: Siren,
      title: t(active.length === 1 ? "home.banner.open.one" : "home.banner.open.many", { n: active.length }),
      body: t("home.banner.open.body"),
      action: { label: t("home.banner.review"), to: active.length === 1 ? `/incidents/${active[0].id}` : "/incidents" },
    };
  }
  if (unhealthy.length > 0) {
    return {
      tone: "warn",
      icon: TriangleAlert,
      title: t("home.banner.watching", { n: unhealthy.length }),
      body: t("home.banner.watching.body", { services: unhealthy.map((s) => s.display_name || s.name).join(", ") }),
    };
  }
  return { tone: "ok", icon: CheckCircle2, title: t("home.banner.ok"), body: t("home.banner.ok.body", { healthy, total: list.length }) };
}

function StatusBanner({ active, pending, list }: { active: Incident[] | undefined; pending: number; list: Service[] | undefined }) {
  const t = useT();
  const navigate = useNavigate();
  if (!active || !list) return <Skeleton className="h-[58px]" />;
  const s = situation(active, pending, list, t);
  return (
    <Callout
      tone={s.tone}
      icon={<s.icon className={cn(s.icon === Loader2 && "animate-spin")} />}
      title={s.title}
      actions={s.action && <Button variant={s.tone === "warn" || s.tone === "bad" ? "primary" : "secondary"} onClick={() => navigate(s.action!.to)}>{s.action.label}</Button>}
    >
      {s.body}
    </Callout>
  );
}

// -- headline numbers ------------------------------------------------------------------------------------
function Stats({ active, pending }: { active: number | undefined; pending: number | undefined }) {
  const t = useT();
  const stats = useQuery({ queryKey: keys.incidentStats, queryFn: () => incidents.stats(24), refetchInterval: 60_000 });
  const st = stats.data;
  const items = [
    { label: t("home.stat.open"), value: active === undefined ? "–" : formatNumber(active) },
    { label: t("home.stat.waiting"), value: pending === undefined ? "–" : formatNumber(pending) },
    { label: t("kpi.mttd"), tip: t("kpi.mttd.tip"), value: formatDuration(st?.mttd_seconds), hint: t("kpi.last24h") },
    { label: t("kpi.mttr"), tip: t("kpi.mttr.tip"), value: formatDuration(st?.mttr_seconds), hint: t("kpi.last24h") },
  ];
  return (
    <dl className="grid grid-cols-2 overflow-hidden rounded-lg border border-border bg-surface-1 lg:grid-cols-4">
      {items.map((item, index) => (
        <div
          key={item.label}
          className={cn(
            "px-4 py-3",
            index % 2 === 1 && "border-l border-border",
            index >= 2 && "border-t border-border lg:border-t-0",
            index === 2 && "lg:border-l",
          )}
        >
          <dt className="flex items-center gap-1 text-xs text-muted">
            {item.label}
            {item.tip && <InfoTip text={item.tip} />}
          </dt>
          <dd className="mt-1 flex items-baseline gap-2">
            <span className="text-xl font-semibold tabular-nums tracking-tight">{item.value}</span>
            {item.hint && <span className="text-xs text-muted">{item.hint}</span>}
          </dd>
        </div>
      ))}
    </dl>
  );
}

// -- open incidents --------------------------------------------------------------------------------------
function OpenIncidents({ query }: { query: { data: { items: Incident[] } | undefined; isPending: boolean; error: unknown; refetch: () => unknown } }) {
  const t = useT();
  const navigate = useNavigate();
  return (
    <Card className="min-w-0">
      <CardHeader title={t("home.incidents.title")} actions={<HeaderLink to="/incidents">{t("common.viewAll")}</HeaderLink>} />
      <QueryView query={query} skeleton={<div className="space-y-2 p-4"><Skeleton className="h-6" /><Skeleton className="h-6" /><Skeleton className="h-6" /></div>}>
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState title={t("home.incidents.empty")} description={t("home.incidents.emptyHint")} />
          ) : (
            <Table>
              <thead>
                <tr>
                  <Th>{t("incidents.col.problem")}</Th>
                  <Th>{t("incidents.severity")}</Th>
                  <Th>{t("incidents.status")}</Th>
                  <Th className="text-right">{t("incidents.col.created")}</Th>
                </tr>
              </thead>
              <tbody>
                {page.items.map((i) => (
                  <tr key={i.id} className="cursor-pointer hover:bg-surface-0" onClick={() => navigate(`/incidents/${i.id}`)}>
                    <Td className="max-w-0 w-full">
                      <Link to={`/incidents/${i.id}`} className="block truncate font-medium text-fg" onClick={(e) => e.stopPropagation()}>
                        {incidentTitle(i.title, t)}
                      </Link>
                      <span className="block truncate text-xs text-muted">
                        <span className="font-mono">{i.key}</span> · {i.affected_services.join(", ")}
                      </span>
                    </Td>
                    <Td><SeverityBadge severity={i.severity} /></Td>
                    <Td><IncidentStatusBadge status={i.status} /></Td>
                    <Td className="whitespace-nowrap text-right text-muted">{timeAgo(i.created_at)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )
        }
      </QueryView>
    </Card>
  );
}

// -- services ---------------------------------------------------------------------------------------------
function ServicesPanel({ list }: { list: Service[] }) {
  const t = useT();
  const customer = list.filter((s) => s.kind === "demo");
  const platform = list.filter((s) => s.kind !== "demo");
  const platformDown = platform.filter((s) => s.status !== "healthy");
  return (
    <Card className="min-w-0">
      <CardHeader title={t("home.services.title")} actions={<HeaderLink to="/services">{t("common.viewAll")}</HeaderLink>} />
      <ul>
        {customer.map((s) => {
          const rate = s.latest_metrics.request_rate;
          const p95 = s.latest_metrics.latency_p95_ms;
          return (
            <li key={s.name} className="border-b border-border last:border-b-0">
              <Link to={`/services?service=${s.name}`} className="flex items-center gap-2.5 px-4 py-2.5 text-[13px] hover:bg-surface-0">
                <Dot tone={serviceTone[s.status] ?? "neutral"} />
                <span className="min-w-0 flex-1 truncate font-medium">{s.name}</span>
                <span className="tabular-nums text-muted" title={t("kpi.requests")}>
                  {typeof rate === "number" ? `${formatNumber(rate, 1)}/s` : "–"}
                </span>
                <span className="w-16 text-right tabular-nums text-muted" title={t("kpi.latency")}>
                  {typeof p95 === "number" ? `${formatNumber(p95)} ms` : "–"}
                </span>
              </Link>
            </li>
          );
        })}
        <li>
          <Link to="/services" className="flex items-center gap-2.5 px-4 py-2.5 text-[13px] text-muted hover:bg-surface-0">
            <Dot tone={platformDown.length === 0 ? "ok" : "warn"} />
            <span className="flex-1">{t("home.services.platform", { ok: platform.length - platformDown.length, total: platform.length })}</span>
          </Link>
        </li>
      </ul>
    </Card>
  );
}

// -- recent activity ---------------------------------------------------------------------------------------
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
  const t = useT();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const feed = useQuery({ queryKey: ["notifications", "feed"], queryFn: () => notificationsApi.inbox({ limit: 8 }) });
  useChannel("notifications", () => void queryClient.invalidateQueries({ queryKey: ["notifications", "feed"] }));
  return (
    <Card>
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
                    className="flex w-full items-baseline gap-3 px-4 py-2 text-left text-[13px] hover:bg-surface-0 disabled:cursor-default disabled:hover:bg-transparent"
                    disabled={!n.incident_id}
                    onClick={() => n.incident_id && navigate(`/incidents/${n.incident_id}`)}
                  >
                    <span className="w-16 shrink-0 font-mono text-xs text-muted" title={timeAgo(n.created_at)}>{formatTime(n.created_at).slice(0, 5)}</span>
                    <Dot tone={ACTIVITY_TONE[n.type] ?? "neutral"} className="translate-y-[-1px]" />
                    <span className="min-w-0 flex-1 truncate">
                      <span className="text-fg">{humanizeActions(n.title, t)}</span>
                      <span className="text-muted"> · {humanizeActions(n.body, t)}</span>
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
            <dd className="font-medium tabular-nums">{n.value}</dd>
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
    queryKey: keys.approvals({ status: "pending", limit: 1 }),
    queryFn: () => approvals.list({ status: "pending", limit: 1 }),
  });
  const serviceList = useQuery({ queryKey: keys.services, queryFn: services.list, refetchInterval: 30_000 });
  const demoServices = (serviceList.data ?? []).filter((s) => s.kind === "demo").map((s) => s.name);

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold tracking-tight">{t("home.title")}</h1>
      <StatusBanner active={active.data?.items} pending={pending.data?.total ?? 0} list={serviceList.data} />
      <Stats active={active.data?.total} pending={pending.data?.total} />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
        <OpenIncidents query={active} />
        <QueryView query={serviceList} skeleton={<Skeleton className="h-64" />}>
          {(list) => <ServicesPanel list={list} />}
        </QueryView>
      </div>
      <RecentActivity />
      <Collapsible title={t("home.technical.title")} hint={t("home.technical.hint")} lazy>
        <Metrics demoServices={demoServices} />
      </Collapsible>
    </div>
  );
}

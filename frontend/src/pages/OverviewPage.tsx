import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  BellRing,
  Bot,
  CheckCircle2,
  ChevronRight,
  Eye,
  Hand,
  type LucideIcon,
  ShieldCheck,
  Siren,
  Sparkles,
  Wrench,
  X,
} from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { agent, approvals, incidents, keys, logs, notifications as notificationsApi, services } from "@/api/endpoints";
import type { Incident, Notification, Service } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { KpiCard, StackedBars, TimeSeriesChart } from "@/components/charts";
import { DependencyGraph } from "@/components/DependencyGraph";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  type CalloutTone,
  Collapsible,
  EmptyState,
  ErrorState,
  IconTile,
  InfoTip,
  QueryView,
  RadialGauge,
  Skeleton,
  Sparkline,
  StatusOrb,
  Stepper,
} from "@/components/ui";
import { serviceTone } from "@/components/badges";
import { useChannel, useLiveInvalidate } from "@/hooks/useLive";
import { type Translate, useT } from "@/i18n";
import { cn } from "@/lib/cn";
import { formatCompact, formatDuration, formatNumber, formatPercent, formatTime, timeAgo } from "@/lib/format";
import { incidentSteps, SERVICE_STATUS_KEYS, SEVERITY_KEYS, stageIndex, STATUS_KEYS } from "@/lib/narrative";

const LEVEL_COLORS: Record<string, string> = { INFO: "#6366f1", WARNING: "#f59e0b", ERROR: "#ef4444", CRITICAL: "#e11d48" };
const INTRO_KEY = "agentops.intro.dismissed";

// -- what is going on, in one sentence ------------------------------------------------------------------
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
      body: t("home.banner.decide.body", { title: awaiting.title }),
      action: { label: t("home.banner.decide.action"), to: `/incidents/${awaiting.id}` },
    };
  }
  if (failed) {
    return {
      tone: "bad",
      icon: AlertTriangle,
      title: t("home.banner.failed"),
      body: t("home.banner.failed.body", { title: failed.title }),
      action: { label: t("home.banner.open"), to: `/incidents/${failed.id}` },
    };
  }
  if (working[0]) {
    return {
      tone: "info",
      icon: Bot,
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
      icon: Eye,
      title: t("home.banner.watching", { n: unhealthy.length }),
      body: t("home.banner.watching.body", { services: unhealthy.map((s) => s.display_name || s.name).join(", ") }),
    };
  }
  return { tone: "ok", icon: CheckCircle2, title: t("home.banner.ok"), body: t("home.banner.ok.body", { healthy, total: list.length }) };
}

function greeting(t: Translate, name: string): string {
  const hour = new Date().getHours();
  const key = hour < 12 ? "home.greeting.morning" : hour < 18 ? "home.greeting.afternoon" : "home.greeting.evening";
  return t(key, { name });
}

function Hero({ active, pending, list }: { active: Incident[] | undefined; pending: number; list: Service[] | undefined }) {
  const t = useT();
  const navigate = useNavigate();
  const { user } = useAuth();
  const stats = useQuery({ queryKey: keys.incidentStats, queryFn: () => incidents.stats(24), refetchInterval: 60_000 });
  const usage = useQuery({ queryKey: keys.usage(7), queryFn: () => agent.usage(7) });
  const loading = !active || !list;
  const s = loading ? null : situation(active, pending, list, t);
  const total = list?.length ?? 0;
  const healthy = list?.filter((x) => x.status === "healthy").length ?? 0;
  const firstName = (user?.full_name || user?.email || "").split(/[ @]/)[0] ?? "";
  const gaugeTone = loading ? "brand" : healthy === total ? "ok" : healthy >= total * 0.75 ? "warn" : "bad";
  const st = stats.data;
  return (
    <section className="card-shadow mesh relative overflow-hidden rounded-3xl border border-border bg-surface-1 p-6 sm:p-8 animate-fade-up">
      <div className="grid items-center gap-8 lg:grid-cols-[1fr_auto]">
        <div className="flex flex-col gap-5 sm:flex-row sm:items-start">
          {s ? (
            <StatusOrb tone={s.tone}>
              <s.icon className="size-7" />
            </StatusOrb>
          ) : (
            <Skeleton className="size-16 shrink-0 rounded-full" />
          )}
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium text-muted">{greeting(t, firstName)}</p>
            {s ? (
              <>
                <h2 className="mt-1 text-2xl font-semibold tracking-tight sm:text-3xl">{s.title}</h2>
                <p className="mt-2 max-w-2xl text-[15px] leading-relaxed text-muted">{s.body}</p>
                {s.action && (
                  <Button size="lg" variant="primary" className="mt-5" onClick={() => navigate(s.action!.to)}>
                    {s.action.label}
                    <ChevronRight className="size-4" />
                  </Button>
                )}
              </>
            ) : (
              <div aria-hidden>
                <Skeleton className="mt-2 h-8 w-2/3" />
                <Skeleton className="mt-3 h-5 w-full max-w-xl" />
                <Skeleton className="mt-2 h-5 w-1/2" />
              </div>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-6 lg:flex-nowrap">
          <RadialGauge
            value={healthy}
            max={total || 1}
            tone={gaugeTone}
            label={loading ? "–" : `${healthy}/${total}`}
            sublabel={t("home.hero.healthy")}
          />
          <dl className="grid min-w-52 gap-3">
            {[
              { label: t("kpi.mttd"), tip: t("kpi.mttd.tip"), value: formatDuration(st?.mttd_seconds) },
              { label: t("kpi.mttr"), tip: t("kpi.mttr.tip"), value: formatDuration(st?.mttr_seconds) },
              { label: t("kpi.investigations"), tip: t("kpi.investigations.tip"), value: formatNumber(usage.data?.runs) },
            ].map((item) => (
              <div key={item.label} className="flex items-center justify-between gap-6 rounded-xl border border-border bg-surface-1/70 px-4 py-2.5">
                <dt className="flex items-center gap-1 text-sm text-muted">
                  {item.label} <InfoTip text={item.tip} />
                </dt>
                <dd className="text-lg font-semibold tabular-nums">{item.value}</dd>
              </div>
            ))}
          </dl>
        </div>
      </div>
    </section>
  );
}

// -- what just happened ---------------------------------------------------------------------------------
const ACTIVITY_ICON: Record<string, { icon: LucideIcon; tone: "brand" | "ok" | "warn" | "bad" | "neutral" }> = {
  "incident.created": { icon: Siren, tone: "bad" },
  "incident.escalated": { icon: AlertTriangle, tone: "bad" },
  "incident.failed": { icon: AlertTriangle, tone: "bad" },
  "incident.resolved": { icon: CheckCircle2, tone: "ok" },
  "approval.requested": { icon: Hand, tone: "warn" },
  "approval.decided": { icon: ShieldCheck, tone: "brand" },
  "remediation.executed": { icon: Wrench, tone: "ok" },
  "remediation.failed": { icon: Wrench, tone: "bad" },
};

function LiveActivity() {
  const t = useT();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const feed = useQuery({ queryKey: ["notifications", "feed"], queryFn: () => notificationsApi.inbox({ limit: 7 }) });
  useChannel("notifications", () => void queryClient.invalidateQueries({ queryKey: ["notifications", "feed"] }));
  return (
    <Card className="flex h-full flex-col">
      <CardHeader
        title={
          <span className="flex items-center gap-2">
            <span className="relative flex size-2.5">
              <span className="absolute inline-flex size-full animate-ping rounded-full bg-ok opacity-60" />
              <span className="relative inline-flex size-2.5 rounded-full bg-ok" />
            </span>
            {t("home.activity.title")}
          </span>
        }
        description={t("home.activity.description")}
      />
      <QueryView query={feed} skeleton={<Skeleton className="m-6 h-48" />}>
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState title={t("home.activity.empty")} description={t("home.activity.emptyHint")} />
          ) : (
            <ol className="relative flex-1 px-4 py-3">
              {page.items.map((n: Notification, index: number) => {
                const look = ACTIVITY_ICON[n.type] ?? { icon: BellRing, tone: "neutral" as const };
                return (
                  <li key={n.id} className="animate-fade-up" style={{ animationDelay: `${index * 50}ms` }}>
                    <button
                      className="flex w-full gap-3 rounded-xl px-2 py-2.5 text-left transition-colors hover:bg-surface-2"
                      onClick={() => n.incident_id && navigate(`/incidents/${n.incident_id}`)}
                    >
                      <IconTile tone={look.tone} className="size-9">
                        <look.icon className="size-4" />
                      </IconTile>
                      <span className="min-w-0 flex-1">
                        <span className="line-clamp-1 text-sm font-medium">{n.title}</span>
                        <span className="line-clamp-1 text-xs text-muted">{n.body}</span>
                      </span>
                      <span className="shrink-0 pt-0.5 text-xs text-muted">{timeAgo(n.created_at)}</span>
                    </button>
                  </li>
                );
              })}
            </ol>
          )
        }
      </QueryView>
    </Card>
  );
}

// -- incidents and services ------------------------------------------------------------------------------
const SEVERITY_BAR: Record<string, string> = { low: "bg-info", medium: "bg-warn", high: "bg-bad", critical: "bg-critical" };

function IncidentRow({ incident, t, index }: { incident: Incident; t: Translate; index: number }) {
  const awaiting = incident.status === "AWAITING_APPROVAL";
  return (
    <li className="animate-fade-up" style={{ animationDelay: `${index * 60}ms` }}>
      <Link to={`/incidents/${incident.id}`} className="group relative block py-4 pl-7 pr-6 transition-colors hover:bg-surface-2/70">
        <span className={cn("absolute bottom-4 left-0 top-4 w-1 rounded-r-full", SEVERITY_BAR[incident.severity])} aria-hidden />
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[15px] font-medium">{incident.title}</span>
              {awaiting && <Badge tone="warn">{t("home.needsDecision")}</Badge>}
            </div>
            <p className="mt-0.5 text-sm text-muted">
              {incident.affected_services.join(", ")} · {t(SEVERITY_KEYS[incident.severity])} · {timeAgo(incident.created_at)}
            </p>
            <div className="mt-3 max-w-md">
              <Stepper steps={incidentSteps(t)} current={stageIndex(incident.status)} failed={incident.status === "FAILED"} compact />
              <p className="mt-1.5 text-xs font-medium text-muted">{t(STATUS_KEYS[incident.status])}</p>
            </div>
          </div>
          <ChevronRight className="mt-1 size-5 shrink-0 text-muted transition-transform group-hover:translate-x-0.5" aria-hidden />
        </div>
      </Link>
    </li>
  );
}

function ServiceTiles({ list }: { list: Service[] }) {
  const t = useT();
  const customer = list.filter((s) => s.kind === "demo");
  const platform = list.filter((s) => s.kind !== "demo");
  const platformOk = platform.filter((s) => s.status === "healthy").length;
  const series = useQueries({
    queries: customer.map((s) => ({
      queryKey: keys.series(s.name, "request_rate", 60),
      queryFn: () => services.series(s.name, "request_rate", 60, 60),
      refetchInterval: 30_000,
    })),
  });
  return (
    <Card>
      <CardHeader
        title={t("home.services.title")}
        description={t("home.services.description")}
        actions={<Link to="/services" className="text-sm font-medium text-accent hover:underline">{t("common.viewAll")}</Link>}
      />
      <div className="grid gap-3 p-4 sm:grid-cols-2 xl:grid-cols-4">
        {customer.map((s, i) => {
          const tone = serviceTone[s.status] ?? "neutral";
          const orb: CalloutTone = tone === "ok" ? "ok" : tone === "warn" ? "warn" : tone === "bad" ? "bad" : "neutral";
          const points = series[i]?.data?.points.map((p) => p.value) ?? [];
          const rate = s.latest_metrics.request_rate;
          return (
            <Link key={s.name} to={`/services?service=${s.name}`} className="lift rounded-2xl border border-border bg-surface-1 p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-[15px] font-medium">{s.display_name || s.name}</span>
                <span className={cn("flex items-center gap-1.5 text-xs font-medium", orb === "ok" ? "text-ok" : orb === "warn" ? "text-warn" : orb === "bad" ? "text-bad" : "text-muted")}>
                  <StatusOrb tone={orb} size="sm" />
                  {t(SERVICE_STATUS_KEYS[s.status])}
                </span>
              </div>
              <Sparkline values={points} tone={orb === "ok" || orb === "neutral" ? "brand" : orb} className="mt-3" />
              <p className="mt-1 text-xs text-muted">
                {typeof rate === "number" ? t("home.services.rate", { n: formatNumber(rate, 1) }) : t("common.unavailable")}
              </p>
            </Link>
          );
        })}
      </div>
      <Link to="/services" className="flex items-center justify-between border-t border-border px-6 py-3 text-sm text-muted hover:bg-surface-2">
        <span className="flex items-center gap-2">
          <Activity className="size-4" aria-hidden />
          {t("home.services.platform", { ok: platformOk, total: platform.length })}
        </span>
        <ChevronRight className="size-4" aria-hidden />
      </Link>
    </Card>
  );
}

// -- how the platform works, for first-time visitors ---------------------------------------------------
function HowItWorks() {
  const t = useT();
  const [hidden, setHidden] = useState(() => localStorage.getItem(INTRO_KEY) === "1");
  if (hidden) return null;
  const steps = [
    { icon: Eye, title: t("intro.watch.title"), body: t("intro.watch.body") },
    { icon: BellRing, title: t("intro.detect.title"), body: t("intro.detect.body") },
    { icon: Sparkles, title: t("intro.investigate.title"), body: t("intro.investigate.body") },
    { icon: ShieldCheck, title: t("intro.approve.title"), body: t("intro.approve.body") },
  ];
  return (
    <Card className="relative p-6 animate-fade-up">
      <button
        className="absolute right-4 top-4 rounded-lg p-1.5 text-muted hover:bg-surface-2 hover:text-fg"
        aria-label={t("intro.dismiss")}
        title={t("intro.dismiss")}
        onClick={() => {
          localStorage.setItem(INTRO_KEY, "1");
          setHidden(true);
        }}
      >
        <X className="size-4" />
      </button>
      <h2 className="text-base font-semibold">{t("intro.title")}</h2>
      <ol className="relative mt-5 grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
        <span className="bg-brand absolute left-5 right-5 top-5 hidden h-0.5 opacity-30 lg:block" aria-hidden />
        {steps.map((step, index) => (
          <li key={step.title} className="relative">
            <span className="bg-brand relative flex size-10 items-center justify-center rounded-full text-white shadow-[0_8px_20px_-8px_rgba(79,70,229,0.7)]">
              <step.icon className="size-[18px]" aria-hidden />
            </span>
            <p className="mt-3 text-[15px] font-semibold">
              <span className="text-muted">{index + 1}. </span>
              {step.title}
            </p>
            <p className="mt-1 text-sm leading-relaxed text-muted">{step.body}</p>
          </li>
        ))}
      </ol>
    </Card>
  );
}

// -- technical charts, collapsed by default -------------------------------------------------------------
function TechnicalCharts({ demoServices }: { demoServices: string[] }) {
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
  return (
    <>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiCard label={t("kpi.errorRate")} loading={summary.isPending} value={formatPercent(s?.error_rate)} hint={t("kpi.errorRate.hint")} />
        <KpiCard label={t("kpi.latency")} loading={summary.isPending} value={s?.avg_latency_p95_ms != null ? `${formatNumber(s.avg_latency_p95_ms)} ms` : "–"} hint={t("kpi.latency.hint")} />
        <KpiCard label={t("kpi.requests")} loading={summary.isPending} value={s ? `${formatNumber(s.request_rate, 1)}/s` : "–"} hint={t("kpi.requests.hint")} />
        <KpiCard label={t("kpi.tokens")} loading={usage.isPending} value={formatCompact(usage.data?.total_tokens)} hint={usage.data?.estimated ? t("kpi.tokens.estimated") : t("kpi.tokens.hint")} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader title={t("chart.errorRate.title")} description={t("chart.errorRate.description")} />
          <div className="p-4">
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
          <div className="p-4">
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
          <div className="p-4">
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
          <div className="p-4">
            <QueryView query={topology} skeleton={<Skeleton className="h-48" />}>
              {(topo) => <DependencyGraph topology={topo} onSelect={(id) => navigate(`/services?service=${id}`)} />}
            </QueryView>
          </div>
        </Card>
      </div>
    </>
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
    <div className="space-y-6">
      <h1 className="sr-only">{t("home.title")}</h1>
      <Hero active={active.data?.items} pending={pending.data?.total ?? 0} list={serviceList.data} />
      <HowItWorks />
      <div className="grid gap-6 lg:grid-cols-5">
        <Card className="lg:col-span-3">
          <CardHeader
            title={t("home.incidents.title")}
            description={t("home.incidents.description")}
            actions={<Link to="/incidents" className="text-sm font-medium text-accent hover:underline">{t("common.viewAll")}</Link>}
          />
          <div className="min-h-60">
          <QueryView query={active} skeleton={<Skeleton className="m-6 h-48" />}>
            {(page) =>
              page.items.length === 0 ? (
                <div className="flex flex-col items-center gap-3 px-6 py-12 text-center">
                  <IconTile tone="ok" className="size-12 rounded-2xl"><CheckCircle2 className="size-6" /></IconTile>
                  <p className="text-[15px] font-medium">{t("home.incidents.empty")}</p>
                  <p className="max-w-sm text-sm text-muted">{t("home.incidents.emptyHint")}</p>
                </div>
              ) : (
                <ul className="divide-y divide-border/60">{page.items.map((i, index) => <IncidentRow key={i.id} incident={i} t={t} index={index} />)}</ul>
              )
            }
          </QueryView>
          </div>
        </Card>
        <div className="lg:col-span-2">
          <LiveActivity />
        </div>
      </div>
      <QueryView query={serviceList} skeleton={<Skeleton className="h-72 rounded-2xl" />}>
        {(list) => <ServiceTiles list={list} />}
      </QueryView>
      <Collapsible title={t("home.technical.title")} hint={t("home.technical.hint")} lazy>
        <TechnicalCharts demoServices={demoServices} />
      </Collapsible>
    </div>
  );
}

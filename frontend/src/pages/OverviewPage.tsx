import { useQueries, useQuery } from "@tanstack/react-query";
import { AlertTriangle, BellRing, Bot, CheckCircle2, ChevronRight, Eye, Hand, ShieldCheck, Siren, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { agent, approvals, incidents, keys, logs, services } from "@/api/endpoints";
import type { Incident, Service } from "@/api/types";
import { KpiCard, StackedBars, TimeSeriesChart } from "@/components/charts";
import { DependencyGraph } from "@/components/DependencyGraph";
import {
  Badge,
  Button,
  Callout,
  Card,
  CardHeader,
  Collapsible,
  Dot,
  EmptyState,
  ErrorState,
  InfoTip,
  PageHeader,
  QueryView,
  Skeleton,
  Stepper,
} from "@/components/ui";
import { serviceTone } from "@/components/badges";
import { useLiveInvalidate } from "@/hooks/useLive";
import { type Translate, useT } from "@/i18n";
import { formatCompact, formatDuration, formatNumber, formatPercent, formatTime, timeAgo } from "@/lib/format";
import { incidentSteps, SERVICE_STATUS_KEYS, SEVERITY_KEYS, stageIndex, STATUS_KEYS } from "@/lib/narrative";

const LEVEL_COLORS: Record<string, string> = { INFO: "#3b82f6", WARNING: "#f59e0b", ERROR: "#ef4444", CRITICAL: "#e11d48" };
const INTRO_KEY = "agentops.intro.dismissed";

// -- the one-sentence answer to "is everything OK?" --------------------------------------------------
function StatusBanner({ active, pending, serviceList }: { active: Incident[] | undefined; pending: number; serviceList: Service[] | undefined }) {
  const t = useT();
  const navigate = useNavigate();
  if (!active || !serviceList) return <Skeleton className="h-24 rounded-2xl" />;
  const awaiting = active.find((i) => i.status === "AWAITING_APPROVAL");
  const failed = active.find((i) => i.status === "FAILED");
  const unhealthy = serviceList.filter((s) => s.status === "down" || s.status === "degraded");
  const healthy = serviceList.filter((s) => s.status === "healthy").length;

  if (pending > 0 && awaiting) {
    return (
      <Callout
        tone="warn"
        icon={<Hand className="size-5" />}
        title={t(pending === 1 ? "home.banner.decide.one" : "home.banner.decide.many", { n: pending })}
        actions={<Button size="lg" variant="primary" onClick={() => navigate(`/incidents/${awaiting.id}`)}>{t("home.banner.decide.action")}</Button>}
      >
        {t("home.banner.decide.body", { title: awaiting.title })}
      </Callout>
    );
  }
  if (failed) {
    return (
      <Callout
        tone="bad"
        icon={<AlertTriangle className="size-5" />}
        title={t("home.banner.failed")}
        actions={<Button size="lg" onClick={() => navigate(`/incidents/${failed.id}`)}>{t("home.banner.open")}</Button>}
      >
        {t("home.banner.failed.body", { title: failed.title })}
      </Callout>
    );
  }
  const working = active.find((i) => i.status === "INVESTIGATING" || i.status === "RESOLVING");
  if (working) {
    const n = active.filter((i) => i.status === "INVESTIGATING" || i.status === "RESOLVING").length;
    return (
      <Callout
        tone="info"
        icon={<Bot className="size-5" />}
        title={t(n === 1 ? "home.banner.working.one" : "home.banner.working.many", { n })}
        actions={<Button size="lg" onClick={() => navigate(`/incidents/${working.id}`)}>{t("home.banner.follow")}</Button>}
      >
        {t("home.banner.working.body")}
      </Callout>
    );
  }
  const first = active[0];
  if (first) {
    return (
      <Callout
        tone="warn"
        icon={<Siren className="size-5" />}
        title={t(active.length === 1 ? "home.banner.open.one" : "home.banner.open.many", { n: active.length })}
        actions={<Button size="lg" onClick={() => navigate(active.length === 1 ? `/incidents/${first.id}` : "/incidents")}>{t("home.banner.review")}</Button>}
      >
        {t("home.banner.open.body")}
      </Callout>
    );
  }
  if (unhealthy.length > 0) {
    return (
      <Callout tone="warn" icon={<Eye className="size-5" />} title={t("home.banner.watching", { n: unhealthy.length })}>
        {t("home.banner.watching.body", { services: unhealthy.map((s) => s.display_name || s.name).join(", ") })}
      </Callout>
    );
  }
  return (
    <Callout tone="ok" icon={<CheckCircle2 className="size-5" />} title={t("home.banner.ok")}>
      {t("home.banner.ok.body", { healthy, total: serviceList.length })}
    </Callout>
  );
}

// -- how the platform works, for first-time visitors -------------------------------------------------
function HowItWorks() {
  const t = useT();
  const [hidden, setHidden] = useState(() => localStorage.getItem(INTRO_KEY) === "1");
  if (hidden) return null;
  const steps = [
    { icon: Eye, title: t("intro.watch.title"), body: t("intro.watch.body") },
    { icon: BellRing, title: t("intro.detect.title"), body: t("intro.detect.body") },
    { icon: Bot, title: t("intro.investigate.title"), body: t("intro.investigate.body") },
    { icon: ShieldCheck, title: t("intro.approve.title"), body: t("intro.approve.body") },
  ];
  return (
    <Card className="relative p-6">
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
      <ol className="mt-4 grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
        {steps.map((step, index) => (
          <li key={step.title} className="flex gap-3">
            <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-accent/10 text-accent">
              <step.icon className="size-[18px]" aria-hidden />
            </span>
            <div>
              <p className="text-[15px] font-medium">
                <span className="text-muted">{index + 1}. </span>
                {step.title}
              </p>
              <p className="mt-0.5 text-sm leading-relaxed text-muted">{step.body}</p>
            </div>
          </li>
        ))}
      </ol>
    </Card>
  );
}

// -- incidents and services --------------------------------------------------------------------------
function IncidentRow({ incident, t }: { incident: Incident; t: Translate }) {
  const awaiting = incident.status === "AWAITING_APPROVAL";
  return (
    <li>
      <Link to={`/incidents/${incident.id}`} className="block px-6 py-4 transition-colors hover:bg-surface-2">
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
          <ChevronRight className="mt-1 size-5 shrink-0 text-muted" aria-hidden />
        </div>
      </Link>
    </li>
  );
}

function ServiceHealth({ list, t }: { list: Service[]; t: Translate }) {
  const customer = list.filter((s) => s.kind === "demo");
  const platform = list.filter((s) => s.kind !== "demo");
  const platformOk = platform.filter((s) => s.status === "healthy").length;
  return (
    <Card>
      <CardHeader title={t("home.services.title")} description={t("home.services.description")} />
      <ul className="divide-y divide-border/60">
        {customer.map((s) => (
          <li key={s.name}>
            <Link to={`/services?service=${s.name}`} className="flex items-center gap-3 px-6 py-3 hover:bg-surface-2">
              <Dot tone={serviceTone[s.status] ?? "neutral"} />
              <span className="flex-1 text-[15px]">{s.display_name || s.name}</span>
              <span className="text-sm text-muted">{t(SERVICE_STATUS_KEYS[s.status])}</span>
            </Link>
          </li>
        ))}
      </ul>
      <Link to="/services" className="flex items-center justify-between border-t border-border px-6 py-3 text-sm text-muted hover:bg-surface-2">
        <span>{t("home.services.platform", { ok: platformOk, total: platform.length })}</span>
        <ChevronRight className="size-4" aria-hidden />
      </Link>
    </Card>
  );
}

// -- technical charts, collapsed by default ----------------------------------------------------------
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

function TechnicalDetails({ demoServices }: { demoServices: string[] }) {
  const t = useT();
  return (
    <Collapsible title={t("home.technical.title")} hint={t("home.technical.hint")} className="mt-8" lazy>
      <TechnicalCharts demoServices={demoServices} />
    </Collapsible>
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
  const stats = useQuery({ queryKey: keys.incidentStats, queryFn: () => incidents.stats(24), refetchInterval: 60_000 });
  const usage = useQuery({ queryKey: keys.usage(7), queryFn: () => agent.usage(7) });
  const active = useQuery({
    queryKey: keys.incidents({ active: true, limit: 10 }),
    queryFn: () => incidents.search({ active: true, limit: 10 }),
  });
  const pending = useQuery({
    queryKey: keys.approvals({ status: "pending", limit: 1 }),
    queryFn: () => approvals.list({ status: "pending", limit: 1 }),
  });
  const serviceList = useQuery({ queryKey: keys.services, queryFn: services.list, refetchInterval: 30_000 });
  const st = stats.data;
  const demoServices = (serviceList.data ?? []).filter((s) => s.kind === "demo").map((s) => s.name);

  return (
    <>
      <PageHeader title={t("home.title")} description={t("home.description")} />
      <div className="space-y-6">
        <StatusBanner active={active.data?.items} pending={pending.data?.total ?? 0} serviceList={serviceList.data} />
        <HowItWorks />
        <div className="grid gap-6 lg:grid-cols-3">
          <Card className="lg:col-span-2">
            <CardHeader
              title={t("home.incidents.title")}
              description={t("home.incidents.description")}
              actions={<Link to="/incidents" className="text-sm font-medium text-accent hover:underline">{t("common.viewAll")}</Link>}
            />
            <QueryView query={active} skeleton={<Skeleton className="m-6 h-32" />}>
              {(page) =>
                page.items.length === 0 ? (
                  <EmptyState title={t("home.incidents.empty")} description={t("home.incidents.emptyHint")} />
                ) : (
                  <ul className="divide-y divide-border/60">{page.items.map((i) => <IncidentRow key={i.id} incident={i} t={t} />)}</ul>
                )
              }
            </QueryView>
          </Card>
          <QueryView query={serviceList} skeleton={<Skeleton className="h-72 rounded-2xl" />}>
            {(list) => <ServiceHealth list={list} t={t} />}
          </QueryView>
        </div>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <KpiCard
            label={<>{t("kpi.active")} <InfoTip text={t("kpi.active.tip")} /></>}
            icon={<Siren className="size-4" />}
            loading={stats.isPending}
            value={formatNumber(st?.active_total)}
            tone={st && st.active_total > 0 ? "bad" : "ok"}
            hint={st ? t("kpi.active.hint", { opened: st.created_in_window, resolved: st.resolved_in_window }) : undefined}
          />
          <KpiCard
            label={<>{t("kpi.mttd")} <InfoTip text={t("kpi.mttd.tip")} /></>}
            loading={stats.isPending}
            value={formatDuration(st?.mttd_seconds)}
            hint={t("kpi.last24h")}
          />
          <KpiCard
            label={<>{t("kpi.mttr")} <InfoTip text={t("kpi.mttr.tip")} /></>}
            loading={stats.isPending}
            value={formatDuration(st?.mttr_seconds)}
            hint={t("kpi.last24h")}
          />
          <KpiCard
            label={<>{t("kpi.investigations")} <InfoTip text={t("kpi.investigations.tip")} /></>}
            icon={<Bot className="size-4" />}
            loading={usage.isPending}
            value={formatNumber(usage.data?.runs)}
            hint={usage.data ? t("kpi.investigations.hint", { avg: formatDuration(usage.data.avg_duration_seconds) }) : undefined}
          />
        </div>
      </div>
      <TechnicalDetails demoServices={demoServices} />
    </>
  );
}

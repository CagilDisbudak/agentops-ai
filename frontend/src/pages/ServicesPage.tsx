import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { Zap, ZapOff } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router";

import { demo, keys, services } from "@/api/endpoints";
import type { DemoService, MetricName, Service } from "@/api/types";
import { ServiceStatusBadge } from "@/components/badges";
import { TimeSeriesChart } from "@/components/charts";
import { DependencyGraph } from "@/components/DependencyGraph";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  Dialog,
  EmptyState,
  Field,
  InlineError,
  Input,
  PageHeader,
  QueryView,
  Select,
  Skeleton,
} from "@/components/ui";
import { useAuth } from "@/auth/AuthContext";
import { useLiveInvalidate } from "@/hooks/useLive";
import { cn } from "@/lib/cn";
import { formatDateTime, formatNumber, formatPercent, timeAgo, timeUntil } from "@/lib/format";
import { P } from "@/lib/permissions";
import { type MessageKey, type Translate, useT } from "@/i18n";

const CHARTS: { metric: MetricName; label: MessageKey; format: (v: number) => string }[] = [
  { metric: "request_rate", label: "services.chart.requests", format: (v) => v.toFixed(2) },
  { metric: "error_rate", label: "services.chart.errors", format: (v) => formatPercent(v, 0) },
  { metric: "latency_p95_ms", label: "services.chart.latency", format: (v) => v.toFixed(0) },
  { metric: "cpu_percent", label: "services.chart.cpu", format: (v) => v.toFixed(0) },
  { metric: "memory_mb", label: "services.chart.memory", format: (v) => v.toFixed(0) },
  { metric: "consumer_lag", label: "services.chart.lag", format: (v) => v.toFixed(0) },
];

const faultName = (type: string, t: Translate) => t(`fault.${type}` as MessageKey);
const faultHelp = (type: string, t: Translate) => t(`fault.${type}.help` as MessageKey);

function metric(service: Service, key: string): string {
  const value = service.latest_metrics[key];
  if (value === null || value === undefined || typeof value === "boolean") return "–";
  return key === "error_rate" ? formatPercent(value) : formatNumber(value, 1);
}

function FaultDialog({ target, onClose }: { target: DemoService; onClose: () => void }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [type, setType] = useState(target.supported[0] ?? "");
  const [duration, setDuration] = useState("120");
  const [errorRate, setErrorRate] = useState("0.5");
  const [latency, setLatency] = useState("1500");
  const inject = useMutation({
    mutationFn: () =>
      demo.inject(target.service, {
        type,
        duration_seconds: duration ? Number(duration) : undefined,
        error_rate: type === "http_500" ? Number(errorRate) : undefined,
        latency_ms: type === "latency" ? Number(latency) : undefined,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.demo });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("fault.dialog.title", { service: target.service })}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="danger" loading={inject.isPending} onClick={() => inject.mutate()} disabled={!type}>{t("fault.inject")}</Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={t("fault.field")}>
          {(id) => (
            <Select id={id} value={type} onChange={(e) => setType(e.target.value)}>
              {target.supported.map((f) => <option key={f} value={f}>{faultName(f, t)}</option>)}
            </Select>
          )}
        </Field>
        {type && <p className="text-sm text-muted">{faultHelp(type, t)}</p>}
        {type !== "crash" && (
          <Field label={t("fault.duration")} hint={t("fault.duration.hint")}>
            {(id) => <Input id={id} type="number" min={5} max={3600} value={duration} onChange={(e) => setDuration(e.target.value)} />}
          </Field>
        )}
        {type === "http_500" && (
          <Field label={t("fault.errorRate")}>
            {(id) => <Input id={id} type="number" step="0.05" min={0.05} max={1} value={errorRate} onChange={(e) => setErrorRate(e.target.value)} />}
          </Field>
        )}
        {type === "latency" && (
          <Field label={t("fault.latencyField")}>
            {(id) => <Input id={id} type="number" min={50} max={30000} value={latency} onChange={(e) => setLatency(e.target.value)} />}
          </Field>
        )}
        <InlineError error={inject.error} />
      </div>
    </Dialog>
  );
}

function FaultPanel() {
  const t = useT();
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [target, setTarget] = useState<DemoService | null>(null);
  const state = useQuery({ queryKey: keys.demo, queryFn: demo.services, refetchInterval: 10_000 });
  const clear = useMutation({
    mutationFn: (service: string) => demo.clear(service),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.demo }),
  });
  const allowed = can(P.demoFaults);
  return (
    <Card>
      <CardHeader
        title={t("fault.panel.title")}
        description={allowed ? t("fault.panel.description") : t("fault.panel.notAllowed")}
      />
      <QueryView query={state} skeleton={<Skeleton className="m-4 h-32" />}>
        {(rows) => (
          <ul className="divide-y divide-border/60">
            {rows.map((row) => (
              <li key={row.service} className="flex flex-wrap items-center gap-3 px-5 py-3">
                <span className="w-40 text-sm font-medium">{row.service}</span>
                <span className="flex flex-1 flex-wrap gap-1.5">
                  {!row.reachable && <Badge tone="bad">{t("fault.unreachable", { error: row.error ?? "" })}</Badge>}
                  {row.reachable && row.faults.length === 0 && <span className="text-sm text-muted">{t("fault.none")}</span>}
                  {row.faults.map((f) => (
                    <Badge key={f.type} tone="critical" title={formatDateTime(f.activated_at)}>
                      {faultName(f.type, t)}{f.expires_at ? ` · ${t("fault.clears", { when: timeUntil(f.expires_at) })}` : ""}
                    </Badge>
                  ))}
                </span>
                <div className="flex gap-2">
                  <Button size="sm" variant="danger" icon={<Zap className="size-3.5" />} disabled={!allowed || !row.reachable} onClick={() => setTarget(row)}>
                    {t("fault.injectShort")}
                  </Button>
                  <Button size="sm" icon={<ZapOff className="size-3.5" />} disabled={!allowed || !row.faults.length} loading={clear.isPending && clear.variables === row.service} onClick={() => clear.mutate(row.service)}>
                    {t("fault.clear")}
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </QueryView>
      {clear.error && <div className="px-5 pb-4"><InlineError error={clear.error} /></div>}
      {target && <FaultDialog target={target} onClose={() => setTarget(null)} />}
    </Card>
  );
}

function ServiceDetail({ service }: { service: Service }) {
  const t = useT();
  const [minutes, setMinutes] = useState(60);
  const charts = useQueries({
    queries: CHARTS.map((c) => ({
      queryKey: keys.series(service.name, c.metric, minutes),
      queryFn: () => services.series(service.name, c.metric, minutes, minutes > 180 ? 300 : 60),
      refetchInterval: 30_000,
    })),
  });
  return (
    <Card>
      <CardHeader
        title={service.display_name || service.name}
        description={service.status_reason ?? t("services.kindUrl", { kind: service.kind === "demo" ? t("services.kind.demo") : t("services.kind.platform"), url: service.base_url })}
        actions={
          <>
            <ServiceStatusBadge status={service.status} />
            <Select aria-label={t("services.window")} className="h-8 w-36 text-sm" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
              <option value={15}>{t("services.window.15m")}</option>
              <option value={60}>{t("services.window.1h")}</option>
              <option value={360}>{t("services.window.6h")}</option>
              <option value={1440}>{t("services.window.24h")}</option>
            </Select>
          </>
        }
      />
      <div className="grid gap-4 p-4 md:grid-cols-2">
        {CHARTS.map((c, i) => {
          const q = charts[i];
          return (
            <div key={c.metric}>
              <p className="mb-1 text-sm text-muted">{t(c.label)}</p>
              {!q || q.isPending ? (
                <Skeleton className="h-44" />
              ) : q.error ? (
                <p className="py-10 text-center text-sm text-muted">{t("common.unavailable")}</p>
              ) : (
                <TimeSeriesChart height={170} format={c.format} series={[{ key: c.metric, label: t(c.label), points: q.data?.points ?? [] }]} />
              )}
            </div>
          );
        })}
      </div>
    </Card>
  );
}

export default function ServicesPage() {
  const t = useT();
  const [params, setParams] = useSearchParams();
  useLiveInvalidate(["services", "metrics"], [keys.services, keys.topology]);
  const list = useQuery({ queryKey: keys.services, queryFn: services.list, refetchInterval: 30_000 });
  const topology = useQuery({ queryKey: keys.topology, queryFn: services.topology, refetchInterval: 30_000 });
  const selectedName = params.get("service");
  const select = (name: string) => setParams({ service: name });
  const selected = list.data?.find((s) => s.name === selectedName) ?? null;

  return (
    <>
      <PageHeader title={t("services.title")} description={t("services.description")} />
      <QueryView query={list} skeleton={<Skeleton className="h-40" />}>
        {(rows) =>
          rows.length === 0 ? (
            <Card><EmptyState title={t("services.empty")} description={t("services.emptyHint")} /></Card>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              {rows.map((s) => (
                <button key={s.name} onClick={() => select(s.name)} className="text-left">
                  <Card className={cn("h-full p-4 transition-colors hover:border-accent/50", selectedName === s.name && "border-accent")}>
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="truncate text-[15px] font-semibold">{s.display_name || s.name}</p>
                        <p className="text-xs text-muted">{s.kind === "demo" ? t("services.kind.demo") : t("services.kind.platform")}{s.version ? ` · v${s.version}` : ""}</p>
                      </div>
                      <ServiceStatusBadge status={s.status} />
                    </div>
                    {s.status_reason && <p className="mt-2 line-clamp-2 text-sm text-warn">{s.status_reason}</p>}
                    <dl className="mt-3 grid grid-cols-3 gap-2 text-xs">
                      <div><dt className="text-muted">{t("services.metric.requests")}</dt><dd className="tabular-nums">{metric(s, "request_rate")}</dd></div>
                      <div><dt className="text-muted">{t("services.metric.errors")}</dt><dd className="tabular-nums">{metric(s, "error_rate")}</dd></div>
                      <div><dt className="text-muted">{t("services.metric.latency")}</dt><dd className="tabular-nums">{metric(s, "latency_p95_ms")}</dd></div>
                    </dl>
                    <p className="mt-2 text-xs text-muted">{t("services.updated", { when: timeAgo(s.latest_metrics_at) })}</p>
                  </Card>
                </button>
              ))}
            </div>
          )
        }
      </QueryView>
      <div className="mt-4 space-y-4">
        <FaultPanel />
        {selected && <ServiceDetail service={selected} />}
        <Card>
          <CardHeader title={t("chart.dependencies.title")} description={t("services.graph.description")} />
          <div className="p-4">
            <QueryView query={topology} skeleton={<Skeleton className="h-40" />}>
              {(topo) => <DependencyGraph topology={topo} selected={selectedName} onSelect={select} />}
            </QueryView>
          </div>
        </Card>
      </div>
    </>
  );
}

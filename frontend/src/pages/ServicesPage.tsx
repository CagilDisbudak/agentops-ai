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
import { formatDateTime, formatNumber, formatPercent, humanize, timeAgo, timeUntil } from "@/lib/format";
import { P } from "@/lib/permissions";

const CHARTS: { metric: MetricName; label: string; format: (v: number) => string }[] = [
  { metric: "request_rate", label: "Requests / s", format: (v) => v.toFixed(2) },
  { metric: "error_rate", label: "Error rate", format: (v) => formatPercent(v, 0) },
  { metric: "latency_p95_ms", label: "Latency p95 (ms)", format: (v) => v.toFixed(0) },
  { metric: "cpu_percent", label: "CPU %", format: (v) => v.toFixed(0) },
  { metric: "memory_mb", label: "Memory (MB)", format: (v) => v.toFixed(0) },
  { metric: "consumer_lag", label: "Kafka consumer lag", format: (v) => v.toFixed(0) },
];

const FAULT_HELP: Record<string, string> = {
  db_failure: "Database connection failures (real driver errors)",
  http_500: "A share of requests fail with HTTP 500",
  latency: "Adds delay to every request",
  crash: "The process exits; it stays down until restarted",
  cpu_overload: "Busy threads saturate the CPU",
  kafka_consumer_failure: "The order consumer stops (lag grows)",
};

function metric(service: Service, key: string): string {
  const value = service.latest_metrics[key];
  if (value === null || value === undefined || typeof value === "boolean") return "–";
  return key === "error_rate" ? formatPercent(value) : formatNumber(value, 1);
}

function FaultDialog({ target, onClose }: { target: DemoService; onClose: () => void }) {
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
      title={`Inject a fault into ${target.service}`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="danger" loading={inject.isPending} onClick={() => inject.mutate()} disabled={!type}>Inject fault</Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Fault">
          {(id) => (
            <Select id={id} value={type} onChange={(e) => setType(e.target.value)}>
              {target.supported.map((f) => <option key={f} value={f}>{humanize(f)}</option>)}
            </Select>
          )}
        </Field>
        {type && <p className="text-xs text-muted">{FAULT_HELP[type] ?? ""}</p>}
        {type !== "crash" && (
          <Field label="Auto-clear after (seconds)" hint="5–3600; leave empty to keep it until cleared">
            {(id) => <Input id={id} type="number" min={5} max={3600} value={duration} onChange={(e) => setDuration(e.target.value)} />}
          </Field>
        )}
        {type === "http_500" && (
          <Field label="Share of failing requests">
            {(id) => <Input id={id} type="number" step="0.05" min={0.05} max={1} value={errorRate} onChange={(e) => setErrorRate(e.target.value)} />}
          </Field>
        )}
        {type === "latency" && (
          <Field label="Added latency (ms)">
            {(id) => <Input id={id} type="number" min={50} max={30000} value={latency} onChange={(e) => setLatency(e.target.value)} />}
          </Field>
        )}
        <InlineError error={inject.error} />
      </div>
    </Dialog>
  );
}

function FaultPanel() {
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
        title="Fault simulation"
        description={allowed ? "Every fault produces genuine symptoms the platform has to detect" : "Requires the demo:faults permission (engineer or admin)"}
      />
      <QueryView query={state} skeleton={<Skeleton className="m-4 h-32" />}>
        {(rows) => (
          <ul className="divide-y divide-border/60">
            {rows.map((row) => (
              <li key={row.service} className="flex flex-wrap items-center gap-3 px-5 py-3">
                <span className="w-40 text-sm font-medium">{row.service}</span>
                <span className="flex flex-1 flex-wrap gap-1.5">
                  {!row.reachable && <Badge tone="bad">unreachable ({row.error})</Badge>}
                  {row.reachable && row.faults.length === 0 && <span className="text-xs text-muted">no active fault</span>}
                  {row.faults.map((f) => (
                    <Badge key={f.type} tone="critical" title={`since ${formatDateTime(f.activated_at)}`}>
                      {humanize(f.type)}{f.expires_at ? ` · clears ${timeUntil(f.expires_at)}` : ""}
                    </Badge>
                  ))}
                </span>
                <div className="flex gap-2">
                  <Button size="sm" variant="danger" icon={<Zap className="size-3.5" />} disabled={!allowed || !row.reachable} onClick={() => setTarget(row)}>
                    Inject
                  </Button>
                  <Button size="sm" icon={<ZapOff className="size-3.5" />} disabled={!allowed || !row.faults.length} loading={clear.isPending && clear.variables === row.service} onClick={() => clear.mutate(row.service)}>
                    Clear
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
        description={service.status_reason ?? `${service.kind} service · ${service.base_url}`}
        actions={
          <>
            <ServiceStatusBadge status={service.status} />
            <Select aria-label="Time window" className="h-8 w-32 text-xs" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
              <option value={15}>15 minutes</option>
              <option value={60}>1 hour</option>
              <option value={360}>6 hours</option>
              <option value={1440}>24 hours</option>
            </Select>
          </>
        }
      />
      <div className="grid gap-4 p-4 md:grid-cols-2">
        {CHARTS.map((c, i) => {
          const q = charts[i];
          return (
            <div key={c.metric}>
              <p className="mb-1 text-xs text-muted">{c.label}</p>
              {!q || q.isPending ? (
                <Skeleton className="h-44" />
              ) : q.error ? (
                <p className="py-10 text-center text-xs text-muted">Unavailable</p>
              ) : (
                <TimeSeriesChart height={170} format={c.format} series={[{ key: c.metric, label: c.label, points: q.data?.points ?? [] }]} />
              )}
            </div>
          );
        })}
      </div>
    </Card>
  );
}

export default function ServicesPage() {
  const [params, setParams] = useSearchParams();
  useLiveInvalidate(["services", "metrics"], [keys.services, keys.topology]);
  const list = useQuery({ queryKey: keys.services, queryFn: services.list, refetchInterval: 30_000 });
  const topology = useQuery({ queryKey: keys.topology, queryFn: services.topology, refetchInterval: 30_000 });
  const selectedName = params.get("service");
  const select = (name: string) => setParams({ service: name });
  const selected = list.data?.find((s) => s.name === selectedName) ?? null;

  return (
    <>
      <PageHeader title="Services" description="Health, metrics, dependencies and fault simulation for every monitored service." />
      <QueryView query={list} skeleton={<Skeleton className="h-40" />}>
        {(rows) =>
          rows.length === 0 ? (
            <Card><EmptyState title="No services registered" description="The metrics service registers services after its first collection cycle." /></Card>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              {rows.map((s) => (
                <button key={s.name} onClick={() => select(s.name)} className="text-left">
                  <Card className={cn("h-full p-4 transition-colors hover:border-accent/50", selectedName === s.name && "border-accent")}>
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="truncate text-sm font-semibold">{s.display_name || s.name}</p>
                        <p className="text-[11px] text-muted">{s.kind}{s.version ? ` · v${s.version}` : ""}</p>
                      </div>
                      <ServiceStatusBadge status={s.status} />
                    </div>
                    {s.status_reason && <p className="mt-2 line-clamp-2 text-xs text-warn">{s.status_reason}</p>}
                    <dl className="mt-3 grid grid-cols-3 gap-2 text-[11px]">
                      <div><dt className="text-muted">req/s</dt><dd className="tabular-nums">{metric(s, "request_rate")}</dd></div>
                      <div><dt className="text-muted">errors</dt><dd className="tabular-nums">{metric(s, "error_rate")}</dd></div>
                      <div><dt className="text-muted">p95 ms</dt><dd className="tabular-nums">{metric(s, "latency_p95_ms")}</dd></div>
                    </dl>
                    <p className="mt-2 text-[11px] text-muted">updated {timeAgo(s.latest_metrics_at)}</p>
                  </Card>
                </button>
              ))}
            </div>
          )
        }
      </QueryView>
      <div className="mt-4 space-y-4">
        {selected && <ServiceDetail service={selected} />}
        <Card>
          <CardHeader title="Dependency graph" description="Select a service to see its metrics" />
          <div className="p-4">
            <QueryView query={topology} skeleton={<Skeleton className="h-40" />}>
              {(t) => <DependencyGraph topology={t} selected={selectedName} onSelect={select} />}
            </QueryView>
          </div>
        </Card>
        <FaultPanel />
      </div>
    </>
  );
}

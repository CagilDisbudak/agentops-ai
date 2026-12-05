import type { ReactNode } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Card, Skeleton } from "@/components/ui";
import { cn } from "@/lib/cn";
import { formatTime } from "@/lib/format";

const axis = { stroke: "#7c879b", fontSize: 12, tickLine: false, axisLine: false } as const;
const tooltip = {
  contentStyle: {
    background: "var(--color-surface-1)",
    border: "1px solid var(--color-border)",
    borderRadius: 10,
    fontSize: 12,
    color: "var(--color-fg)",
  },
  labelStyle: { color: "var(--color-muted)" },
} as const;
export const palette = ["#0ea5e9", "#8b5cf6", "#10b981", "#f59e0b", "#ef4444", "#ec4899", "#3b82f6"];

export function KpiCard({ label, value, hint, tone, icon, loading }: {
  label: ReactNode;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "ok" | "warn" | "bad";
  icon?: ReactNode;
  loading?: boolean;
}) {
  return (
    <Card className="p-5">
      <div className="flex items-center justify-between text-sm text-muted">
        <span className="flex items-center gap-1">{label}</span>
        {icon}
      </div>
      {loading ? (
        <Skeleton className="mt-3 h-7 w-20" />
      ) : (
        <div
          className={cn(
            "mt-2 text-3xl font-semibold tabular-nums",
            tone === "ok" && "text-ok",
            tone === "warn" && "text-warn",
            tone === "bad" && "text-bad",
          )}
        >
          {value}
        </div>
      )}
      {hint && <div className="mt-1 text-xs text-muted">{hint}</div>}
    </Card>
  );
}

export interface Series {
  key: string;
  label: string;
  points: { timestamp: string; value: number }[];
}

/** Several time series on one time axis (points are merged by timestamp). */
export function TimeSeriesChart({ series, height = 220, format = (v: number) => v.toFixed(2) }: {
  series: Series[];
  height?: number;
  format?: (value: number) => string;
}) {
  const rows = new Map<string, Record<string, number | string>>();
  for (const s of series) {
    for (const p of s.points) {
      const row = rows.get(p.timestamp) ?? { t: p.timestamp };
      row[s.key] = p.value;
      rows.set(p.timestamp, row);
    }
  }
  const data = [...rows.values()].sort((a, b) => String(a.t).localeCompare(String(b.t)));
  if (!data.length) return <div className="flex h-40 items-center justify-center text-xs text-muted">No samples in this window yet.</div>;
  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
        <defs>
          {series.map((s, i) => (
            <linearGradient key={s.key} id={`g-${s.key}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={palette[i % palette.length]} stopOpacity={0.35} />
              <stop offset="100%" stopColor={palette[i % palette.length]} stopOpacity={0} />
            </linearGradient>
          ))}
        </defs>
        <CartesianGrid stroke="var(--color-border)" vertical={false} />
        <XAxis dataKey="t" tickFormatter={(t: string) => formatTime(t).slice(0, 5)} {...axis} minTickGap={32} />
        <YAxis {...axis} tickFormatter={(v: number) => format(v)} width={56} />
        <Tooltip {...tooltip} labelFormatter={(t) => formatTime(String(t))} formatter={(v) => format(Number(v))} />
        {series.length > 1 && <Legend wrapperStyle={{ fontSize: 11 }} />}
        {series.map((s, i) => (
          <Area
            key={s.key}
            type="monotone"
            dataKey={s.key}
            name={s.label}
            stroke={palette[i % palette.length]}
            fill={`url(#g-${s.key})`}
            strokeWidth={1.8}
            dot={false}
            isAnimationActive={false}
          />
        ))}
      </AreaChart>
    </ResponsiveContainer>
  );
}

export function StackedBars({ data, keys, xKey, height = 220 }: {
  data: Record<string, number | string>[];
  keys: { key: string; label: string; color?: string }[];
  xKey: string;
  height?: number;
}) {
  if (!data.length) return <div className="flex h-40 items-center justify-center text-xs text-muted">No data yet.</div>;
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
        <CartesianGrid stroke="var(--color-border)" vertical={false} />
        <XAxis dataKey={xKey} {...axis} minTickGap={24} />
        <YAxis {...axis} width={56} />
        <Tooltip {...tooltip} cursor={{ fill: "#131c2e" }} />
        <Legend wrapperStyle={{ fontSize: 11 }} />
        {keys.map((k, i) => (
          <Bar key={k.key} dataKey={k.key} name={k.label} stackId="s" fill={k.color ?? palette[i % palette.length]} isAnimationActive={false} />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}

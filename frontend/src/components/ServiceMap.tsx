// The live service map on the overview: the demo shop's services and what they depend on, laid out left to right
// (callers left of what they call). Healthy lines carry moving traffic; a failing service sends out shock waves
// and the lines into it break. Built from the service list, so it follows the services' declared dependencies.

import { Database, Server, X } from "lucide-react";
import { useEffect, useRef } from "react";
import { Link } from "react-router";

import type { Service } from "@/api/types";
import { layers } from "@/components/DependencyGraph";
import { useT } from "@/i18n";
import { cn } from "@/lib/cn";
import { formatNumber } from "@/lib/format";
import { SERVICE_STATUS_KEYS } from "@/lib/narrative";

const W = 176; // node width
const H = 72; // node height
const GX = 54; // gap between columns
const GY = 32; // gap between rows
const PAD = 6;
const HIGHWAY = 34; // room above the nodes for lines that skip a column

type Health = "ok" | "warn" | "bad" | "infra";

interface MapNode {
  id: string;
  service?: Service;
  health: Health;
  x: number;
  y: number;
}

const DOT: Record<Health, string> = { ok: "bg-ok", warn: "bg-warn", bad: "bg-bad", infra: "bg-muted/60" };
const STROKE: Record<Health, string> = { ok: "var(--color-ok)", warn: "var(--color-warn)", bad: "var(--color-bad)", infra: "var(--color-muted)" };

function health(service: Service | undefined, affected: Set<string>, id: string): Health {
  if (!service) return "infra";
  if (service.status === "down") return "bad";
  if (service.status === "degraded") return "warn";
  if (affected.has(id)) return service.status === "unknown" ? "bad" : "warn";
  return service.status === "unknown" ? "infra" : "ok";
}

function isDatabase(name: string): boolean {
  return /postgres|mysql|maria|mongo|sql|redis|db/i.test(name);
}

export function ServiceMap({ services, affected = [], showLegend = false }: { services: Service[]; affected?: string[]; showLegend?: boolean }) {
  const t = useT();
  const scroller = useRef<HTMLDivElement>(null);
  const affectedSet = new Set(affected);
  const byName = new Map(services.map((s) => [s.name, s]));
  const demo = services.filter((s) => s.kind === "demo");
  const platform = services.filter((s) => s.kind !== "demo");
  const platformOk = platform.filter((s) => s.status === "healthy").length;

  // Nodes: the demo services and everything they depend on; edges: their declared dependencies.
  const ids = new Set(demo.map((s) => s.name));
  const edges: { source: string; target: string }[] = [];
  for (const s of demo) {
    for (const dependency of s.dependencies ?? []) {
      edges.push({ source: s.name, target: dependency });
      ids.add(dependency);
    }
  }
  const layer = layers({
    nodes: [...ids].map((id) => ({ id, label: id, kind: byName.get(id)?.kind ?? "infrastructure", status: byName.get(id)?.status ?? "unknown" })),
    edges,
  });
  const columns = new Map<number, string[]>();
  [...ids].sort().forEach((id) => {
    const col = layer.get(id) ?? 0;
    columns.set(col, [...(columns.get(col) ?? []), id]);
  });
  const colCount = Math.max(1, columns.size);
  const rowCount = Math.max(1, ...[...columns.values()].map((c) => c.length));
  const skips = edges.some((e) => Math.abs((layer.get(e.target) ?? 0) - (layer.get(e.source) ?? 0)) > 1);
  const top = PAD + (skips ? HIGHWAY : 0);
  const width = colCount * W + (colCount - 1) * GX + 2 * PAD;
  const height = top + rowCount * H + (rowCount - 1) * GY + PAD + 22;

  const nodes = new Map<string, MapNode>();
  [...columns.entries()].forEach(([col, list]) => {
    const offset = ((rowCount - list.length) * (H + GY)) / 2;
    list.forEach((id, row) => {
      const service = byName.get(id);
      nodes.set(id, { id, service, health: health(service, affectedSet, id), x: PAD + col * (W + GX), y: top + offset + row * (H + GY) });
    });
  });

  // On a narrow screen the map scrolls sideways; bring the service in trouble into view instead of the first column.
  const trouble = [...nodes.values()].find((n) => n.health === "bad") ?? [...nodes.values()].find((n) => n.health === "warn");
  const focusX = trouble ? trouble.x + W / 2 : null;
  useEffect(() => {
    const el = scroller.current;
    if (!el || focusX === null || el.scrollWidth <= el.clientWidth) return;
    el.scrollLeft = Math.max(0, focusX - el.clientWidth / 2);
  }, [focusX]);

  const lines = edges.flatMap((e) => {
    const a = nodes.get(e.source);
    const b = nodes.get(e.target);
    if (!a || !b) return [];
    const x1 = a.x + W;
    const y1 = a.y + H / 2;
    const x2 = b.x;
    const y2 = b.y + H / 2;
    const span = Math.abs((layer.get(e.target) ?? 0) - (layer.get(e.source) ?? 0));
    const mid = (x1 + x2) / 2;
    let d = `M ${x1} ${y1} C ${mid} ${y1} ${mid} ${y2} ${x2} ${y2}`;
    let marker = { x: (x1 + x2) / 2, y: (y1 + y2) / 2 };
    if (span > 1) {
      // Over the top of the columns in between, so the line never runs behind another service.
      const lane = PAD + HIGHWAY / 2;
      const r = GX / 2;
      d = `M ${x1} ${y1} C ${x1 + r} ${y1} ${x1 + r} ${lane} ${x1 + GX} ${lane} L ${x2 - GX} ${lane} C ${x2 - r} ${lane} ${x2 - r} ${y2} ${x2} ${y2}`;
      marker = { x: (x1 + x2) / 2, y: lane };
    }
    // A line breaks when the service it calls is down, carries slow amber traffic when either end struggles,
    // and goes quiet when the caller itself is down.
    const state: "flow" | "slow" | "broken" | "idle" =
      b.health === "bad" ? "broken" : a.health === "bad" ? "idle" : a.health === "warn" || b.health === "warn" ? "slow" : "flow";
    const color = state === "flow" ? STROKE.ok : state === "slow" ? STROKE.warn : state === "broken" ? STROKE.bad : STROKE.infra;
    return [{ key: `${e.source}->${e.target}`, d, state, color, marker }];
  });

  return (
    <figure className="m-0 flex min-w-0 flex-col gap-4">
      <figcaption className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <span className="font-mono text-xs uppercase tracking-[0.14em] text-muted">{t("home.map.title")}</span>
        {showLegend ? (
          <span className="flex flex-wrap gap-x-3.5 gap-y-1 text-xs text-muted">
            <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-full bg-ok" />{t(SERVICE_STATUS_KEYS.healthy)}</span>
            <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-[2px] bg-warn" />{t(SERVICE_STATUS_KEYS.degraded)}</span>
            <span className="inline-flex items-center gap-1.5"><span className="size-2 rotate-45 rounded-[1px] bg-bad" />{t(SERVICE_STATUS_KEYS.down)}</span>
          </span>
        ) : (
          <span className="font-mono text-xs text-muted">{t("home.map.units")}</span>
        )}
      </figcaption>

      {nodes.size === 0 ? (
        <p className="rounded-2xl border border-dashed border-border-strong px-6 py-16 text-center text-sm text-muted">{t("home.map.empty")}</p>
      ) : (
        <div ref={scroller} className="overflow-x-auto">
          <div className="relative mx-auto" style={{ width, height }}>
            <svg aria-hidden width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="absolute inset-0 overflow-visible" fill="none" strokeLinecap="round">
              {lines.map((l) => (
                <path key={`${l.key}-base`} d={l.d} stroke="var(--color-border-strong)" strokeWidth={1.5} />
              ))}
              {lines.map((l) =>
                l.state === "flow" || l.state === "slow" ? (
                  <path key={l.key} d={l.d} stroke={l.color} strokeWidth={2} className={cn("ao-flow", l.state === "slow" && "ao-flow-slow")} />
                ) : l.state === "broken" ? (
                  <path key={l.key} d={l.d} stroke={l.color} strokeWidth={2} strokeDasharray="4 6" opacity={0.85} />
                ) : null,
              )}
            </svg>
            {lines
              .filter((l) => l.state === "broken")
              .map((l) => (
                <span
                  key={`${l.key}-x`}
                  className="absolute flex size-6 items-center justify-center rounded-full bg-bad text-primary-fg"
                  style={{ left: l.marker.x - 12, top: l.marker.y - 12 }}
                  aria-hidden
                >
                  <X className="size-3" strokeWidth={3.4} />
                </span>
              ))}
            {[...nodes.values()].map((n) => (
              <MapNodeView key={n.id} node={n} />
            ))}
          </div>
        </div>
      )}

      {platform.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 border-t border-border pt-4">
          <Link to="/services" className="mr-2 text-[13px] text-muted hover:text-fg">
            {t("home.map.platform")} <b className={cn("font-medium", platformOk === platform.length ? "text-fg" : "text-warn")}>{t("home.map.platformHealthy", { ok: platformOk, total: platform.length })}</b>
          </Link>
          {platform.map((s) => (
            <span
              key={s.name}
              title={`${s.name} · ${t(SERVICE_STATUS_KEYS[s.status])}`}
              className="inline-flex items-center gap-1.5 rounded-full border border-border px-2.5 py-0.5 font-mono text-xs text-muted"
            >
              <span className={cn("size-1.5 rounded-full", s.status === "healthy" ? "bg-ok" : s.status === "down" ? "bg-bad" : s.status === "degraded" ? "bg-warn" : "bg-muted/60")} />
              {s.name.replace(/-(service|server)$/, "")}
              <span className="sr-only">: {t(SERVICE_STATUS_KEYS[s.status])}</span>
            </span>
          ))}
        </div>
      )}
    </figure>
  );
}

function MapNodeView({ node }: { node: MapNode }) {
  const t = useT();
  const { id, service, health: h } = node;
  const rate = service?.latest_metrics.request_rate;
  const p95 = service?.latest_metrics.latency_p95_ms;
  const detail = !service
    ? isDatabase(id)
      ? t("home.map.database")
      : t("home.map.infra")
    : h === "ok" && typeof rate === "number"
      ? `${formatNumber(rate, 1)}/s${typeof p95 === "number" ? ` · ${formatNumber(p95)} ms` : ""}`
      : t(SERVICE_STATUS_KEYS[service.status === "healthy" && h !== "ok" ? "degraded" : service.status]);
  const box = cn(
    "absolute flex items-center gap-2.5 rounded-[14px] border px-3.5 transition-colors",
    h === "ok" && "ao-breathe border-border-strong bg-surface-1 hover:border-ok/50",
    h === "warn" && "border-warn/55 bg-[color-mix(in_oklab,var(--color-warn)_6%,var(--color-surface-1))]",
    h === "bad" && "border-bad bg-[color-mix(in_oklab,var(--color-bad)_8%,var(--color-surface-1))] shadow-[0_0_40px_color-mix(in_oklab,var(--color-bad)_25%,transparent)]",
    h === "infra" && "border-dashed border-border-strong bg-surface-0 text-muted",
  );
  const style = { left: node.x, top: node.y, width: W, height: H };
  const content = (
    <>
      {service ? (
        <span className={cn("size-2 shrink-0", DOT[h], h === "bad" ? "rotate-45 rounded-[1px]" : h === "warn" ? "rounded-[2px]" : "rounded-full")} aria-hidden />
      ) : isDatabase(id) ? (
        <Database className="size-[18px] shrink-0" aria-hidden />
      ) : (
        <Server className="size-[18px] shrink-0" aria-hidden />
      )}
      <span className="min-w-0">
        <span className="block truncate font-mono text-[12.5px] font-medium text-fg">{id}</span>
        <span className={cn("block truncate font-mono text-xs", h === "bad" ? "text-bad" : h === "warn" ? "text-warn" : "text-muted")}>{detail}</span>
      </span>
    </>
  );
  return (
    <>
      {h === "bad" && (
        <>
          <span className="ao-shock absolute rounded-[14px] border-[1.5px] border-bad" style={style} aria-hidden />
          <span className="ao-shock ao-shock-late absolute rounded-[14px] border-[1.5px] border-bad" style={style} aria-hidden />
        </>
      )}
      {service ? (
        <Link to={`/services?service=${id}`} className={box} style={style}>
          {content}
        </Link>
      ) : (
        <div className={box} style={style}>
          {content}
        </div>
      )}
    </>
  );
}

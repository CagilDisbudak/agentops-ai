import type { ServiceStatus, Topology } from "@/api/types";
import { useT } from "@/i18n";
import { SERVICE_STATUS_KEYS } from "@/lib/narrative";

const STATUS_COLOR: Record<ServiceStatus, string> = {
  healthy: "var(--color-ok)",
  degraded: "var(--color-warn)",
  down: "var(--color-bad)",
  unknown: "var(--color-muted)",
};

/** Layer = longest dependency chain below the node, so callers sit left of what they call. */
export function layers(topology: Topology): Map<string, number> {
  const deps = new Map<string, string[]>();
  topology.edges.forEach((e) => deps.set(e.source, [...(deps.get(e.source) ?? []), e.target]));
  const depth = new Map<string, number>();
  const visiting = new Set<string>();
  const visit = (id: string): number => {
    const known = depth.get(id);
    if (known !== undefined) return known;
    if (visiting.has(id)) return 0; // cycle guard
    visiting.add(id);
    const value = Math.max(-1, ...(deps.get(id) ?? []).map(visit)) + 1;
    visiting.delete(id);
    depth.set(id, value);
    return value;
  };
  topology.nodes.forEach((n) => visit(n.id));
  topology.edges.forEach((e) => visit(e.target));
  const max = Math.max(0, ...depth.values());
  return new Map([...depth].map(([id, d]) => [id, max - d]));
}

export function DependencyGraph({ topology, onSelect, selected }: {
  topology: Topology;
  onSelect?: (id: string) => void;
  selected?: string | null;
}) {
  const t = useT();
  const layer = layers(topology);
  const nodeIds = new Set([...topology.nodes.map((n) => n.id), ...topology.edges.flatMap((e) => [e.source, e.target])]);
  const byId = new Map(topology.nodes.map((n) => [n.id, n]));
  const columns = new Map<number, string[]>();
  [...nodeIds].sort().forEach((id) => {
    const col = layer.get(id) ?? 0;
    columns.set(col, [...(columns.get(col) ?? []), id]);
  });
  const colCount = Math.max(1, columns.size);
  const rowCount = Math.max(1, ...[...columns.values()].map((c) => c.length));
  const W = 170, H = 56, GX = 70, GY = 18;
  const width = colCount * W + (colCount - 1) * GX + 20;
  const height = rowCount * H + (rowCount - 1) * GY + 20;
  const pos = new Map<string, { x: number; y: number }>();
  [...columns.entries()].forEach(([col, ids]) => {
    const offset = ((rowCount - ids.length) * (H + GY)) / 2;
    ids.forEach((id, row) => pos.set(id, { x: 10 + col * (W + GX), y: 10 + offset + row * (H + GY) }));
  });

  if (!nodeIds.size) return <p className="py-8 text-center text-sm text-muted">{t("graph.empty")}</p>;
  return (
    <div className="overflow-x-auto">
      <svg viewBox={`0 0 ${width} ${height}`} width={width} height={height} className="mx-auto block" role="img" aria-label={t("graph.label")}>
        <defs>
          <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
            <path d="M0,0 L10,5 L0,10 z" fill="var(--color-muted)" />
          </marker>
        </defs>
        {topology.edges.map((e) => {
          const a = pos.get(e.source), b = pos.get(e.target);
          if (!a || !b) return null;
          const x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2;
          const mid = (x1 + x2) / 2;
          return (
            <path
              key={`${e.source}-${e.target}`}
              d={`M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2 - 2},${y2}`}
              fill="none"
              stroke="var(--color-muted)"
              strokeOpacity={0.5}
              strokeWidth={1.2}
              markerEnd="url(#arrow)"
            />
          );
        })}
        {[...nodeIds].map((id) => {
          const p = pos.get(id)!;
          const node = byId.get(id);
          const status = node?.status ?? "unknown";
          return (
            <g
              key={id}
              transform={`translate(${p.x},${p.y})`}
              onClick={() => onSelect?.(id)}
              className={onSelect ? "cursor-pointer" : undefined}
              role={onSelect ? "button" : undefined}
              aria-label={`${id}: ${t(SERVICE_STATUS_KEYS[status as ServiceStatus] ?? "service.unknown")}`}
            >
              <rect
                width={W}
                height={H}
                rx={6}
                fill="var(--color-surface-1)"
                stroke={selected === id ? "var(--color-fg)" : "var(--color-border)"}
                strokeWidth={selected === id ? 1.5 : 1}
              />
              <circle cx={16} cy={H / 2} r={4} fill={STATUS_COLOR[status]} />
              <text x={30} y={H / 2 - 4} fill="var(--color-fg)" fontSize={12} fontWeight={600}>
                {/* The service name, as everywhere else in the dashboard (display names differ in style). */}
                {id.slice(0, 22)}
              </text>
              <text x={30} y={H / 2 + 12} fill="var(--color-muted)" fontSize={10}>
                {node ? `${node.kind === "demo" ? t("services.kind.demo") : node.kind === "platform" ? t("services.kind.platform") : node.kind === "infrastructure" ? t("services.kind.infrastructure") : node.kind} · ${t(SERVICE_STATUS_KEYS[status as ServiceStatus] ?? "service.unknown")}` : t("graph.external")}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

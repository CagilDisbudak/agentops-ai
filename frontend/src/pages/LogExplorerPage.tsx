import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Pause, Play, Search } from "lucide-react";
import { type FormEvent, Fragment, useMemo, useState } from "react";

import { keys, logs, services } from "@/api/endpoints";
import type { LogEntry, LogLevel } from "@/api/types";
import { LogLevelBadge } from "@/components/badges";
import { Badge, Button, Card, EmptyState, ErrorState, Input, PageHeader, Select, Spinner, Table, Td, Th } from "@/components/ui";
import { useChannel } from "@/hooks/useLive";
import { cn } from "@/lib/cn";
import { formatDateTime, formatTime } from "@/lib/format";
import { useT } from "@/i18n";

const LEVELS: LogLevel[] = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"];
const LIVE_BUFFER = 500;

interface Filters {
  q: string;
  service: string;
  levels: LogLevel[];
}

export function matches(entry: LogEntry, f: Filters): boolean {
  if (f.service && entry.service !== f.service) return false;
  if (f.levels.length && !f.levels.includes(entry.level)) return false;
  if (f.q) {
    const q = f.q.toLowerCase();
    return entry.message.toLowerCase().includes(q) || (entry.exception_type ?? "").toLowerCase().includes(q);
  }
  return true;
}

function LogRow({ entry }: { entry: LogEntry }) {
  const [open, setOpen] = useState(false);
  return (
    <Fragment>
      <tr className="cursor-pointer hover:bg-surface-2/60" onClick={() => setOpen((v) => !v)}>
        <Td className="w-6 text-muted">{open ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}</Td>
        <Td className="whitespace-nowrap font-mono text-xs text-muted">{formatTime(entry.timestamp)}</Td>
        <Td><LogLevelBadge level={entry.level} /></Td>
        <Td className="whitespace-nowrap text-xs">{entry.service}</Td>
        <Td className="font-mono text-xs">
          <span className="line-clamp-2 break-all">{entry.message}</span>
        </Td>
      </tr>
      {open && (
        <tr className="bg-surface-0/60">
          <Td />
          <Td colSpan={4}>
            <div className="space-y-2 py-1 text-xs">
              <div className="flex flex-wrap gap-x-6 gap-y-1 text-muted">
                <span>{formatDateTime(entry.timestamp)}</span>
                {entry.logger && <span>logger {entry.logger}</span>}
                {entry.trace_id && <span className="font-mono">trace {entry.trace_id}</span>}
                {entry.request_id && <span className="font-mono">request {entry.request_id}</span>}
                {entry.exception_type && <Badge tone="bad">{entry.exception_type}</Badge>}
              </div>
              <pre className="whitespace-pre-wrap break-all rounded-md bg-surface-0 p-3 font-mono text-[11px] text-fg">{entry.message}</pre>
              {entry.stacktrace && (
                <pre className="max-h-64 overflow-auto rounded-md bg-surface-0 p-3 font-mono text-[11px] text-bad">{entry.stacktrace}</pre>
              )}
              {entry.attributes && Object.keys(entry.attributes).length > 0 && (
                <pre className="overflow-auto rounded-md bg-surface-0 p-3 font-mono text-[11px] text-muted">
                  {JSON.stringify(entry.attributes, null, 2)}
                </pre>
              )}
            </div>
          </Td>
        </tr>
      )}
    </Fragment>
  );
}

export default function LogExplorerPage() {
  const t = useT();
  const [draft, setDraft] = useState<Filters>({ q: "", service: "", levels: [] });
  const [filters, setFilters] = useState<Filters>(draft);
  const [live, setLive] = useState(true);
  const [incoming, setIncoming] = useState<LogEntry[]>([]);
  const serviceList = useQuery({ queryKey: keys.services, queryFn: services.list });

  const query = useMemo(
    () => ({ q: filters.q || undefined, service: filters.service ? [filters.service] : undefined, level: filters.levels, limit: 100 }),
    [filters],
  );
  const results = useInfiniteQuery({
    queryKey: keys.logs(query),
    queryFn: ({ pageParam, signal }) => logs.search({ ...query, cursor: pageParam }, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
  });

  useChannel("logs", (event) => {
    if (!live) return;
    const entry = event.data as unknown as LogEntry;
    if (!matches(entry, filters)) return;
    setIncoming((prev) => [entry, ...prev].slice(0, LIVE_BUFFER));
  });

  function apply(event: FormEvent) {
    event.preventDefault();
    setIncoming([]);
    setFilters(draft);
  }

  const stored = results.data?.pages.flatMap((p) => p.items) ?? [];
  const seen = new Set(incoming.map((e) => e.id));
  const rows = [...incoming, ...stored.filter((e) => !seen.has(e.id))];

  return (
    <>
      <PageHeader
        title={t("logs.title")}
        description={t("logs.description")}
        actions={
          <Button variant={live ? "success" : "secondary"} icon={live ? <Pause className="size-4" /> : <Play className="size-4" />} onClick={() => setLive((v) => !v)}>
            {live ? t("logs.live.on") : t("logs.live.off")}
          </Button>
        }
      />
      <Card>
        <form onSubmit={apply} className="flex flex-wrap items-center gap-2 border-b border-border p-4">
          <div className="relative min-w-60 flex-1">
            <Search className="absolute left-3 top-2.5 size-4 text-muted" aria-hidden />
            <Input aria-label={t("logs.search")} placeholder={t("logs.search.placeholder")} className="pl-9" value={draft.q} onChange={(e) => setDraft({ ...draft, q: e.target.value })} />
          </div>
          <Select aria-label={t("incidents.service")} className="w-48" value={draft.service} onChange={(e) => setDraft({ ...draft, service: e.target.value })}>
            <option value="">{t("logs.allServices")}</option>
            {serviceList.data?.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
          </Select>
          <div className="flex flex-wrap gap-1" role="group" aria-label={t("logs.levels")}>
            {LEVELS.map((level) => {
              const on = draft.levels.includes(level);
              return (
                <button
                  type="button"
                  key={level}
                  aria-pressed={on}
                  onClick={() => setDraft({ ...draft, levels: on ? draft.levels.filter((l) => l !== level) : [...draft.levels, level] })}
                  className={cn("rounded-md border px-2 py-1.5 font-mono text-[11px]", on ? "border-accent bg-accent/10 text-accent" : "border-border text-muted hover:text-fg")}
                >
                  {level}
                </button>
              );
            })}
          </div>
          <Button type="submit" variant="primary">{t("common.apply")}</Button>
        </form>
        {results.isPending ? (
          <Spinner label={t("logs.searching")} />
        ) : results.error ? (
          <ErrorState error={results.error} onRetry={() => results.refetch()} />
        ) : rows.length === 0 ? (
          <EmptyState title={t("logs.empty")} description={t("logs.emptyHint")} />
        ) : (
          <>
            <Table>
              <thead>
                <tr><Th /><Th>{t("common.time")}</Th><Th>{t("logs.col.level")}</Th><Th>{t("incidents.service")}</Th><Th>{t("logs.col.message")}</Th></tr>
              </thead>
              <tbody>
                {rows.map((entry) => <LogRow key={entry.id} entry={entry} />)}
              </tbody>
            </Table>
            <div className="flex items-center justify-between px-4 py-3 text-xs text-muted">
              <span>{rows.length} lines{incoming.length ? ` · ${incoming.length} streamed live` : ""}</span>
              {results.hasNextPage && (
                <Button size="sm" variant="ghost" loading={results.isFetchingNextPage} onClick={() => void results.fetchNextPage()}>
                  Load older
                </Button>
              )}
            </div>
          </>
        )}
      </Card>
    </>
  );
}

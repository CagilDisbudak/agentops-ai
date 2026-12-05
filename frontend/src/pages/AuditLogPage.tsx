import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { type FormEvent, Fragment, useState } from "react";

import { audit, type AuditQuery, keys } from "@/api/endpoints";
import type { AuditEntry } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { Button, Card, EmptyState, Input, PageHeader, Pagination, QueryView, Select, Skeleton, StatusText, Table, Td, Th } from "@/components/ui";
import { formatDateTime } from "@/lib/format";
import { P } from "@/lib/permissions";
import { useT } from "@/i18n";

const LIMIT = 50;

function Row({ entry }: { entry: AuditEntry }) {
  const [open, setOpen] = useState(false);
  return (
    <Fragment>
      <tr className="cursor-pointer hover:bg-surface-2/60" onClick={() => setOpen((v) => !v)}>
        <Td className="whitespace-nowrap text-xs text-muted">{formatDateTime(entry.occurred_at)}</Td>
        <Td className="font-mono text-xs">{entry.action}</Td>
        <Td className="text-xs">{entry.actor_name ?? entry.actor_id ?? "system"} <span className="text-muted">({entry.actor_type})</span></Td>
        <Td className="text-xs text-muted">{entry.resource_type ? `${entry.resource_type} ${entry.resource_id ?? ""}` : "–"}</Td>
        <Td><StatusText tone={entry.outcome === "success" ? "ok" : entry.outcome === "denied" ? "warn" : "bad"}>{entry.outcome}</StatusText></Td>
        <Td className="text-xs text-muted">{entry.source_service}</Td>
      </tr>
      {open && (
        <tr className="bg-surface-0/60">
          <Td colSpan={6}>
            <div className="flex flex-wrap gap-x-6 text-[11px] text-muted">
              {entry.correlation_id && <span className="font-mono">correlation {entry.correlation_id}</span>}
              {entry.ip_address && <span>ip {entry.ip_address}</span>}
            </div>
            <pre className="mt-2 max-h-72 overflow-auto rounded-md bg-surface-0 p-3 font-mono text-[11px]">{JSON.stringify(entry.details, null, 2)}</pre>
          </Td>
        </tr>
      )}
    </Fragment>
  );
}

export default function AuditLogPage() {
  const t = useT();
  const { can } = useAuth();
  const [draft, setDraft] = useState({ action_prefix: "", outcome: "", resource_type: "" });
  const [query, setQuery] = useState<AuditQuery>({ limit: LIMIT, offset: 0 });
  const list = useQuery({ queryKey: keys.audit(query), queryFn: () => audit.search(query), placeholderData: keepPreviousData, enabled: can(P.auditRead) });

  function apply(event: FormEvent) {
    event.preventDefault();
    setQuery({
      action_prefix: draft.action_prefix || undefined,
      outcome: draft.outcome || undefined,
      resource_type: draft.resource_type || undefined,
      limit: LIMIT,
      offset: 0,
    });
  }

  if (!can(P.auditRead)) {
    return <EmptyState title={t("common.adminOnly")} description={t("audit.adminOnly")} />;
  }
  return (
    <>
      <PageHeader title={t("audit.title")} description={t("audit.description")} />
      <Card>
        <form onSubmit={apply} className="flex flex-wrap items-center gap-2 border-b border-border p-4">
          <Input aria-label={t("audit.action")} className="w-60" placeholder={t("audit.action.placeholder")} value={draft.action_prefix} onChange={(e) => setDraft({ ...draft, action_prefix: e.target.value })} />
          <Select aria-label={t("audit.outcome")} className="w-40" value={draft.outcome} onChange={(e) => setDraft({ ...draft, outcome: e.target.value })}>
            <option value="">{t("audit.anyOutcome")}</option>
            <option value="success">success</option>
            <option value="denied">denied</option>
            <option value="failure">failure</option>
          </Select>
          <Input aria-label={t("audit.resource")} className="w-44" placeholder={t("audit.resource")} value={draft.resource_type} onChange={(e) => setDraft({ ...draft, resource_type: e.target.value })} />
          <Button type="submit" variant="primary">{t("common.apply")}</Button>
        </form>
        <QueryView query={list} skeleton={<Skeleton className="m-4 h-64" />}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState title={t("audit.empty")} />
            ) : (
              <>
                <Table>
                  <thead><tr><Th>{t("common.time")}</Th><Th>{t("audit.col.action")}</Th><Th>{t("audit.col.actor")}</Th><Th>{t("audit.resource")}</Th><Th>{t("audit.outcome")}</Th><Th>{t("audit.col.service")}</Th></tr></thead>
                  <tbody>{page.items.map((e) => <Row key={e.id} entry={e} />)}</tbody>
                </Table>
                <Pagination total={page.total} limit={page.limit} offset={page.offset} onChange={(offset) => setQuery({ ...query, offset })} />
              </>
            )
          }
        </QueryView>
      </Card>
    </>
  );
}

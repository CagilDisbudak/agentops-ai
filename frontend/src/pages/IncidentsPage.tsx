import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search } from "lucide-react";
import { type FormEvent, useState } from "react";
import { useNavigate } from "react-router";

import { incidents, keys, type IncidentQuery } from "@/api/endpoints";
import type { IncidentStatus, Severity } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { IncidentStatusBadge, SeverityBadge } from "@/components/badges";
import {
  Button,
  Card,
  Dialog,
  EmptyState,
  Field,
  InlineError,
  Input,
  PageHeader,
  Pagination,
  QueryView,
  Select,
  Skeleton,
  Table,
  Td,
  Textarea,
  Th,
} from "@/components/ui";
import { useLiveInvalidate } from "@/hooks/useLive";
import { formatDateTime, timeAgo } from "@/lib/format";
import { incidentTitle, SEVERITY_KEYS, STATUS_KEYS } from "@/lib/narrative";
import { P } from "@/lib/permissions";
import { useT } from "@/i18n";

const STATUSES: IncidentStatus[] = ["OPEN", "INVESTIGATING", "AWAITING_APPROVAL", "RESOLVING", "RESOLVED", "FAILED"];
const SEVERITIES: Severity[] = ["critical", "high", "medium", "low"];
const LIMIT = 25;

function ReportDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const t = useT();
  const navigate = useNavigate();
  const [form, setForm] = useState({ title: "", description: "", severity: "medium", services: "" });
  const create = useMutation({
    mutationFn: () =>
      incidents.create({
        title: form.title,
        description: form.description,
        severity: form.severity,
        affected_services: form.services.split(",").map((s) => s.trim()).filter(Boolean),
      }),
    onSuccess: (incident) => {
      void queryClient.invalidateQueries({ queryKey: ["incidents"] });
      navigate(`/incidents/${incident.id}`);
    },
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("incidents.report.title")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={create.isPending} disabled={form.title.trim().length < 5} onClick={() => create.mutate()}>
            {t("incidents.report.create")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={t("incidents.report.titleField")} hint={t("incidents.report.titleHint")}>
          {(id) => <Input id={id} value={form.title} maxLength={300} onChange={(e) => setForm({ ...form, title: e.target.value })} />}
        </Field>
        <Field label={t("incidents.report.description")}>
          {(id) => <Textarea id={id} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />}
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label={t("incidents.severity")}>
            {(id) => (
              <Select id={id} value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
                {SEVERITIES.map((s) => <option key={s} value={s}>{t(SEVERITY_KEYS[s])}</option>)}
              </Select>
            )}
          </Field>
          <Field label={t("incidents.report.services")} hint={t("incidents.report.servicesHint")}>
            {(id) => <Input id={id} value={form.services} onChange={(e) => setForm({ ...form, services: e.target.value })} placeholder="payment-service" />}
          </Field>
        </div>
        <InlineError error={create.error} />
      </div>
    </Dialog>
  );
}

export default function IncidentsPage() {
  const navigate = useNavigate();
  const t = useT();
  const { can } = useAuth();
  const [reporting, setReporting] = useState(false);
  const [draft, setDraft] = useState({ q: "", status: "", severity: "", service: "" });
  const [query, setQuery] = useState<IncidentQuery>({ limit: LIMIT, offset: 0 });
  useLiveInvalidate(["incidents"], [["incidents", "list"]]);
  const list = useQuery({ queryKey: keys.incidents(query), queryFn: () => incidents.search(query), placeholderData: keepPreviousData });

  function apply(event: FormEvent) {
    event.preventDefault();
    setQuery({
      q: draft.q || undefined,
      status: draft.status ? [draft.status] : undefined,
      severity: draft.severity ? [draft.severity] : undefined,
      service: draft.service || undefined,
      limit: LIMIT,
      offset: 0,
    });
  }

  return (
    <>
      <PageHeader
        title={t("incidents.title")}
        description={t("incidents.description")}
        actions={
          can(P.incidentsWrite) && (
            <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setReporting(true)}>
              {t("incidents.report.button")}
            </Button>
          )
        }
      />
      <Card>
        <form onSubmit={apply} className="flex flex-wrap items-center gap-2 border-b border-border p-4">
          <div className="relative w-full min-w-56 flex-1 sm:w-auto">
            <Search className="absolute left-3 top-2.5 size-4 text-muted" aria-hidden />
            <Input aria-label={t("incidents.search")} className="pl-9" placeholder={t("incidents.search.placeholder")} value={draft.q} onChange={(e) => setDraft({ ...draft, q: e.target.value })} />
          </div>
          <Select aria-label={t("incidents.status")} className="w-full sm:w-52" value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value })}>
            <option value="">{t("incidents.anyStatus")}</option>
            {STATUSES.map((s) => <option key={s} value={s}>{t(STATUS_KEYS[s])}</option>)}
          </Select>
          <Select aria-label={t("incidents.severity")} className="w-full sm:w-48" value={draft.severity} onChange={(e) => setDraft({ ...draft, severity: e.target.value })}>
            <option value="">{t("incidents.anySeverity")}</option>
            {SEVERITIES.map((s) => <option key={s} value={s}>{t(SEVERITY_KEYS[s])}</option>)}
          </Select>
          <Input aria-label={t("incidents.service")} className="min-w-0 flex-1 sm:w-44 sm:flex-none" placeholder={t("incidents.service")} value={draft.service} onChange={(e) => setDraft({ ...draft, service: e.target.value })} />
          <Button type="submit" variant="primary">{t("common.apply")}</Button>
        </form>
        <QueryView query={list} skeleton={<Skeleton className="m-4 h-64" />}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState title={t("incidents.empty")} description={t("incidents.emptyHint")} />
            ) : (
              <>
                <Table>
                  <thead>
                    <tr><Th>{t("incidents.col.problem")}</Th><Th>{t("incidents.severity")}</Th><Th>{t("incidents.status")}</Th><Th className="hidden md:table-cell">{t("incidents.col.services")}</Th><Th>{t("incidents.col.created")}</Th></tr>
                  </thead>
                  <tbody>
                    {page.items.map((i) => (
                      <tr key={i.id} className="cursor-pointer hover:bg-surface-2/60" onClick={() => navigate(`/incidents/${i.id}`)}>
                        <Td className="max-w-md">
                          <span className="line-clamp-1 font-medium">{incidentTitle(i.title, t)}</span>
                          <span className="text-xs text-muted">
                            <span className="font-mono">{i.key}</span>
                            {i.occurrence_count > 1 && ` · ${t("incidents.signals", { n: i.occurrence_count })}`}
                          </span>
                        </Td>
                        <Td><SeverityBadge severity={i.severity} /></Td>
                        <Td><IncidentStatusBadge status={i.status} /></Td>
                        <Td className="hidden text-sm md:table-cell">{i.affected_services.join(", ") || "–"}</Td>
                        <Td className="whitespace-nowrap text-sm text-muted">
                          <span title={formatDateTime(i.created_at)}>{timeAgo(i.created_at)}</span>
                        </Td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
                <Pagination total={page.total} limit={page.limit} offset={page.offset} onChange={(offset) => setQuery({ ...query, offset })} />
              </>
            )
          }
        </QueryView>
      </Card>
      {reporting && <ReportDialog onClose={() => setReporting(false)} />}
    </>
  );
}

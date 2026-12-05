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
import { P } from "@/lib/permissions";

const STATUSES: IncidentStatus[] = ["OPEN", "INVESTIGATING", "AWAITING_APPROVAL", "RESOLVING", "RESOLVED", "FAILED"];
const SEVERITIES: Severity[] = ["critical", "high", "medium", "low"];
const LIMIT = 25;

function ReportDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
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
      title="Report an incident"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={create.isPending} disabled={form.title.trim().length < 5} onClick={() => create.mutate()}>
            Create incident
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Title" hint="At least 5 characters">
          {(id) => <Input id={id} value={form.title} maxLength={300} onChange={(e) => setForm({ ...form, title: e.target.value })} />}
        </Field>
        <Field label="Description">
          {(id) => <Textarea id={id} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />}
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Severity">
            {(id) => (
              <Select id={id} value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
                {SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
              </Select>
            )}
          </Field>
          <Field label="Affected services" hint="Comma-separated">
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
        title="Incidents"
        description="Detected and reported incidents with their lifecycle, newest first."
        actions={
          can(P.incidentsWrite) && (
            <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setReporting(true)}>
              Report incident
            </Button>
          )
        }
      />
      <Card>
        <form onSubmit={apply} className="flex flex-wrap items-center gap-2 border-b border-border p-4">
          <div className="relative min-w-56 flex-1">
            <Search className="absolute left-3 top-2.5 size-4 text-muted" aria-hidden />
            <Input aria-label="Search incidents" className="pl-9" placeholder="Search title or description" value={draft.q} onChange={(e) => setDraft({ ...draft, q: e.target.value })} />
          </div>
          <Select aria-label="Status" className="w-48" value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value })}>
            <option value="">Any status</option>
            {STATUSES.map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
          </Select>
          <Select aria-label="Severity" className="w-36" value={draft.severity} onChange={(e) => setDraft({ ...draft, severity: e.target.value })}>
            <option value="">Any severity</option>
            {SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
          </Select>
          <Input aria-label="Service" className="w-44" placeholder="Service" value={draft.service} onChange={(e) => setDraft({ ...draft, service: e.target.value })} />
          <Button type="submit" variant="primary">Apply</Button>
        </form>
        <QueryView query={list} skeleton={<Skeleton className="m-4 h-64" />}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState title="No incidents match" description="Incidents appear here when a detection rule fires or someone reports one." />
            ) : (
              <>
                <Table>
                  <thead>
                    <tr><Th>Key</Th><Th>Title</Th><Th>Severity</Th><Th>Status</Th><Th>Services</Th><Th>Created</Th></tr>
                  </thead>
                  <tbody>
                    {page.items.map((i) => (
                      <tr key={i.id} className="cursor-pointer hover:bg-surface-2/60" onClick={() => navigate(`/incidents/${i.id}`)}>
                        <Td className="whitespace-nowrap font-mono text-xs text-muted">{i.key}</Td>
                        <Td className="max-w-md">
                          <span className="line-clamp-1">{i.title}</span>
                          {i.occurrence_count > 1 && <span className="text-[11px] text-muted">{i.occurrence_count} signals</span>}
                        </Td>
                        <Td><SeverityBadge severity={i.severity} /></Td>
                        <Td><IncidentStatusBadge status={i.status} /></Td>
                        <Td className="text-xs">{i.affected_services.join(", ") || "–"}</Td>
                        <Td className="whitespace-nowrap text-xs text-muted" >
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

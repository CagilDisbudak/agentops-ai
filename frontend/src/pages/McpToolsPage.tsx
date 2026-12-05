import { useQuery } from "@tanstack/react-query";
import { Globe, Lock, ShieldCheck } from "lucide-react";
import { Fragment, useState } from "react";

import { keys, mcp } from "@/api/endpoints";
import type { McpTool } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { Badge, Card, CardHeader, EmptyState, KeyValue, PageHeader, QueryView, Skeleton, StatusText, Table, Td, Th } from "@/components/ui";
import { useLiveInvalidate } from "@/hooks/useLive";
import { formatDateTime, timeAgo } from "@/lib/format";
import { P } from "@/lib/permissions";
import { useT } from "@/i18n";

function ToolRow({ tool }: { tool: McpTool }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const properties = Object.entries(tool.input_schema.properties ?? {});
  const required = new Set(tool.input_schema.required ?? []);
  return (
    <Fragment>
      <tr className="cursor-pointer hover:bg-surface-2/60" onClick={() => setOpen((v) => !v)}>
        <Td className="font-mono text-xs text-accent">{tool.name}</Td>
        <Td className="max-w-md text-xs text-muted">{tool.description}</Td>
        <Td><StatusText tone={tool.access === "read" ? "neutral" : "warn"}>{tool.access === "read" ? t("mcp.access.read") : t("mcp.access.write")}</StatusText></Td>
        <Td className="font-mono text-[11px]">{tool.required_scope}</Td>
        <Td>
          <span className="flex gap-1.5">
            {tool.requires_approval && <Badge title={t("mcp.guard.approval.tip")}><Lock className="size-3" /> {t("mcp.guard.approval")}</Badge>}
            {tool.open_world && <Badge title={t("mcp.guard.external.tip")}><Globe className="size-3" /> {t("mcp.guard.external")}</Badge>}
          </span>
        </Td>
      </tr>
      {open && (
        <tr className="bg-surface-0/60">
          <Td colSpan={5}>
            <p className="mb-2 text-xs font-medium uppercase tracking-wide text-muted">{t("mcp.inputSchema")}</p>
            {properties.length === 0 ? (
              <p className="text-xs text-muted">{t("mcp.noParameters")}</p>
            ) : (
              <ul className="space-y-1">
                {properties.map(([name, prop]) => (
                  <li key={name} className="text-xs">
                    <span className="font-mono text-fg">{name}</span>
                    {required.has(name) && <span className="text-bad">*</span>}
                    <span className="ml-2 text-muted">{prop.type ?? "value"}{prop.description ? ` — ${prop.description}` : ""}</span>
                  </li>
                ))}
              </ul>
            )}
          </Td>
        </tr>
      )}
    </Fragment>
  );
}

function RecentCalls() {
  const t = useT();
  const calls = useQuery({ queryKey: keys.mcpCalls, queryFn: () => mcp.calls(50), refetchInterval: 15_000 });
  return (
    <QueryView query={calls} skeleton={<Skeleton className="m-4 h-40" />}>
      {(page) =>
        page.items.length === 0 ? (
          <EmptyState title={t("mcp.calls.empty")} />
        ) : (
          <Table>
            <thead><tr><Th>{t("common.time")}</Th><Th>{t("mcp.col.tool")}</Th><Th>{t("mcp.col.caller")}</Th><Th>{t("audit.outcome")}</Th><Th>{t("mcp.col.details")}</Th></tr></thead>
            <tbody>
              {page.items.map((e) => (
                <tr key={e.id}>
                  <Td className="whitespace-nowrap text-xs text-muted" ><span title={formatDateTime(e.occurred_at)}>{timeAgo(e.occurred_at)}</span></Td>
                  <Td className="font-mono text-xs">{e.resource_id}</Td>
                  <Td className="text-xs">{e.actor_name ?? e.actor_id} <span className="text-muted">({e.actor_type})</span></Td>
                  <Td><StatusText tone={e.outcome === "success" ? "ok" : e.outcome === "denied" ? "warn" : "bad"}>{e.outcome}</StatusText></Td>
                  <Td className="max-w-md text-[11px] text-muted">
                    {typeof e.details.reason === "string" ? e.details.reason : JSON.stringify(e.details.arguments ?? {})}
                    {typeof e.details.duration_ms === "number" ? ` · ${e.details.duration_ms} ms` : ""}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )
      }
    </QueryView>
  );
}

export default function McpToolsPage() {
  const t = useT();
  const { can } = useAuth();
  useLiveInvalidate(["agent"], [keys.mcpCalls]);
  const registry = useQuery({ queryKey: keys.mcpTools, queryFn: mcp.tools });
  return (
    <>
      <PageHeader title={t("mcp.title")} description={t("mcp.description")} />
      <QueryView query={registry} skeleton={<Skeleton className="h-64" />}>
        {(r) => (
          <div className="space-y-4">
            <Card className="p-5">
              <KeyValue
                items={[
                  ["Endpoint", <span key="e" className="font-mono">{window.location.origin}{r.endpoint}</span>],
                  [t("mcp.transports"), r.transports.join(", ")],
                  [t("mcp.runtime"), r.runtime],
                  [t("mcp.tools"), t("mcp.toolsCount", { total: r.tools.length, read: r.tools.filter((x) => x.access === "read").length, write: r.tools.filter((x) => x.access === "write").length })],
                ]}
              />
              <p className="mt-4 flex items-center gap-2 text-xs text-muted">
                <ShieldCheck className="size-4 text-ok" /> Write tools need the service-only mcp:write scope; restart, scaling and issues also need a matching single-use approval.
              </p>
            </Card>
            <Card>
              <CardHeader title={t("mcp.tools")} description={t("mcp.tools.description")} />
              <Table>
                <thead><tr><Th>{t("mcp.col.name")}</Th><Th>{t("mcp.col.description")}</Th><Th>{t("mcp.col.access")}</Th><Th>{t("mcp.col.scope")}</Th><Th>{t("mcp.col.guards")}</Th></tr></thead>
                <tbody>{r.tools.map((t) => <ToolRow key={t.name} tool={t} />)}</tbody>
              </Table>
            </Card>
          </div>
        )}
      </QueryView>
      <Card className="mt-4">
        <CardHeader title={t("mcp.calls.title")} description={t("mcp.calls.description")} />
        {can(P.auditRead) ? <RecentCalls /> : <EmptyState title={t("common.adminOnly")} description={t("mcp.calls.adminOnly")} />}
      </Card>
    </>
  );
}

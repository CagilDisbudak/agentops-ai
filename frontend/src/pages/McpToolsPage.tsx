import { useQuery } from "@tanstack/react-query";
import { Globe, Lock, ShieldCheck } from "lucide-react";
import { Fragment, useState } from "react";

import { keys, mcp } from "@/api/endpoints";
import type { McpTool } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { Badge, Card, CardHeader, EmptyState, KeyValue, PageHeader, QueryView, Skeleton, Table, Td, Th } from "@/components/ui";
import { useLiveInvalidate } from "@/hooks/useLive";
import { formatDateTime, timeAgo } from "@/lib/format";
import { P } from "@/lib/permissions";

function ToolRow({ tool }: { tool: McpTool }) {
  const [open, setOpen] = useState(false);
  const properties = Object.entries(tool.input_schema.properties ?? {});
  const required = new Set(tool.input_schema.required ?? []);
  return (
    <Fragment>
      <tr className="cursor-pointer hover:bg-surface-2/60" onClick={() => setOpen((v) => !v)}>
        <Td className="font-mono text-xs text-accent">{tool.name}</Td>
        <Td className="max-w-md text-xs text-muted">{tool.description}</Td>
        <Td><Badge tone={tool.access === "read" ? "info" : "warn"}>{tool.access}</Badge></Td>
        <Td className="font-mono text-[11px]">{tool.required_scope}</Td>
        <Td>
          <span className="flex gap-1.5">
            {tool.requires_approval && <Badge tone="bad" title="Needs an approved, unused approval_id"><Lock className="size-3" /> approval</Badge>}
            {tool.open_world && <Badge title="Reaches outside the platform"><Globe className="size-3" /> external</Badge>}
          </span>
        </Td>
      </tr>
      {open && (
        <tr className="bg-surface-0/60">
          <Td colSpan={5}>
            <p className="mb-2 text-[11px] font-medium uppercase tracking-wide text-muted">Input schema</p>
            {properties.length === 0 ? (
              <p className="text-xs text-muted">No parameters.</p>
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
  const calls = useQuery({ queryKey: keys.mcpCalls, queryFn: () => mcp.calls(50), refetchInterval: 15_000 });
  return (
    <QueryView query={calls} skeleton={<Skeleton className="m-4 h-40" />}>
      {(page) =>
        page.items.length === 0 ? (
          <EmptyState title="No tool calls recorded yet" />
        ) : (
          <Table>
            <thead><tr><Th>Time</Th><Th>Tool</Th><Th>Caller</Th><Th>Outcome</Th><Th>Details</Th></tr></thead>
            <tbody>
              {page.items.map((e) => (
                <tr key={e.id}>
                  <Td className="whitespace-nowrap text-xs text-muted" ><span title={formatDateTime(e.occurred_at)}>{timeAgo(e.occurred_at)}</span></Td>
                  <Td className="font-mono text-xs">{e.resource_id}</Td>
                  <Td className="text-xs">{e.actor_name ?? e.actor_id} <span className="text-muted">({e.actor_type})</span></Td>
                  <Td><Badge tone={e.outcome === "success" ? "ok" : e.outcome === "denied" ? "warn" : "bad"}>{e.outcome}</Badge></Td>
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
  const { can } = useAuth();
  useLiveInvalidate(["agent"], [keys.mcpCalls]);
  const registry = useQuery({ queryKey: keys.mcpTools, queryFn: mcp.tools });
  return (
    <>
      <PageHeader title="MCP tool registry" description="Tools the MCP server exposes to the agent and to external MCP clients, with their permissions." />
      <QueryView query={registry} skeleton={<Skeleton className="h-64" />}>
        {(r) => (
          <div className="space-y-4">
            <Card className="p-5">
              <KeyValue
                items={[
                  ["Endpoint", <span key="e" className="font-mono">{window.location.origin}{r.endpoint}</span>],
                  ["Transports", r.transports.join(", ")],
                  ["Container runtime", r.runtime],
                  ["Tools", `${r.tools.length} (${r.tools.filter((t) => t.access === "read").length} read, ${r.tools.filter((t) => t.access === "write").length} write)`],
                ]}
              />
              <p className="mt-4 flex items-center gap-2 text-xs text-muted">
                <ShieldCheck className="size-4 text-ok" /> Write tools need the service-only mcp:write scope; restart, scaling and issues also need a matching single-use approval.
              </p>
            </Card>
            <Card>
              <CardHeader title="Tools" description="Select a tool to see its input schema" />
              <Table>
                <thead><tr><Th>Name</Th><Th>Description</Th><Th>Access</Th><Th>Scope</Th><Th>Guards</Th></tr></thead>
                <tbody>{r.tools.map((t) => <ToolRow key={t.name} tool={t} />)}</tbody>
              </Table>
            </Card>
          </div>
        )}
      </QueryView>
      <Card className="mt-4">
        <CardHeader title="Recent tool calls" description="From the audit trail; every call is recorded, including denied ones" />
        {can(P.auditRead) ? <RecentCalls /> : <EmptyState title="Requires the audit:read permission" description="Administrators can see every MCP tool call here." />}
      </Card>
    </>
  );
}

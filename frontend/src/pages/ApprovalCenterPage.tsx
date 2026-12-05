import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { approvals, keys } from "@/api/endpoints";
import { ApprovalCard } from "@/components/ApprovalCard";
import { Card, EmptyState, PageHeader, Pagination, QueryView, Skeleton, Tabs } from "@/components/ui";
import { useLiveInvalidate } from "@/hooks/useLive";

type View = "pending" | "approved" | "history";
const LIMIT = 20;

export default function ApprovalCenterPage() {
  const [view, setView] = useState<View>("pending");
  const [offset, setOffset] = useState(0);
  useLiveInvalidate(["approvals"], [["approvals"]]);
  const query = { status: view === "history" ? undefined : view, limit: LIMIT, offset };
  const list = useQuery({ queryKey: keys.approvals(query), queryFn: () => approvals.list(query), placeholderData: keepPreviousData });
  const pending = useQuery({ queryKey: keys.approvals({ status: "pending", limit: 1 }), queryFn: () => approvals.list({ status: "pending", limit: 1 }) });

  return (
    <>
      <PageHeader
        title="Approval center"
        description="State-changing actions proposed by the AI agent. Nothing runs without a decision here; each approval is single use."
      />
      <Tabs<View>
        value={view}
        onChange={(v) => {
          setView(v);
          setOffset(0);
        }}
        items={[
          { value: "pending", label: `Pending${pending.data ? ` (${pending.data.total})` : ""}` },
          { value: "approved", label: "Approved, not yet executed" },
          { value: "history", label: "All" },
        ]}
      />
      <div className="mt-4">
        <QueryView query={list} skeleton={<Skeleton className="h-64" />}>
          {(page) =>
            page.items.length === 0 ? (
              <Card>
                <EmptyState
                  title={view === "pending" ? "Nothing waiting for a decision" : "No approvals"}
                  description="When the agent proposes a restart, scaling or a GitHub issue, the request appears here."
                />
              </Card>
            ) : (
              <div className="space-y-3">
                {page.items.map((a) => <ApprovalCard key={a.id} approval={a} />)}
                <Pagination total={page.total} limit={page.limit} offset={page.offset} onChange={setOffset} />
              </div>
            )
          }
        </QueryView>
      </div>
    </>
  );
}

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { approvals, keys } from "@/api/endpoints";
import { ApprovalCard } from "@/components/ApprovalCard";
import { Card, EmptyState, PageHeader, Pagination, QueryView, Skeleton, Tabs } from "@/components/ui";
import { useLiveInvalidate } from "@/hooks/useLive";
import { useT } from "@/i18n";

type View = "pending" | "approved" | "history";
const LIMIT = 20;

export default function ApprovalCenterPage() {
  const t = useT();
  const [view, setView] = useState<View>("pending");
  const [offset, setOffset] = useState(0);
  useLiveInvalidate(["approvals"], [["approvals"]]);
  const query = { status: view === "history" ? undefined : view, limit: LIMIT, offset };
  const list = useQuery({ queryKey: keys.approvals(query), queryFn: () => approvals.list(query), placeholderData: keepPreviousData });
  const pending = useQuery({ queryKey: keys.approvals({ status: "pending", limit: 1 }), queryFn: () => approvals.list({ status: "pending", limit: 1 }) });

  return (
    <>
      <PageHeader
        title={t("decisions.title")}
        description={t("decisions.description")}
      />
      <Tabs<View>
        value={view}
        onChange={(v) => {
          setView(v);
          setOffset(0);
        }}
        items={[
          { value: "pending", label: `${t("decisions.tab.pending")}${pending.data ? ` (${pending.data.total})` : ""}` },
          { value: "approved", label: t("decisions.tab.approved") },
          { value: "history", label: t("decisions.tab.all") },
        ]}
      />
      <div className="mt-4">
        <QueryView query={list} skeleton={<Skeleton className="h-64" />}>
          {(page) =>
            page.items.length === 0 ? (
              <Card>
                <EmptyState
                  title={view === "pending" ? t("decisions.empty.pending") : t("decisions.empty")}
                  description={t("decisions.emptyHint")}
                />
              </Card>
            ) : (
              <div className="space-y-4">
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

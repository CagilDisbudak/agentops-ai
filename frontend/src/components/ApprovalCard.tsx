import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Clock, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { approvals } from "@/api/endpoints";
import type { Approval } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { ApprovalStatusBadge, RiskBadge } from "@/components/badges";
import { Badge, Button, Card, Dialog, Field, InlineError, Textarea } from "@/components/ui";
import { formatDateTime, humanize, timeAgo, timeUntil } from "@/lib/format";
import { P } from "@/lib/permissions";

function DecisionDialog({ approval, decision, onClose }: {
  approval: Approval;
  decision: "approve" | "reject";
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [comment, setComment] = useState("");
  const mutation = useMutation({
    mutationFn: () => (decision === "approve" ? approvals.approve(approval.id, comment || undefined) : approvals.reject(approval.id, comment)),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["approvals"] });
      void queryClient.invalidateQueries({ queryKey: ["incidents"] });
      onClose();
    },
  });
  const approve = decision === "approve";
  return (
    <Dialog
      open
      onClose={onClose}
      title={approve ? "Approve this action" : "Reject this action"}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button
            variant={approve ? "success" : "danger"}
            loading={mutation.isPending}
            disabled={!approve && !comment.trim()}
            onClick={() => mutation.mutate()}
          >
            {approve ? "Approve" : "Reject"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <p className="text-sm">
          <span className="font-mono text-accent">{approval.action}</span>{" "}
          <span className="font-mono text-muted">{JSON.stringify(approval.parameters)}</span>
        </p>
        {approve ? (
          <p className="text-xs text-muted">
            The approval is single use: the AI agent may execute exactly this action with exactly these parameters once,
            through the MCP server. It expires {timeUntil(approval.expires_at)}.
          </p>
        ) : (
          <p className="text-xs text-muted">The agent hands the incident back to the on-call engineers.</p>
        )}
        <Field label={approve ? "Comment (optional)" : "Reason (required)"}>
          {(id) => <Textarea id={id} value={comment} onChange={(e) => setComment(e.target.value)} maxLength={2000} />}
        </Field>
        <InlineError error={mutation.error} />
      </div>
    </Dialog>
  );
}

export function ApprovalCard({ approval, showIncident = true }: { approval: Approval; showIncident?: boolean }) {
  const { can } = useAuth();
  const [decision, setDecision] = useState<"approve" | "reject" | null>(null);
  const pending = approval.status === "pending";
  const allowed = can(P.approvalsDecide);
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-sm font-semibold text-accent">{humanize(approval.action)}</span>
            {Object.entries(approval.parameters).map(([k, v]) => (
              <Badge key={k} tone="neutral" className="font-mono">{k}={String(v)}</Badge>
            ))}
          </div>
          <p className="mt-1 text-xs text-muted">
            requested by {approval.requested_by} · {timeAgo(approval.requested_at)}
            {showIncident && (
              <> · <Link to={`/incidents/${approval.incident_id}`} className="text-accent hover:underline">incident</Link></>
            )}
            {approval.agent_run_id && (
              <> · <Link to={`/agent/${approval.agent_run_id}`} className="text-accent hover:underline">agent run</Link></>
            )}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <RiskBadge risk={approval.risk_level} />
          <ApprovalStatusBadge status={approval.status} />
        </div>
      </div>

      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <div>
          <p className="text-[11px] font-medium uppercase tracking-wide text-muted">Reasoning</p>
          <p className="mt-1 whitespace-pre-wrap text-sm">{approval.reasoning}</p>
        </div>
        <div>
          <p className="text-[11px] font-medium uppercase tracking-wide text-muted">Expected impact</p>
          <p className="mt-1 whitespace-pre-wrap text-sm">{approval.expected_impact}</p>
        </div>
      </div>

      {approval.evidence.length > 0 && (
        <div className="mt-4">
          <p className="text-[11px] font-medium uppercase tracking-wide text-muted">Supporting evidence</p>
          <ul className="mt-1 space-y-1">
            {approval.evidence.map((e, i) => (
              <li key={i} className="text-xs">
                <span className="font-mono text-muted">{e.evidence_id}</span> {e.relevance}
              </li>
            ))}
          </ul>
        </div>
      )}

      {!pending && (
        <div className="mt-4 space-y-1 rounded-md bg-surface-0 px-3 py-2 text-xs text-muted">
          {approval.decided_by && (
            <p>
              {approval.status === "expired" ? "Expired" : `Decided by ${approval.decided_by}`} {formatDateTime(approval.decided_at)}
              {approval.decision_comment ? ` — “${approval.decision_comment}”` : ""}
            </p>
          )}
          {approval.executed_at && (
            <p>
              Executed by {approval.executed_by} {formatDateTime(approval.executed_at)}
              {typeof approval.execution_result.error === "string" ? ` — ${approval.execution_result.error}` : ""}
            </p>
          )}
        </div>
      )}

      {pending && (
        <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
          <span className="flex items-center gap-1.5 text-xs text-muted">
            <Clock className="size-3.5" /> expires {timeUntil(approval.expires_at)}
          </span>
          <div className="flex gap-2" title={allowed ? undefined : "Requires the approvals:decide permission"}>
            <Button variant="danger" icon={<X className="size-4" />} disabled={!allowed} onClick={() => setDecision("reject")}>
              Reject
            </Button>
            <Button variant="success" icon={<Check className="size-4" />} disabled={!allowed} onClick={() => setDecision("approve")}>
              Approve
            </Button>
          </div>
        </div>
      )}
      {decision && <DecisionDialog approval={approval} decision={decision} onClose={() => setDecision(null)} />}
    </Card>
  );
}

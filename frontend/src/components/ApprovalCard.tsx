import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Check, CheckCircle2, ChevronRight, Clock, ShieldCheck, X, XCircle } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { approvals, incidents, keys } from "@/api/endpoints";
import type { Approval } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { ApprovalStatusBadge } from "@/components/badges";
import { Button, Card, Dialog, Field, InlineError, KeyValue, Section, StatusText, Textarea } from "@/components/ui";
import { useI18n, useT } from "@/i18n";
import { cn } from "@/lib/cn";
import { formatDateTime, timeAgo, timeUntil } from "@/lib/format";
import { localizeApproval } from "@/lib/localize";
import { approvalSentence, evidenceCard, incidentTitle, riskWords } from "@/lib/narrative";
import { P } from "@/lib/permissions";

export function DecisionDialog({ approval, decision, onClose }: {
  approval: Approval;
  decision: "approve" | "reject";
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const t = useT();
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
      title={approve ? t("decision.approveTitle") : t("decision.rejectTitle")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant={approve ? "success" : "danger"} loading={mutation.isPending} disabled={!approve && !comment.trim()} onClick={() => mutation.mutate()}>
            {approve ? t("decision.approve") : t("decision.reject")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <p className="text-sm font-medium">{approvalSentence(approval, t)}</p>
        {approve ? (
          <ul className="space-y-1.5 text-[13px] text-muted">
            <li className="flex gap-2"><ShieldCheck className="mt-0.5 size-4 shrink-0 text-ok" aria-hidden />{t("decision.approve.once")}</li>
            <li className="flex gap-2"><ShieldCheck className="mt-0.5 size-4 shrink-0 text-ok" aria-hidden />{t("decision.approve.verify")}</li>
            <li className="flex gap-2"><Clock className="mt-0.5 size-4 shrink-0" aria-hidden />{t("decision.approve.expires", { when: timeUntil(approval.expires_at) })}</li>
          </ul>
        ) : (
          <p className="text-[13px] text-muted">{t("decision.reject.note")}</p>
        )}
        <Field label={approve ? t("common.commentOptional") : t("decision.reason")}>
          {(id) => <Textarea id={id} value={comment} onChange={(e) => setComment(e.target.value)} maxLength={2000} />}
        </Field>
        <InlineError error={mutation.error} />
      </div>
    </Dialog>
  );
}

function IncidentLink({ id }: { id: string }) {
  const t = useT();
  const incident = useQuery({ queryKey: keys.incident(id), queryFn: () => incidents.get(id) });
  return (
    <p className="mt-0.5 text-[13px] text-muted">
      {t("decision.forIncident")}{" "}
      <Link to={`/incidents/${id}`} className="text-accent hover:underline">
        {incident.data ? incidentTitle(incident.data.title, t) : t("decision.openIncident")}
      </Link>
    </p>
  );
}

export function ApprovalCard({ approval: original, showIncident = true, textLanguage }: {
  approval: Approval;
  showIncident?: boolean;
  /** Language of the AI's text; defaults to the dashboard language (the incident page can force the original). */
  textLanguage?: string;
}) {
  const { can } = useAuth();
  const { t, language } = useI18n();
  const approval = localizeApproval(original, textLanguage ?? language).value;
  const [decision, setDecision] = useState<"approve" | "reject" | null>(null);
  const pending = approval.status === "pending";
  const allowed = can(P.approvalsDecide);
  const risk = riskWords(approval.risk_level, t);
  const executionError = typeof approval.execution_result.error === "string" ? approval.execution_result.error : null;
  return (
    <Card className={cn("p-5", pending && "border-warn/45 shadow-[0_0_0_5px_color-mix(in_oklab,var(--color-warn)_6%,transparent)]")}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.14em] text-ai">
            <Bot className="size-3.5" aria-hidden />
            {t("decision.aiProposes")}
          </p>
          <h3 className="mt-1.5 font-display text-xl font-semibold tracking-tight">{approvalSentence(approval, t)}</h3>
          {showIncident && <IncidentLink id={approval.incident_id} />}
        </div>
        <ApprovalStatusBadge status={approval.status} />
      </div>

      <div className="mt-4 grid gap-4 md:grid-cols-3">
        <Section title={t("decision.why")}>
          <p className="whitespace-pre-wrap">{approval.reasoning}</p>
        </Section>
        <Section title={t("decision.impact")}>
          <p className="whitespace-pre-wrap">{approval.expected_impact}</p>
        </Section>
        <Section title={t("decision.risk")}>
          <StatusText tone={risk.tone}>{risk.label}</StatusText>
          <p className="mt-0.5 text-[13px] text-muted">{risk.explanation}</p>
        </Section>
      </div>

      {!pending && (
        <div className="mt-4 space-y-1 rounded-xl bg-surface-0 px-3.5 py-2.5 text-[13px]">
          {approval.decided_by && (
            <p className="flex items-center gap-2">
              {approval.status === "rejected" || approval.status === "expired" ? (
                <XCircle className="size-4 text-muted" aria-hidden />
              ) : (
                <CheckCircle2 className="size-4 text-ok" aria-hidden />
              )}
              {approval.status === "expired"
                ? t("decision.expiredAt", { at: formatDateTime(approval.decided_at) })
                : t("decision.decidedBy", { by: approval.decided_by, at: formatDateTime(approval.decided_at) })}
              {approval.decision_comment ? ` — “${approval.decision_comment}”` : ""}
            </p>
          )}
          {approval.executed_at && (
            <p className={cn("flex items-center gap-2", executionError ? "text-bad" : "text-ok")}>
              {executionError ? <XCircle className="size-4" aria-hidden /> : <CheckCircle2 className="size-4" aria-hidden />}
              {executionError ? t("decision.executionFailed", { error: executionError }) : t("decision.executed", { at: formatDateTime(approval.executed_at) })}
            </p>
          )}
        </div>
      )}

      {pending && (
        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-border pt-4">
          <span className="flex items-center gap-1.5 text-xs text-muted">
            <Clock className="size-3.5" aria-hidden /> {t("decision.expires", { when: timeUntil(approval.expires_at) })}
          </span>
          {allowed ? (
            <div className="flex gap-2">
              <Button variant="danger" size="lg" icon={<X />} onClick={() => setDecision("reject")}>
                {t("decision.reject")}
              </Button>
              <Button variant="success" size="lg" icon={<Check />} onClick={() => setDecision("approve")}>
                {t("decision.approve")}
              </Button>
            </div>
          ) : (
            <span className="text-[13px] text-muted">{t("decision.notAllowed")}</span>
          )}
        </div>
      )}

      <details className="group mt-3 text-[13px]">
        <summary className="flex cursor-pointer list-none items-center gap-1 text-xs text-muted hover:text-fg [&::-webkit-details-marker]:hidden">
          <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" aria-hidden />
          {t("decision.technical")}
        </summary>
        <div className="mt-2 space-y-2 rounded-xl bg-surface-0 p-3.5">
          <KeyValue
            items={[
              [t("decision.tech.action"), <span key="a" className="font-mono">{approval.action}</span>],
              [t("decision.tech.parameters"), <span key="p" className="font-mono">{JSON.stringify(approval.parameters)}</span>],
              [t("decision.tech.requestedBy"), `${approval.requested_by} · ${timeAgo(approval.requested_at)}`],
              [t("decision.tech.id"), <span key="i" className="font-mono text-xs">{approval.id}</span>],
            ]}
          />
          {approval.evidence.length > 0 && (
            <ul className="space-y-1">
              {approval.evidence.map((e, i) => (
                <li key={i} className="text-xs">
                  <span className="font-medium">{evidenceCard(e.evidence_id ?? "", e.relevance ?? "", t).kind}</span> <span className="font-mono text-muted">{e.evidence_id}</span> {evidenceCard(e.evidence_id ?? "", e.relevance ?? "", t).text}
                </li>
              ))}
            </ul>
          )}
          {approval.agent_run_id && (
            <Link to={`/agent/${approval.agent_run_id}`} className="text-xs font-medium text-accent hover:underline">{t("decision.tech.run")}</Link>
          )}
        </div>
      </details>
      {decision && <DecisionDialog approval={approval} decision={decision} onClose={() => setDecision(null)} />}
    </Card>
  );
}

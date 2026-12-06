// Notifications in the reader's language. The notification service writes them from fixed English templates
// (notifications/rules.py); the parts that vary (incident key and title, services, rule, action, people) are read
// back out, so the text can be shown in any language. Anything that does not match is shown as stored.

import type { Notification, Severity } from "@/api/types";
import type { Translate } from "@/i18n";
import { actionSentence, actorName, incidentTitle, riskWords, ruleName, SEVERITY_KEYS } from "@/lib/narrative";

function action(name: string, json: string, t: Translate): string {
  try {
    return actionSentence(name, JSON.parse(json) as Record<string, unknown>, t);
  } catch {
    return name.replace(/_/g, " ");
  }
}

export function notificationText(n: Notification, t: Translate, language: string): { title: string; body: string } {
  const severity = (value: string) => (SEVERITY_KEYS[value as Severity] ? t(SEVERITY_KEYS[value as Severity]) : value);
  const lower = (value: string) => severity(value).toLocaleLowerCase(language);
  let m: RegExpExecArray | null;
  switch (n.type) {
    case "incident.created":
      if ((m = /^(INC-\d+) opened: (.+)$/.exec(n.title))) {
        const b = /^(\w+) incident affecting (.+) \(rule (.+)\)\.$/.exec(n.body);
        return {
          title: t("notif.opened", { key: m[1]!, title: incidentTitle(m[2]!, t) }),
          body: b
            ? t(b[2]!.includes(",") ? "notif.openedBody" : "notif.openedBody.one", { severity: severity(b[1]!.toLowerCase()), severityLower: lower(b[1]!.toLowerCase()), services: b[2]!, detection: b[3] === "manual" ? t("report.text.manual") : ruleName(b[3]!, t) })
            : n.body,
        };
      }
      break;
    case "incident.escalated":
      if ((m = /^(INC-\d+) escalated to (\w+): (.+)$/.exec(n.title))) {
        const b = /^Severity raised from (\w+) to (\w+); affected: (.+)\.$/.exec(n.body);
        return {
          title: t("notif.escalated", { key: m[1]!, severity: severity(m[2]!), severityLower: lower(m[2]!), title: incidentTitle(m[3]!, t) }),
          body: b ? t("notif.escalatedBody", { from: severity(b[1]!), to: severity(b[2]!), services: b[3]! }) : n.body,
        };
      }
      break;
    case "incident.failed":
      if ((m = /^(INC-\d+) needs attention: (.+)$/.exec(n.title))) {
        return { title: t("notif.failed", { key: m[1]!, title: incidentTitle(m[2]!, t) }), body: t("notif.failedBody") };
      }
      break;
    case "incident.resolved":
      if ((m = /^(INC-\d+) resolved: (.+)$/.exec(n.title))) {
        const b = /^Resolved; affected: (.+)\.$/.exec(n.body);
        return { title: t("notif.resolved", { key: m[1]!, title: incidentTitle(m[2]!, t) }), body: b ? t("notif.resolvedBody", { services: b[1]! }) : n.body };
      }
      break;
    case "approval.requested":
      if ((m = /^Approval needed: ([a-z_]+) (\{.*\})$/.exec(n.title))) {
        // The body is the AI's English reasoning; its translation lives on the approval itself.
        const risk = /Risk: (low|medium|high)\.\s*$/.exec(n.body);
        return {
          title: t("notif.approvalNeeded", { action: action(m[1]!, m[2]!, t) }),
          body: language === "en" || !risk ? n.body : t("notif.approvalNeededBody", { risk: riskWords(risk[1] as "low" | "medium" | "high", t).label }),
        };
      }
      break;
    case "approval.decided":
      if ((m = /^Approval (approved|rejected|expired): ([a-z_]+) (\{.*\})$/.exec(n.title))) {
        const b = /^Decided by ([^:]+?)(?:: (.*))?\.?$/s.exec(n.body);
        return {
          title: t("notif.approvalDecided", { status: t(`notif.status.${m[1]}` as "notif.status.approved"), action: action(m[2]!, m[3]!, t) }),
          // An expiry is announced as a decision by "system" with the note "expired".
          body: m[1] === "expired" ? t("event.expired") : b ? (b[2] ? t("notif.decidedByNote", { who: actorName(b[1]!, t), note: b[2] }) : t("notif.decidedBy", { who: actorName(b[1]!, t) })) : n.body,
        };
      }
      break;
    case "remediation.executed":
    case "remediation.failed":
      if ((m = /^Remediation (succeeded|failed): ([a-z_]+) (\{.*\})$/.exec(n.title))) {
        const b = /^Executed by (.+?)(?:: (.*))?\.$/s.exec(n.body);
        return {
          title: t(m[1] === "succeeded" ? "notif.fixSucceeded" : "notif.fixFailed", { action: action(m[2]!, m[3]!, t) }),
          body: b ? (b[2] ? t("notif.executedByError", { who: actorName(b[1]!, t), error: b[2] }) : t("notif.executedBy", { who: actorName(b[1]!, t) })) : n.body,
        };
      }
      break;
  }
  return { title: n.title, body: n.body };
}

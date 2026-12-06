import { describe, expect, it } from "vitest";

import type { Incident, Notification, TimelineEvent } from "@/api/types";
import { layers } from "@/components/DependencyGraph";
import { translate } from "@/i18n";
import { formatBytes, formatDuration, formatPercent, formatSpan, humanize, setFormatLanguage, timeAgo, timeUntil } from "@/lib/format";
import { TRANSITIONS } from "@/lib/incidents";
import { localizeAnalysis, localizeApproval, localizePlan } from "@/lib/localize";
import { actorName, evidenceCard, evidenceText, eventText, incidentDescription, incidentTitle, nextStep, resolutionText, ruleName } from "@/lib/narrative";
import { notificationText } from "@/lib/notifications";
import { hasAll, P } from "@/lib/permissions";
import { type ReportFacts, reportText } from "@/lib/report";
import { groupPhases, milestones } from "@/lib/story";
import { matches } from "@/pages/LogExplorerPage";

describe("format", () => {
  it("formats durations, percentages, bytes and relative times", () => {
    expect(formatDuration(null)).toBe("–");
    expect(formatDuration(0.25)).toBe("250 ms");
    expect(formatDuration(42)).toBe("42s");
    expect(formatDuration(125)).toBe("2m 5s");
    expect(formatDuration(239.6)).toBe("4m 0s");
    expect(formatDuration(59.7)).toBe("1m 0s");
    expect(formatDuration(7200)).toBe("2h 0m");
    expect(formatPercent(0.0532)).toBe("5.3%");
    expect(formatSpan(0.3)).toBe("<1s");
    expect(formatSpan(42)).toBe("42s");
    setFormatLanguage("tr");
    try {
      // Turkish: one space before the unit, the percent sign first, a decimal comma.
      expect(formatDuration(42)).toBe("42 sn");
      expect(formatDuration(9.5)).toBe("9,5 sn");
      expect(formatSpan(0.3)).toBe("<1 sn");
      expect(formatPercent(0.0532)).toBe("%5,3");
    } finally {
      setFormatLanguage("en");
    }
    expect(formatBytes(2048)).toBe("2.0 KB");
    expect(humanize("restart_demo_service")).toBe("Restart demo service");
    const now = Date.parse("2026-12-05T12:00:00Z");
    expect(timeAgo("2026-12-05T11:50:00Z", now)).toBe("10m ago");
    expect(timeUntil("2026-12-05T12:30:00Z", now)).toBe("in 30m");
    expect(timeUntil("2026-12-05T11:00:00Z", now)).toBe("now");
  });
});

describe("permissions and lifecycle", () => {
  it("checks every required permission", () => {
    expect(hasAll(["incidents:write", "agent:run"], P.incidentsWrite, P.agentRun)).toBe(true);
    expect(hasAll(["incidents:write"], P.incidentsWrite, P.agentRun)).toBe(false);
    expect(hasAll(undefined, P.incidentsWrite)).toBe(false);
  });

  it("mirrors the incident state machine", () => {
    expect(TRANSITIONS.RESOLVED).toEqual([]);
    expect(TRANSITIONS.AWAITING_APPROVAL).toContain("RESOLVING");
    expect(TRANSITIONS.OPEN).not.toContain("FAILED");
  });
});

describe("dependency layers", () => {
  it("places callers left of their dependencies", () => {
    const l = layers({
      nodes: [
        { id: "order", label: "order", kind: "demo", status: "healthy" },
        { id: "payment", label: "payment", kind: "demo", status: "healthy" },
      ],
      edges: [{ source: "order", target: "payment" }, { source: "payment", target: "postgres" }],
    });
    expect([l.get("order"), l.get("payment"), l.get("postgres")]).toEqual([0, 1, 2]);
  });
});

describe("live log filter", () => {
  const entry = {
    id: 1, timestamp: "", service: "payment-service", level: "ERROR" as const, message: "Database connection failed",
    logger: null, request_id: null, trace_id: null, exception_type: "ConnectionRefusedError",
  };
  it("applies service, level and text filters", () => {
    expect(matches(entry, { q: "", service: "", levels: [] })).toBe(true);
    expect(matches(entry, { q: "refused", service: "payment-service", levels: ["ERROR"] })).toBe(true);
    expect(matches(entry, { q: "", service: "order-service", levels: [] })).toBe(false);
    expect(matches(entry, { q: "", service: "", levels: ["INFO"] })).toBe(false);
    expect(matches(entry, { q: "timeout", service: "", levels: [] })).toBe(false);
  });
});

describe("next step", () => {
  const t = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) => translate("en", key, vars);
  const waiting = { status: "AWAITING_APPROVAL", ai_analysis: null, resolution_summary: null } as unknown as Incident;
  it("asks for a decision, reports an approved fix, or hands the incident back", () => {
    expect(nextStep(waiting, t, { canDecide: true, hasPendingApproval: true }).action).toBe("decide");
    // Approved but not yet executing: nobody has to act, and it was not rejected.
    expect(nextStep(waiting, t, { canDecide: true, hasPendingApproval: false, fixApproved: true }).title).toBe("Fix approved");
    expect(nextStep(waiting, t, { canDecide: true, hasPendingApproval: false }).title).toBe("Handed back to the team");
  });
});

describe("AI text translations", () => {
  const analysis = {
    summary: "Pool broken", primary_hypothesis: { title: "No DB", description: "Refused", likelihood: 0.9 },
    alternative_hypotheses: [], confidence: 0.9, confidence_level: "high" as const,
    evidence: [{ evidence_id: "log:1", relevance: "Refused" }], recommended_next_steps: ["Restart"],
    translations: {
      tr: { summary: "Havuz bozuk", primary_hypothesis: { title: "Veritabanı yok", description: "Reddedildi" },
        alternative_hypotheses: [], evidence: [{ relevance: "Reddedildi" }], recommended_next_steps: ["Yeniden başlat"] },
    },
  };
  it("overlays only text and keeps IDs, confidence and actions from the original", () => {
    const { value, translated } = localizeAnalysis(analysis, "tr");
    expect(translated).toBe(true);
    expect(value.summary).toBe("Havuz bozuk");
    expect(value.evidence).toEqual([{ evidence_id: "log:1", relevance: "Reddedildi" }]);
    expect(value.primary_hypothesis.likelihood).toBe(0.9);
    expect(value.confidence).toBe(0.9);
  });
  it("falls back to English for English, a missing language or a translation of another shape", () => {
    expect(localizeAnalysis(analysis, "en").translated).toBe(false);
    expect(localizeAnalysis({ ...analysis, translations: {} }, "tr").value.summary).toBe("Pool broken");
    const broken = { ...analysis, translations: { tr: { ...analysis.translations.tr, evidence: [] } } };
    expect(localizeAnalysis(broken, "tr").translated).toBe(false);
    const plan = { summary: "s", actions: [{ action: "restart_demo_service", parameters: { service: "a" }, rationale: "r", expected_impact: "e" }],
      translations: { tr: { summary: "ö", actions: [], rollback_plan: "", verification_steps: [] } } };
    expect(localizePlan(plan, "tr").translated).toBe(false);
  });
  it("uses the approval's stored translation", () => {
    const approval = { reasoning: "Because", expected_impact: "Downtime", translations: { tr: { reasoning: "Çünkü", expected_impact: "Kesinti" } } };
    expect(localizeApproval(approval as never, "tr").value.reasoning).toBe("Çünkü");
    expect(localizeApproval(approval as never, "en").value.reasoning).toBe("Because");
  });
});

describe("detection texts", () => {
  const tr = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) => translate("tr", key, vars);
  it("shows rule-generated incident titles and rule names in the user's language", () => {
    expect(incidentTitle("Database connection failures in payment-service", tr)).toBe("payment-service veritabanı bağlantı hataları");
    expect(incidentTitle("Repeated KeyError in order-service", tr)).toBe("order-service içinde tekrarlayan KeyError");
    expect(incidentTitle("Checkout page is blank", tr)).toBe("Checkout page is blank"); // written by a person
    expect(ruleName("high_latency", tr)).toBe("Aşırı yanıt gecikmesi");
    expect(ruleName("custom_rule", tr)).toBe("custom rule");
  });
});

describe("timeline and resolution texts", () => {
  const en = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) => translate("en", key, vars);
  const tr = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) => translate("tr", key, vars);
  const event = (type: string, message: string, data: Record<string, unknown> = {}, actor = "AI Agent Service"): TimelineEvent => ({
    id: `${type}-${message.length}`,
    occurred_at: "2026-12-05T19:55:35Z",
    type,
    actor,
    message,
    data,
  });

  it("builds sentences from the event data, in the reader's language", () => {
    const status = event("status_changed", "Status changed from OPEN to INVESTIGATING: AI investigation started (run 2c47959a)", { from: "OPEN", to: "INVESTIGATING" });
    expect(eventText(status, tr, "tr")).toBe("Durum: Açık → Yapay zekâ inceliyor");
    // The platform's own explanation is dropped; a person's note is kept as written.
    expect(eventText(status, en, "en")).toBe("Status: Open → AI is investigating");
    const manual = event("status_changed", "Status changed from OPEN to RESOLVED: Fixed by hand", { from: "OPEN", to: "RESOLVED" }, "admin@agentops.local");
    expect(eventText(manual, tr, "tr")).toBe("Durum: Açık → Çözüldü: Fixed by hand");

    const requested = event("approval_requested", 'Approval requested: restart_demo_service {"service":"payment-service"}', { action: "restart_demo_service" });
    expect(eventText(requested, tr, "tr")).toBe("Onay istendi: payment-service servisini yeniden başlat");
    const executed = event("remediation_executed", "restart_demo_service succeeded", { result: { service: "payment-service" } }, "MCP Server (approval checks)");
    expect(eventText(executed, en, "en")).toBe("Restart payment-service: succeeded");
    expect(actorName(executed.actor, tr)).toBe("MCP sunucusu (onay denetimi)");

    const created = event("created", "Incident detected by rule db_connection_failure: 3 database connection errors within 60s.", { rule_id: "db_connection_failure" }, "detector");
    expect(eventText(created, en, "en")).toBe("Detected: Database connection failures: 3 database connection errors within 60s.");
    expect(eventText(created, tr, "tr")).toBe("Tespit edildi: Veritabanı bağlantı hataları");
    expect(eventText(event("comment", "Looking into it"), tr, "tr")).toBe("Looking into it");
  });

  it("translates the AI agent's resolution summary and keeps a person's own", () => {
    const summary = 'Resolved by the AI agent after human approval: restart_demo_service {"service": "payment-service"} succeeded (approved by admin@agentops.local). Recovery verified: payment-service healthy.';
    expect(resolutionText(summary, tr)).toBe(
      "Yapay zekâ ajanı, insan onayından sonra çözdü: payment-service servisini yeniden başlat (admin@agentops.local onayladı). Toparlanma doğrulandı: payment-service sağlıklı.",
    );
    expect(resolutionText("Rolled back the deploy", tr)).toBe("Rolled back the deploy");
  });

  it("names knowledge-base evidence by its source and drops repeated headings", () => {
    expect(evidenceCard("doc:1:a", "incident: INC-0007: Database down — INC-0007: Database down", en)).toEqual({ kind: "Past incident", text: "INC-0007: Database down" });
    expect(evidenceCard("doc:1:c", "Past incident: INC-0019: Excessive response latency on order-service — INC-0019: Excessive response latency on order-service > Timeline", tr)).toEqual({ kind: "Geçmiş olay", text: "INC-0019: order-service aşırı yanıt gecikmesi" });
    expect(evidenceCard("doc:1:b", "Runbook: Database outage — Recovery", tr)).toEqual({ kind: "Runbook", text: "Database outage — Recovery" });
    expect(evidenceCard("log:5", "[ERROR] payment-service", en)).toEqual({ kind: "Log line", text: "[ERROR] payment-service" });
  });
});

describe("incident story", () => {
  const incident = { created_at: "2026-12-05T10:00:00Z", resolved_at: "2026-12-05T10:05:00Z" } as Incident;
  const at = (minute: number, type: string): TimelineEvent => ({ id: `${type}-${minute}`, occurred_at: `2026-12-05T10:0${minute}:00Z`, type, actor: "x", message: "", data: {} });

  it("tells the decision and fix that led to the recovery", () => {
    const events = [at(1, "approval_requested"), at(1, "approval_rejected"), at(2, "approval_requested"), at(3, "approval_approved"), at(3, "remediation_failed"), at(4, "remediation_executed")];
    const m = milestones(incident, events);
    expect(m.decided?.id).toBe("approval_approved-3");
    expect(m.executed?.id).toBe("remediation_executed-4");
    expect(m.requested?.id).toBe("approval_requested-2");
    expect(m.fixed).toBe(true);
    expect(milestones(incident, [at(1, "approval_rejected")]).fixed).toBe(false);
  });

  it("starts verification when the fix finished", () => {
    const events = [at(1, "created"), at(2, "remediation_executed"), at(4, "signal_correlated"), at(5, "report_generated")];
    const verify = groupPhases(events).find((g) => g.phase === "verify");
    expect(verify?.start).toBe("2026-12-05T10:02:00Z");
  });
});

describe("incident report in the reader's language", () => {
  const tr = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) => translate("tr", key, vars);
  const en = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) => translate("en", key, vars);
  const incident = {
    severity: "high",
    status: "RESOLVED",
    affected_services: ["payment-service", "order-service"],
    rule_id: "db_connection_failure",
    created_at: "2026-12-05T20:45:43Z",
    resolution_summary:
      'Resolved by the AI agent after human approval: restart_demo_service {"service": "payment-service"} succeeded (approved by admin@agentops.local). Recovery verified: payment-service healthy.',
    ai_analysis: null,
  } as unknown as Incident;
  const facts: ReportFacts = {
    severity: "high",
    status: "RESOLVED",
    affected_services: ["payment-service", "order-service"],
    rule_id: "db_connection_failure",
    created_at: "2026-12-05T20:45:43Z",
    time_to_resolve_seconds: 54,
    root_cause: { summary: "payment-service cannot reach its database.", confidence: 0.95 },
    remediation: {
      approvals: [
        { action: "restart_demo_service", parameters: { service: "payment-service" }, status: "rejected", decided_by: "system", comment: "Incident resolved before the action was executed" },
        { action: "restart_demo_service", parameters: { service: "payment-service" }, status: "executed", decided_by: "admin@agentops.local", comment: "Go ahead", executed_at: "2026-12-05T20:46:17Z" },
      ],
    },
    preventive_recommendations: ["Check the pool"],
  };

  it("writes summary, fix and outcome from the recorded facts", () => {
    setFormatLanguage("tr"); // dates and durations follow the UI language, as in the app
    const text = reportText(facts, incident, tr, "tr");
    setFormatLanguage("en");
    expect(text.summary).toMatch(/^payment-service, order-service servislerini etkileyen yüksek önemde bir olay; .+ “Veritabanı bağlantı hataları” kuralıyla tespit edildi\. Kök neden: payment-service cannot reach its database \(Yapay zekânın güveni %95\)\.$/);
    expect(text.fix[0]).toBe("payment-service servisini yeniden başlat: sistem reddetti; çalıştırılmadı.");
    expect(text.fix[1]).toMatch(/^payment-service servisini yeniden başlat: admin@agentops\.local onayladı \(“Go ahead”\), .+ tarihinde çalıştırıldı, başarılı oldu\.$/);
    expect(text.fix[2]).toBe("Toparlanma doğrulandı: payment-service sağlıklı.");
    expect(text.outcome).toMatch(/^Tespitten 54 sn sonra çözüldü\. Yapay zekâ ajanı, insan onayından sonra çözdü: /);
    expect(reportText(facts, incident, en, "en").fix[2]).toBe("Recovery verified: payment-service healthy.");
  });

  it("says when a person resolved the incident without a fix", () => {
    const manual = { ...facts, remediation: { approvals: [] }, resolution_summary: "Rolled back the deploy" };
    expect(reportText(manual, { ...incident, resolution_summary: "Rolled back the deploy" }, en, "en").fix).toEqual(["Resolved by hand: Rolled back the deploy"]);
  });
});

describe("notifications and evidence texts in the reader's language", () => {
  const tr = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) => translate("tr", key, vars);
  const en = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) => translate("en", key, vars);
  const note = (type: string, title: string, body: string) => ({ id: "n", type, severity: "high", title, body, incident_id: null, link: null, audience_role: null, created_at: "", read: false }) as Notification;

  it("reads the notification templates back into the chosen language", () => {
    expect(notificationText(note("incident.created", "INC-0060 opened: Database connection failures in payment-service", "High incident affecting payment-service (rule db_connection_failure)."), tr, "tr")).toEqual({
      title: "INC-0060 açıldı: payment-service veritabanı bağlantı hataları",
      body: "payment-service servisini etkileyen yüksek önemde olay (Veritabanı bağlantı hataları).",
    });
    expect(notificationText(note("remediation.executed", 'Remediation succeeded: restart_demo_service {"service": "payment-service"}', "Executed by MCP Server (approval checks)."), en, "en").title).toBe("Fix succeeded: Restart payment-service");
    expect(notificationText(note("approval.decided", 'Approval expired: restart_demo_service {"service": "order-service"}', "Decided by system: expired"), tr, "tr").body).toBe("Onay kullanılmadan süresi doldu");
    expect(notificationText(note("something.else", "Custom", "Text"), tr, "tr")).toEqual({ title: "Custom", body: "Text" });
  });

  it("translates the detector's and the collector's evidence summaries", () => {
    expect(evidenceText("Excessive response latency: 2297.8 ms (threshold 1500.0 ms, 2 consecutive checks)", tr)).toBe("Aşırı yanıt gecikmesi: 2297.8 ms (eşik 1500.0 ms, art arda 2 kontrol)");
    expect(evidenceText("order-service status=healthy", tr)).toBe("order-service durumu: Çalışıyor");
    expect(incidentDescription("Readiness probe failed for 2 consecutive checks.", tr)).toBe("Hazırlık kontrolü art arda 2 kez başarısız oldu.");
    expect(incidentDescription("3 database connection errors within 60s.", tr)).toBe("60 saniye içinde 3 veritabanı bağlantı hatası.");
    expect(incidentDescription("Checkout is broken for some users", tr)).toBe("Checkout is broken for some users");
    setFormatLanguage("tr");
    const series = evidenceText("latency_p95_ms for order-service: latest=1e+04 max=1e+04", tr);
    setFormatLanguage("en");
    expect(series).toBe("order-service için Yanıt süresi p95 (ms): son 10.000, en yüksek 10.000");
    expect(evidenceText("[ERROR] payment-service (ConnectionRefusedError)", tr)).toBe("[ERROR] payment-service (ConnectionRefusedError)");
  });
});

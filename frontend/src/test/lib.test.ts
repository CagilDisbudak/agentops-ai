import { describe, expect, it } from "vitest";

import type { Incident } from "@/api/types";
import { layers } from "@/components/DependencyGraph";
import { translate } from "@/i18n";
import { formatBytes, formatDuration, formatPercent, humanize, timeAgo, timeUntil } from "@/lib/format";
import { TRANSITIONS } from "@/lib/incidents";
import { nextStep } from "@/lib/narrative";
import { hasAll, P } from "@/lib/permissions";
import { matches } from "@/pages/LogExplorerPage";

describe("format", () => {
  it("formats durations, percentages, bytes and relative times", () => {
    expect(formatDuration(null)).toBe("–");
    expect(formatDuration(0.25)).toBe("250 ms");
    expect(formatDuration(42)).toBe("42 s");
    expect(formatDuration(125)).toBe("2m 5s");
    expect(formatDuration(7200)).toBe("2h 0m");
    expect(formatPercent(0.0532)).toBe("5.3%");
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

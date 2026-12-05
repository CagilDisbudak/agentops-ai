// The story of one incident, read from its timeline: when it was detected, when the AI found the cause, when a
// person decided, when the fix ran and when recovery was verified, and how the timeline groups into phases.

import type { Incident, TimelineEvent } from "@/api/types";

export interface Milestones {
  detected: string;
  cause?: TimelineEvent;
  requested?: TimelineEvent;
  decided?: TimelineEvent;
  executed?: TimelineEvent;
  resolved: string | null;
  /** A fix ran successfully: "fix applied" and "recovery verified" describe what happened. */
  fixed: boolean;
}

const time = (iso: string) => Date.parse(iso);

export function sortEvents(events: TimelineEvent[]): TimelineEvent[] {
  return events.map((e, i) => ({ e, i })).sort((a, b) => time(a.e.occurred_at) - time(b.e.occurred_at) || a.i - b.i).map(({ e }) => e);
}

export function milestones(incident: Incident, events: TimelineEvent[]): Milestones {
  const sorted = sortEvents(events);
  const first = (types: string[]) => sorted.find((e) => types.includes(e.type));
  const lastBefore = (types: string[], before?: TimelineEvent) =>
    [...sorted].reverse().find((e) => types.includes(e.type) && (!before || time(e.occurred_at) <= time(before.occurred_at)));
  // The execution that counts is the last successful one (a failed attempt may come first), else the last attempt;
  // the decision that counts is the one that led to it (a rejection or an expired approval may come before).
  const executed = lastBefore(["remediation_executed"]) ?? lastBefore(["remediation_failed"]);
  const decided = executed ? lastBefore(["approval_approved"], executed) : lastBefore(["approval_approved", "approval_rejected"]);
  return {
    detected: incident.created_at,
    cause: first(["analysis_ready"]),
    requested: decided ? lastBefore(["approval_requested"], decided) : first(["approval_requested"]),
    decided,
    executed,
    resolved: incident.resolved_at,
    fixed: executed?.type === "remediation_executed",
  };
}

/** Seconds between two timestamps, or null when one is missing. */
export function secondsBetween(from: string | null | undefined, to: string | null | undefined): number | null {
  if (!from || !to) return null;
  return Math.max(0, (time(to) - time(from)) / 1000);
}

// -- phases ----------------------------------------------------------------------------------------------
export type Phase = "detect" | "investigate" | "decide" | "fix" | "verify";

const TYPE_PHASE: Record<string, Phase> = {
  created: "detect",
  analysis_ready: "investigate",
  approval_requested: "decide",
  approval_approved: "decide",
  approval_rejected: "decide",
  remediation_executed: "fix",
  remediation_failed: "fix",
  report_generated: "verify",
};

const STATUS_PHASE: Record<string, Phase> = {
  OPEN: "detect",
  INVESTIGATING: "investigate",
  AWAITING_APPROVAL: "decide",
  RESOLVING: "fix",
  RESOLVED: "verify",
  FAILED: "fix",
};

/** Repeated and correlated detector signals: useful for engineers, noise for everyone else. */
export const SIGNAL_EVENTS = new Set(["signal_correlated", "signal_repeated"]);

export interface PhaseGroup {
  phase: Phase;
  events: TimelineEvent[];
  start: string;
  end: string;
}

/** Consecutive timeline events grouped by the phase of the incident they happened in. */
export function groupPhases(events: TimelineEvent[]): PhaseGroup[] {
  const groups: PhaseGroup[] = [];
  let current: Phase = "detect";
  let verifyFrom: string | null = null;
  for (const e of sortEvents(events)) {
    const target = e.type === "status_changed" ? STATUS_PHASE[String(e.data?.to ?? "")] : TYPE_PHASE[e.type];
    if (target) current = target;
    const last = groups[groups.length - 1];
    if (last && last.phase === current) {
      last.events.push(e);
      last.end = e.occurred_at;
    } else {
      // Verification starts when the fix finished, not with the first event that happens to follow it.
      const start = current === "verify" && verifyFrom ? verifyFrom : e.occurred_at;
      groups.push({ phase: current, events: [e], start, end: e.occurred_at });
    }
    // Whatever arrives after a successful fix belongs to checking that it worked.
    if (e.type === "remediation_executed") {
      current = "verify";
      verifyFrom = e.occurred_at;
    }
  }
  return groups;
}

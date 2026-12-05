import type { IncidentStatus } from "@/api/types";

/** Mirrors the backend state machine (incidents/domain.py); the backend rejects anything else with 409. */
export const TRANSITIONS: Record<IncidentStatus, IncidentStatus[]> = {
  OPEN: ["INVESTIGATING", "RESOLVED"],
  INVESTIGATING: ["AWAITING_APPROVAL", "RESOLVED", "FAILED", "OPEN"],
  AWAITING_APPROVAL: ["RESOLVING", "OPEN", "RESOLVED"],
  RESOLVING: ["RESOLVED", "FAILED"],
  FAILED: ["INVESTIGATING", "OPEN", "RESOLVED"],
  RESOLVED: [],
};

export const ACTIVE_STATUSES: IncidentStatus[] = ["OPEN", "INVESTIGATING", "AWAITING_APPROVAL", "RESOLVING", "FAILED"];

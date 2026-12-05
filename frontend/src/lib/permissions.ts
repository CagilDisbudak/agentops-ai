// Permission names granted by the backend (GET /auth/me). The UI hides or disables controls the user lacks;
// the backend enforces every one of them independently.
export const P = {
  incidentsWrite: "incidents:write",
  approvalsDecide: "approvals:decide",
  agentRun: "agent:run",
  knowledgeWrite: "knowledge:write",
  demoFaults: "demo:faults",
  auditRead: "audit:read",
  settingsWrite: "settings:write",
  usersManage: "users:manage",
} as const;

export type PermissionName = (typeof P)[keyof typeof P] | string;

export function hasAll(granted: readonly string[] | undefined, ...required: PermissionName[]): boolean {
  return !!granted && required.every((p) => granted.includes(p));
}

// One function per backend endpoint used by the dashboard, grouped by service.

import { api, download } from "./client";
import type {
  AgentRun,
  AgentRunDetail,
  AgentSettings,
  ProviderUpdate,
  AgentUsage,
  Approval,
  AskResponse,
  AuditEntry,
  Channel,
  Delivery,
  DemoService,
  DetectionRule,
  Evidence,
  Incident,
  IncidentStats,
  KnowledgeDocument,
  LogPage,
  LogStats,
  McpRegistry,
  Me,
  MetricName,
  MetricSeries,
  NotificationPage,
  Page,
  PlatformSummary,
  Report,
  ReportVersion,
  SearchHit,
  Service,
  TimelineEvent,
  TokenResponse,
  Topology,
  User,
} from "./types";

const V1 = "/api/v1";

export const auth = {
  login: (email: string, password: string) => api.post<TokenResponse>(`${V1}/auth/login`, { email, password }),
  logout: (refresh_token: string) => api.post<void>(`${V1}/auth/logout`, { refresh_token }),
  me: () => api.get<Me>(`${V1}/auth/me`),
};

export const users = {
  list: (offset = 0, limit = 100) => api.get<Page<User>>(`${V1}/users`, { offset, limit }),
  create: (body: { email: string; full_name: string; password: string; role: string }) =>
    api.post<User>(`${V1}/users`, body),
  update: (id: string, body: Partial<Pick<User, "full_name" | "role" | "is_active">>) =>
    api.patch<User>(`${V1}/users/${id}`, body),
};

export interface AuditQuery {
  action_prefix?: string;
  outcome?: string;
  resource_type?: string;
  actor_id?: string;
  limit?: number;
  offset?: number;
}

export const audit = {
  search: (q: AuditQuery) => api.get<Page<AuditEntry>>(`${V1}/audit`, { ...q }),
};

export const services = {
  list: () => api.get<Service[]>(`${V1}/services`),
  get: (name: string) => api.get<Service>(`${V1}/services/${name}`),
  topology: () => api.get<Topology>(`${V1}/services/topology`),
  summary: () => api.get<PlatformSummary>(`${V1}/metrics/summary`),
  series: (service: string, metric: MetricName, minutes = 60, step_seconds = 60) =>
    api.get<MetricSeries>(`${V1}/metrics/${service}`, { metric, minutes, step_seconds }),
};

export const demo = {
  services: () => api.get<DemoService[]>(`${V1}/demo/services`),
  inject: (service: string, body: Record<string, unknown>) => api.post<unknown>(`${V1}/demo/${service}/faults`, body),
  clear: (service: string) => api.del<unknown>(`${V1}/demo/${service}/faults`),
};

export interface LogQuery {
  q?: string;
  service?: string[];
  level?: string[];
  trace_id?: string;
  limit?: number;
  cursor?: string | null;
}

export const logs = {
  search: (q: LogQuery, signal?: AbortSignal) => api.get<LogPage>(`${V1}/logs`, { ...q }, signal),
  stats: (window_minutes = 60) => api.get<LogStats>(`${V1}/logs/stats`, { window_minutes }),
};

export interface IncidentQuery {
  status?: string[];
  severity?: string[];
  service?: string;
  q?: string;
  active?: boolean;
  /** "created" (newest first, the default) or "resolved" (most recently resolved first). */
  sort?: "created" | "resolved";
  limit?: number;
  offset?: number;
}

export const incidents = {
  search: (q: IncidentQuery) => api.get<Page<Incident>>(`${V1}/incidents`, { ...q }),
  get: (ref: string) => api.get<Incident>(`${V1}/incidents/${ref}`),
  stats: (window_hours = 24) => api.get<IncidentStats>(`${V1}/incidents/stats`, { window_hours }),
  timeline: (ref: string) => api.get<TimelineEvent[]>(`${V1}/incidents/${ref}/timeline`),
  evidence: (ref: string) => api.get<Evidence[]>(`${V1}/incidents/${ref}/evidence`),
  update: (ref: string, body: { status?: string; severity?: string; resolution_summary?: string; comment?: string }) =>
    api.patch<Incident>(`${V1}/incidents/${ref}`, body),
  comment: (ref: string, message: string) => api.post<void>(`${V1}/incidents/${ref}/comments`, { message }),
  create: (body: { title: string; description: string; severity: string; affected_services: string[] }) =>
    api.post<Incident>(`${V1}/incidents`, body),
};

export const rules = {
  list: () => api.get<DetectionRule[]>(`${V1}/rules`),
  update: (id: string, body: Partial<Pick<DetectionRule, "params" | "severity" | "enabled" | "cooldown_seconds">>) =>
    api.put<DetectionRule>(`${V1}/rules/${id}`, body),
};

export const approvals = {
  list: (q: { status?: string; incident_id?: string; limit?: number; offset?: number }) =>
    api.get<Page<Approval>>(`${V1}/approvals`, { ...q }),
  approve: (id: string, comment?: string) => api.post<Approval>(`${V1}/approvals/${id}/approve`, { comment }),
  reject: (id: string, comment: string) => api.post<Approval>(`${V1}/approvals/${id}/reject`, { comment }),
};

export const reports = {
  latest: (ref: string) => api.get<Report>(`${V1}/reports/${ref}`),
  versions: (ref: string) => api.get<ReportVersion[]>(`${V1}/reports/${ref}/versions`),
  generate: (ref: string) => api.post<Report>(`${V1}/reports/${ref}`),
  /** `language`: "en" downloads the stored English record, "tr" the report written in Turkish. */
  export: (ref: string, key: string, format: "md" | "pdf", language: "en" | "tr" = "en", version?: number) =>
    download(`${V1}/reports/${ref}/export`, { format, version, language }, `${key}-report${version ? `-v${version}` : ""}${language === "en" ? "" : `-${language}`}.${format}`),
};

export const agent = {
  runs: (q: { incident_id?: string; status?: string; limit?: number; offset?: number }) =>
    api.get<Page<AgentRun>>(`${V1}/agent/runs`, { ...q }),
  run: (id: string) => api.get<AgentRunDetail>(`${V1}/agent/runs/${id}`),
  start: (incident: string) => api.post<AgentRun>(`${V1}/agent/runs`, { incident }),
  usage: (days = 7) => api.get<AgentUsage>(`${V1}/agent/usage`, { days }),
  settings: () => api.get<AgentSettings>(`${V1}/agent/settings`),
  testProvider: (candidate?: ProviderUpdate) =>
    api.post<Record<string, unknown>>(`${V1}/agent/settings/test`, candidate),
  updateSettings: (body: ProviderUpdate) => api.put<AgentSettings>(`${V1}/agent/settings`, body),
  resetSettings: () => api.del<AgentSettings>(`${V1}/agent/settings`),
};

export const knowledge = {
  list: (q: { source_type?: string; limit?: number; offset?: number }) =>
    api.get<Page<KnowledgeDocument>>(`${V1}/knowledge/documents`, { ...q }),
  upload: (form: FormData) => api.upload<KnowledgeDocument>(`${V1}/knowledge/documents`, form),
  replace: (id: string, form: FormData) => api.upload<KnowledgeDocument>(`${V1}/knowledge/documents/${id}`, form, "PUT"),
  reindex: (id: string) => api.post<KnowledgeDocument>(`${V1}/knowledge/documents/${id}/reindex`),
  remove: (id: string) => api.del<void>(`${V1}/knowledge/documents/${id}`),
  importGithub: (repo: string, path_prefix: string) =>
    api.post<KnowledgeDocument[]>(`${V1}/knowledge/github`, { repo, path_prefix }),
  search: (query: string, filters: { source_types?: string[]; services?: string[] }, top_k = 5) =>
    api.post<SearchHit[]>(`${V1}/knowledge/search`, { query, top_k, filters }),
  ask: (question: string, language: string) => api.post<AskResponse>(`${V1}/knowledge/ask`, { question, language }),
};

export const mcp = {
  tools: () => api.get<McpRegistry>(`${V1}/mcp/tools`),
  calls: (limit = 50) => audit.search({ action_prefix: "mcp.tool", limit }),
};

export const notifications = {
  inbox: (q: { unread_only?: boolean; limit?: number; offset?: number }) =>
    api.get<NotificationPage>(`${V1}/notifications`, { ...q }),
  unread: () => api.get<{ unread: number }>(`${V1}/notifications/unread-count`),
  read: (id: string) => api.post<void>(`${V1}/notifications/${id}/read`),
  readAll: () => api.post<{ marked: number }>(`${V1}/notifications/read-all`),
  channels: () => api.get<Channel[]>(`${V1}/notifications/channels`),
  createChannel: (body: Record<string, unknown>) => api.post<Channel>(`${V1}/notifications/channels`, body),
  updateChannel: (id: string, body: Record<string, unknown>) =>
    api.patch<Channel>(`${V1}/notifications/channels/${id}`, body),
  deleteChannel: (id: string) => api.del<void>(`${V1}/notifications/channels/${id}`),
  testChannel: (id: string) =>
    api.post<{ delivered: boolean; status: number | null; error: string | null }>(
      `${V1}/notifications/channels/${id}/test`,
    ),
  deliveries: (id: string) => api.get<Delivery[]>(`${V1}/notifications/channels/${id}/deliveries`),
};

/** Centralised query keys: WebSocket events invalidate by prefix. */
export const keys = {
  me: ["me"] as const,
  services: ["services"] as const,
  topology: ["services", "topology"] as const,
  summary: ["metrics", "summary"] as const,
  series: (service: string, metric: string, minutes: number) => ["metrics", "series", service, metric, minutes] as const,
  demo: ["demo"] as const,
  logs: (q: unknown) => ["logs", q] as const,
  logStats: ["logs", "stats"] as const,
  incidents: (q: unknown) => ["incidents", "list", q] as const,
  incident: (ref: string) => ["incidents", "detail", ref] as const,
  incidentStats: ["incidents", "stats"] as const,
  timeline: (ref: string) => ["incidents", "timeline", ref] as const,
  evidence: (ref: string) => ["incidents", "evidence", ref] as const,
  rules: ["rules"] as const,
  approvals: (q: unknown) => ["approvals", q] as const,
  report: (ref: string) => ["reports", ref] as const,
  runs: (q: unknown) => ["agent", "runs", q] as const,
  run: (id: string) => ["agent", "run", id] as const,
  usage: (days: number) => ["agent", "usage", days] as const,
  agentSettings: ["agent", "settings"] as const,
  documents: (q: unknown) => ["knowledge", q] as const,
  mcpTools: ["mcp", "tools"] as const,
  mcpCalls: ["mcp", "calls"] as const,
  audit: (q: unknown) => ["audit", q] as const,
  notifications: ["notifications"] as const,
  channels: ["channels"] as const,
  users: ["users"] as const,
};

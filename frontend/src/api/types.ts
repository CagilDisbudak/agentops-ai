// DTOs mirroring the backend response schemas (see docs/api.md). Timestamps are ISO 8601 strings.

export type Role = "admin" | "engineer" | "viewer";
export type Severity = "low" | "medium" | "high" | "critical";
export type IncidentStatus = "OPEN" | "INVESTIGATING" | "AWAITING_APPROVAL" | "RESOLVING" | "RESOLVED" | "FAILED";
export type LogLevel = "DEBUG" | "INFO" | "WARNING" | "ERROR" | "CRITICAL";
export type ServiceStatus = "healthy" | "degraded" | "down" | "unknown";

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

// -- auth -------------------------------------------------------------------------------------------
export interface User {
  id: string;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  last_login_at: string | null;
  created_at: string;
}

export interface Me extends User {
  permissions: string[];
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: "bearer";
  expires_in: number;
  user: User;
}

export interface AuditEntry {
  id: string;
  occurred_at: string;
  actor_type: string;
  actor_id: string | null;
  actor_name: string | null;
  action: string;
  resource_type: string | null;
  resource_id: string | null;
  outcome: "success" | "failure" | "denied";
  details: Record<string, unknown>;
  correlation_id: string | null;
  ip_address: string | null;
  source_service: string;
}

// -- services and metrics ---------------------------------------------------------------------------
export interface Service {
  name: string;
  display_name: string;
  base_url: string;
  kind: string;
  version: string | null;
  dependencies: string[];
  status: ServiceStatus;
  status_reason: string | null;
  last_seen_at: string | null;
  last_status_change_at: string | null;
  latest_metrics: Record<string, number | boolean | null>;
  latest_metrics_at: string | null;
}

export interface PlatformSummary {
  services_total: number;
  healthy: number;
  degraded: number;
  down: number;
  unknown: number;
  request_rate: number;
  error_rate: number | null;
  avg_latency_p95_ms: number | null;
  updated_at: string | null;
}

export type MetricName =
  | "cpu_percent"
  | "memory_mb"
  | "latency_p95_ms"
  | "request_rate"
  | "error_rate"
  | "consumer_lag"
  | "up";

export interface MetricSeries {
  service: string;
  metric: MetricName;
  step_seconds: number;
  points: { timestamp: string; value: number }[];
}

export interface Topology {
  nodes: { id: string; label: string; kind: string; status: ServiceStatus }[];
  edges: { source: string; target: string }[];
}

export interface ActiveFault {
  type: string;
  activated_at: string;
  expires_at: string | null;
  params: Record<string, unknown>;
  activated_by?: string | null;
}

export interface DemoService {
  service: string;
  reachable: boolean;
  error: string | null;
  faults: ActiveFault[];
  supported: string[];
}

// -- logs -------------------------------------------------------------------------------------------
export interface LogEntry {
  id: number;
  timestamp: string;
  ingested_at?: string;
  service: string;
  level: LogLevel;
  message: string;
  logger: string | null;
  request_id: string | null;
  trace_id: string | null;
  span_id?: string | null;
  exception_type: string | null;
  stacktrace?: string | null;
  host?: string | null;
  attributes?: Record<string, unknown>;
}

export interface LogPage {
  items: LogEntry[];
  next_cursor: string | null;
  limit: number;
}

export interface LogStats {
  window_minutes: number;
  since: string;
  by_level: Record<string, number>;
  by_service: Record<string, Record<string, number>>;
  series: { minute: string; counts: Record<string, number> }[];
}

// -- incidents --------------------------------------------------------------------------------------
export interface Hypothesis {
  title: string;
  description: string;
  likelihood?: number;
  supporting_evidence_ids?: string[];
}

export interface RootCauseAnalysis {
  summary: string;
  root_cause_service?: string | null;
  primary_hypothesis: Hypothesis;
  alternative_hypotheses: Hypothesis[];
  confidence: number;
  confidence_level: "low" | "medium" | "high";
  evidence: { evidence_id: string; relevance: string }[];
  recommended_next_steps: string[];
  prompt_injection_detected?: boolean;
  run_id?: string;
  /** The human-readable text in other dashboard languages, written by the agent after the investigation. */
  translations?: Record<string, AnalysisTranslation>;
}

export interface AnalysisTranslation {
  summary: string;
  primary_hypothesis: { title: string; description: string };
  alternative_hypotheses: { title: string; description: string }[];
  evidence: { relevance: string }[];
  recommended_next_steps: string[];
}

export interface ProposedAction {
  action: string;
  parameters: Record<string, string | number>;
  rationale: string;
  expected_impact: string;
  risk_level?: "low" | "medium" | "high";
}

export interface RemediationPlan {
  summary: string;
  actions: ProposedAction[];
  rollback_plan?: string;
  verification_steps?: string[];
  requires_approval?: boolean;
  translations?: Record<string, PlanTranslation>;
}

export interface PlanTranslation {
  summary: string;
  actions: { rationale: string; expected_impact: string }[];
  rollback_plan: string;
  verification_steps: string[];
}

export interface Incident {
  id: string;
  key: string;
  number: number;
  title: string;
  description: string;
  severity: Severity;
  status: IncidentStatus;
  source: string;
  rule_id: string | null;
  fingerprint: string | null;
  related_fingerprints: string[];
  affected_services: string[];
  occurrence_count: number;
  first_signal_at: string | null;
  created_at: string;
  updated_at: string;
  last_occurrence_at: string;
  resolved_at: string | null;
  created_by: string | null;
  ai_analysis: RootCauseAnalysis | null;
  suggested_remediation: RemediationPlan | null;
  resolution_summary: string | null;
}

export interface IncidentStats {
  window_hours: number;
  active_total: number;
  active_by_severity: Record<string, number>;
  active_by_status: Record<string, number>;
  created_in_window: number;
  resolved_in_window: number;
  mttd_seconds: number | null;
  mttr_seconds: number | null;
  top_services: { service: string; incidents: number }[];
}

export interface TimelineEvent {
  id: string;
  occurred_at: string;
  type: string;
  actor: string;
  message: string;
  data: Record<string, unknown>;
}

export interface Evidence {
  id: string;
  kind: "log" | "metric";
  ref_id: string | null;
  service: string;
  observed_at: string;
  summary: string;
  data: Record<string, unknown>;
}

export interface DetectionRule {
  id: string;
  name: string;
  kind: string;
  description: string;
  params: Record<string, number>;
  severity: Severity;
  enabled: boolean;
  cooldown_seconds: number;
}

export type ApprovalStatus = "pending" | "approved" | "rejected" | "expired" | "executing" | "executed" | "failed";

export interface Approval {
  id: string;
  incident_id: string;
  agent_run_id: string | null;
  action: string;
  parameters: Record<string, string | number | boolean>;
  reasoning: string;
  expected_impact: string;
  translations?: Record<string, { reasoning: string; expected_impact: string }>;
  risk_level: "low" | "medium" | "high";
  evidence: { evidence_id?: string; relevance?: string }[];
  status: ApprovalStatus;
  requested_by: string;
  requested_at: string;
  expires_at: string;
  decided_at: string | null;
  decided_by: string | null;
  decision_comment: string | null;
  executed_at: string | null;
  executed_by: string | null;
  execution_result: Record<string, unknown>;
}

export interface Report {
  id: string;
  incident_id: string;
  version: number;
  generated_at: string;
  generated_by: string;
  content_markdown: string;
  structured: Record<string, unknown>;
}

export interface ReportVersion {
  id: string;
  version: number;
  generated_at: string;
  generated_by: string;
}

// -- agent ------------------------------------------------------------------------------------------
export type RunStatus = "running" | "awaiting_approval" | "completed" | "failed" | "timed_out" | "cancelled";

export interface AgentRun {
  id: string;
  incident_id: string;
  incident_key: string | null;
  trigger: "auto" | "manual";
  triggered_by: string | null;
  status: RunStatus;
  provider: string;
  model: string;
  iterations: number;
  tool_calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  tokens_estimated: boolean;
  started_at: string;
  finished_at: string | null;
  error: string | null;
  total_tokens: number;
  duration_seconds: number | null;
}

export interface AgentStep {
  seq: number;
  node: string;
  kind: "node" | "tool_call" | "llm_call";
  name: string;
  status: string;
  started_at: string;
  finished_at: string;
  duration_ms: number;
  input: Record<string, unknown>;
  output: Record<string, unknown>;
  prompt_tokens: number;
  completion_tokens: number;
  error: string | null;
}

export interface AgentRunDetail extends AgentRun {
  result: {
    analysis?: RootCauseAnalysis | null;
    remediation?: RemediationPlan | null;
    approvals?: { id: string; action: string; parameters?: Record<string, unknown>; status: string; decided_by: string | null }[];
    executions?: { approval_id: string; action: string; parameters?: Record<string, unknown>; success: boolean; error: string | null }[];
    verification?: { verified: boolean; services: Record<string, { verified: boolean; status?: string }> } | null;
    outcome?: string | null;
  };
  steps: AgentStep[];
}

export interface AgentUsage {
  days: number;
  runs: number;
  total_tokens: number;
  estimated: boolean;
  avg_duration_seconds: number | null;
  by_status: Record<string, number>;
  per_day: { date: string; runs: number; prompt_tokens: number; completion_tokens: number }[];
  per_model: { model: string; runs: number; total_tokens: number }[];
}

export type StructuredMethod = "function_calling" | "json_schema" | "json_mode";

export interface ProviderUpdate {
  provider: "mock" | "openai_compatible";
  base_url?: string | null;
  model?: string | null;
  structured_method: StructuredMethod;
  temperature: number;
  /** Write-only; omit to keep the stored key (same server only). */
  api_key?: string;
  clear_api_key?: boolean;
}

export interface AgentSettings {
  provider: string;
  model: string;
  base_url: string | null;
  api_key_configured: boolean;
  structured_method: StructuredMethod;
  temperature?: number;
  /** "environment" (LLM_* variables) or "dashboard" (runtime override stored by the agent service). */
  source: "environment" | "dashboard";
  version?: number;
  updated_by?: string | null;
  updated_at?: string | null;
  error?: string | null;
  can_store_api_key?: boolean;
  allowed_hosts?: string[];
  auto_investigate: boolean;
  auto_investigate_min_severity: Severity;
  max_iterations: number;
  max_tool_calls_per_iteration: number;
  confidence_threshold: number;
  run_timeout_seconds: number;
  max_context_tokens: number;
  remediation_allowlist: string[];
}

// -- knowledge --------------------------------------------------------------------------------------
export type SourceType = "markdown" | "pdf" | "runbook" | "incident" | "architecture" | "github" | "text";

export interface KnowledgeDocument {
  id: string;
  title: string;
  source_type: SourceType;
  source_uri: string | null;
  mime_type: string;
  size_bytes: number;
  tags: string[];
  services: string[];
  status: "indexing" | "indexed" | "failed";
  chunk_count: number;
  error: string | null;
  version: number;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  indexed_at: string | null;
}

export interface Citation {
  index: number;
  document_id: string;
  title: string;
  section: string | null;
  page: number | null;
  source_uri: string | null;
  score: number;
}

export interface SearchHit {
  citation: Citation;
  text: string;
  source_type: SourceType;
  services: string[];
  tags: string[];
}

export interface AskResponse {
  answer: string;
  citations: Citation[];
  insufficient_context: boolean;
  tokens: number;
}

// -- MCP --------------------------------------------------------------------------------------------
export interface McpTool {
  name: string;
  title: string;
  description: string;
  access: "read" | "write";
  required_scope: string;
  requires_approval: boolean;
  open_world: boolean;
  input_schema: { properties?: Record<string, { type?: string; description?: string }>; required?: string[] };
}

export interface McpRegistry {
  runtime: string;
  transports: string[];
  endpoint: string;
  tools: McpTool[];
}

// -- notifications ----------------------------------------------------------------------------------
export interface Notification {
  id: string;
  type: string;
  severity: Severity;
  title: string;
  body: string;
  incident_id: string | null;
  link: string | null;
  audience_role: Role | null;
  created_at: string;
  read: boolean;
}

export interface NotificationPage extends Page<Notification> {
  unread: number;
}

export type ChannelKind = "webhook" | "slack" | "email";

export interface Channel {
  id: string;
  kind: ChannelKind;
  name: string;
  config: Record<string, unknown>;
  events: string[];
  min_severity: Severity;
  enabled: boolean;
  created_by: string;
  created_at: string;
  updated_at: string;
  problems: string[];
}

export interface Delivery {
  id: string;
  notification_id: string;
  status: "pending" | "sending" | "delivered" | "failed";
  attempts: number;
  next_attempt_at: string;
  last_error: string | null;
  response_status: number | null;
  delivered_at: string | null;
  created_at: string;
}

// -- WebSocket --------------------------------------------------------------------------------------
export type WsChannel = "logs" | "metrics" | "services" | "incidents" | "approvals" | "agent" | "notifications";

export interface WsEvent {
  channel: WsChannel;
  event_type: string;
  data: Record<string, unknown>;
}

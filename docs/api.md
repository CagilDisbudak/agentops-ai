# HTTP API Contracts

All public endpoints are served through the API Gateway under `/api/v1`. Each service also publishes its own OpenAPI document at `/docs` and `/openapi.json` (internal network). Errors use RFC 9457 problem details:

```json
{"type": "about:blank", "title": "Forbidden", "status": 403, "detail": "Missing permission: approvals:decide", "code": "forbidden", "correlation_id": "…"}
```

Pagination: list endpoints accept `limit` (max 200) and either `offset` or an opaque `cursor`, and return `{"items": [...], "total": n, "next_cursor": "…"}`.

Legend — **Perm** column lists the required permission (see RBAC matrix below). `public` = no token.

## Gateway route table

| Prefix | Upstream |
|---|---|
| `/api/v1/auth`, `/api/v1/users`, `/api/v1/audit` | auth-service |
| `/api/v1/logs` | log-service |
| `/api/v1/services`, `/api/v1/metrics` | metrics-service |
| `/api/v1/incidents`, `/api/v1/approvals`, `/api/v1/rules`, `/api/v1/reports` | incident-service |
| `/api/v1/agent` | agent-service |
| `/api/v1/knowledge` | rag-service |
| `/api/v1/mcp` | mcp-server |
| `/api/v1/notifications` | notification-service |
| `/api/v1/demo/{service}/…` | demo services (fault injection) |
| `/api/v1/dashboard/overview` | gateway (aggregates) |
| `/ws` | gateway WebSocket hub |

## Auth Service

| Method | Path | Perm | Description |
|---|---|---|---|
| POST | `/auth/login` | public (rate limited) | `{email, password}` → `{access_token, refresh_token, token_type, expires_in, user}` |
| POST | `/auth/refresh` | public (rate limited) | `{refresh_token}` → new pair (rotation; reuse revokes family) |
| POST | `/auth/logout` | authenticated | revokes the refresh token family |
| GET | `/auth/me` | authenticated | current user + permissions |
| POST | `/auth/service-token` | public (client credentials) | `{client_id, client_secret, scopes?}` → service access token |
| GET | `/users` | `users:manage` | list users |
| POST | `/users` | `users:manage` | create user |
| PATCH | `/users/{id}` | `users:manage` | update role / active / name |
| POST | `/users/{id}/password` | self or `users:manage` | change password |
| GET | `/audit` | `audit:read` | filter by actor, action, resource, outcome, time range |

## Log Collection

| Method | Path | Perm | Description |
|---|---|---|---|
| GET | `/logs` | `logs:read` | `q` (full-text), `service[]`, `level[]`, `trace_id`, `request_id`, `exception_type`, `start`, `end`, `limit` (≤500), `cursor` → `{items, next_cursor, limit}` (no total: keyset pagination over a large table) |
| GET | `/logs/{id}` | `logs:read` | single entry |
| GET | `/logs/stats` | `logs:read` | `window_minutes`, `service[]` → counts per level, per service and per minute |
| POST | `/logs/ingest` | `logs:ingest` | batch of up to 500 structured records |

## Metrics Collection

| Method | Path | Perm | Description |
|---|---|---|---|
| GET | `/services` | `services:read` | registry with current status and latest snapshot |
| GET | `/services/{name}` | `services:read` | details + dependencies |
| GET | `/services/topology` | `services:read` | nodes + edges for dependency graph |
| GET | `/metrics/{service}` | `metrics:read` | `metric`, `minutes`, `step_seconds` → bucketed time series |
| GET | `/metrics/summary` | `metrics:read` | platform-wide error rate, latency, request rate |

## Incident Management

| Method | Path | Perm | Description |
|---|---|---|---|
| GET | `/incidents` | `incidents:read` | filter `status[]`, `severity[]`, `service`, `q`, `active`, `start`, `end`, `limit`, `offset`; `sort=created` (newest first, default) or `sort=resolved` (most recently resolved first) |
| POST | `/incidents` | `incidents:write` | manual incident `{title, description, severity, affected_services}` |
| GET | `/incidents/{ref}` | `incidents:read` | `ref` = UUID, number or `INC-0042` |
| PATCH | `/incidents/{ref}` | `incidents:write` | `{status?, severity?, resolution_summary?, comment?}`; invalid transitions → 409 (audited). Resolving rejects open approvals (`approval_cancelled`) and generates a report |
| POST | `/incidents/{ref}/comments` | `incidents:write` | timeline comment |
| GET | `/incidents/{ref}/timeline` | `incidents:read` | ordered events (created, signal_repeated, signal_correlated, severity_changed, status_changed, condition_cleared, comment, analysis_ready) |
| GET | `/incidents/{ref}/evidence` | `incidents:read` | related logs and metrics, `kind=log\|metric` |
| PUT | `/incidents/{ref}/analysis` | `incidents:write` | agent attaches `{ai_analysis, suggested_remediation, summary}`; adds an `analysis_ready` timeline event |
| GET | `/incidents/stats` | `incidents:read` | `window_hours` → active by severity/status, created/resolved counts, MTTD, MTTR, top services |
| POST | `/approvals` | `incidents:write` | request approval `{incident, action (restart_demo_service\|scale_deployment\|create_github_issue), parameters (scalars), reasoning, expected_impact, risk_level, evidence?, agent_run_id?, ttl_seconds?, translations? ({"tr": {reasoning, expected_impact}}, known dashboard languages only)}` → `201` pending; an identical open request → `409`; resolved incident → `409` |
| GET | `/approvals` | `incidents:read` | filter `status` (`pending\|approved\|rejected\|expired\|executing\|executed\|failed`), `incident_id`, `limit`, `offset`; expiry is applied on read |
| GET | `/approvals/{id}` | `incidents:read` | details incl. decision and execution result |
| POST | `/approvals/{id}/approve` | `approvals:decide` | `{comment?}`; only `pending` → `approved` (otherwise `409`, audited as denied) |
| POST | `/approvals/{id}/reject` | `approvals:decide` | `{comment}` (required) |
| POST | `/approvals/{id}/validate` | service scope `approvals:validate` | `{action, parameters}`: the MCP server claims an `approved`, unexpired approval whose action and canonical parameters match exactly → `executing` (single use; conditional update, so of two concurrent claims only one succeeds); otherwise `409` with the reason |
| POST | `/approvals/{id}/complete` | service scope `approvals:validate` | `{success, result}` by the claiming executor → `executed` / `failed` |
| POST | `/reports/{ref}` | `incidents:write` | generate a new report version from stored facts (incident, timeline, evidence, AI analysis, approvals) → `201`; a version is also generated automatically whenever an incident is resolved |
| GET | `/reports/{ref}` | `incidents:read` | latest report: `content_markdown` + `structured` (executive summary, timeline, affected services, root cause, evidence, remediation, outcome, preventive recommendations) |
| GET | `/reports/{ref}/versions` | `incidents:read` | report versions, newest first |
| GET | `/reports/{ref}/export?format=md\|pdf&version=&language=en\|tr` | `incidents:read` | download as Markdown or PDF; `en` is the stored English record, `tr` is written in Turkish from the same facts (the PDF uses DejaVu when installed, as in the incident-service image) |
| GET | `/rules`, `/rules/{id}` | `incidents:read` | detection rules (8 seeded defaults) |
| PUT | `/rules/{id}` | `settings:write` | `{params?, severity?, enabled?, cooldown_seconds?}`; params validated per rule kind (audited) |

## AI Agent Service

Investigations start automatically for new incidents at or above `AUTO_INVESTIGATE_MIN_SEVERITY`
(consumer of `incidents.events`), or manually. At most one run per incident is active (`running` or
`awaiting_approval`). When the agent proposes actions it requests approvals and pauses (`awaiting_approval`); an
`approval.decided` event resumes it, approved actions are executed through MCP, recovery is verified and the incident
is resolved (or marked `FAILED` / handed back as `OPEN`).

| Method | Path | Perm | Description |
|---|---|---|---|
| POST | `/agent/runs` | `agent:run` | `{incident}` (UUID, number or `INC-key`) → `202` run (`status=running`); `409` if one is already running |
| GET | `/agent/runs` | `agent:read` | filter `incident_id`, `status` (`running\|awaiting_approval\|completed\|failed\|timed_out\|cancelled`), `limit`, `offset` |
| GET | `/agent/runs/{id}` | `agent:read` | run with `result` (`analysis`, `remediation`, rejected actions, `approvals`, `executions`, `verification`, `outcome`: `analysis_only\|rejected\|resolved\|failed\|handed_back\|resolved_manually`) and `steps` (one timeline across pause/resume: node / tool_call / llm_call with inputs, outputs, durations, tokens) |
| GET | `/agent/usage` | `agent:read` | `days` → run counts by status, tokens per day and per provider/model, average duration, `estimated` flag |
| GET | `/agent/settings` | `agent:read` | provider, model, base URL, `source` (`environment` or `dashboard`), `version`, `updated_by/at`, `error`, `can_store_api_key`, `allowed_hosts`, limits, remediation allowlist; the API key is never returned (`api_key_configured`) |
| PUT | `/agent/settings` | `settings:write` | `{provider: mock\|openai_compatible, base_url, model, structured_method, temperature, api_key?, clear_api_key?}` → applied to the next LLM call without a restart and stored for every replica; `422` for invalid URLs (credentials, query, link-local or metadata addresses, hosts outside `LLM_ALLOWED_HOSTS`), for a changed provider origin without re-entering the key, and for an API key when `SETTINGS_ENCRYPTION_KEY` is missing in production |
| DELETE | `/agent/settings` | `settings:write` | return to the environment configuration (`LLM_*`) |
| POST | `/agent/settings/test` | `settings:write` | connectivity check: without a body against the active provider, with a `PUT` body against that candidate (nothing is saved); `503` with the provider error on failure |

The environment (`LLM_*`, `AGENT_*`; see `.env.example`) is the baseline. An administrator can override the provider
from the dashboard: the override lives in `agent.llm_settings` (one row, `version` increases on every change, other
replicas compare it before each run), the API key is encrypted with Fernet using a key derived (HKDF-SHA256) from
`SETTINGS_ENCRYPTION_KEY` (development falls back to `JWT_SECRET`), and a stored key is reused only for the same
scheme, host and port. Every change, including refused ones, is audited as `agent.settings.update` /
`agent.settings.reset`. The RAG service keeps using the environment configuration.

## RAG Service

| Method | Path | Perm | Description |
|---|---|---|---|
| GET | `/knowledge/documents` | `knowledge:read` | `source_type`, `limit`, `offset` → documents with status, chunk count, version |
| POST | `/knowledge/documents` | `knowledge:write` | multipart upload (`file`, `source_type?`, `title?`, `tags`, `services` comma-separated); Markdown, text or PDF up to `MAX_UPLOAD_MB` → `201` indexed document; unreadable/empty → `422` |
| GET | `/knowledge/documents/{id}` | `knowledge:read` | document metadata |
| PUT | `/knowledge/documents/{id}` | `knowledge:write` | multipart replace content (metadata kept unless re-sent) → version + 1, old vectors replaced |
| DELETE | `/knowledge/documents/{id}` | `knowledge:write` | delete document + vectors |
| POST | `/knowledge/documents/{id}/reindex` | `knowledge:write` | re-chunk and re-embed stored content (e.g. after changing the embedding model) |
| POST | `/knowledge/github` | `knowledge:write` | `{repo: "owner/name", ref?, path_prefix: "docs/"}` imports `README.md` and Markdown under the prefix; idempotent (unchanged files are skipped); GitHub errors → `502`; with `GITHUB_TOKEN` set, repositories outside `GITHUB_REPOSITORIES` → `403` (the token never reaches other repositories) |
| POST | `/knowledge/search` | `knowledge:read` | `{query, top_k, min_score?, filters: {source_types, services, tags}}` → chunks with score and citation (title, section, page, source URI); at most two chunks per document |
| POST | `/knowledge/ask` | `knowledge:read` | `{question, top_k, filters, language (en\|tr)}` → `{answer, citations, insufficient_context, tokens}`; sources are passed to the model as delimited untrusted text |

Resolved incidents (`incident.resolved`) are indexed automatically as `source_type=incident` documents.
Packaged runbooks for every demo failure mode and an architecture overview are seeded on startup.

## MCP Server

Streamable HTTP endpoint `POST /api/v1/mcp` (stateless, JSON responses; through the gateway or `mcp-server:8007`), bearer token required: user access tokens or service tokens with `mcp:read` and/or `mcp:write`. The same server definition runs over stdio: `python -m agentops.mcp --stdio`, acting as the service client in `SERVICE_CLIENT_ID` / `SERVICE_CLIENT_SECRET`.

| Method | Path | Perm | Description |
|---|---|---|---|
| POST | `/mcp` | `mcp:read` or `mcp:write` | MCP JSON-RPC (`tools/list`, `tools/call`, …); no token → `401`, neither scope → `403` |
| GET | `/mcp/tools` | `mcp:read` | registry: name, title, description, input schema, access, required scope, approval requirement, active runtime |

Tools (`tools/list` carries `annotations.readOnlyHint` and `_meta["agentops/access"]`, `_meta["agentops/requires_approval"]`):

| Tool | Access | Approval | Backend |
|---|---|---|---|
| `get_service_status` | read | — | metrics-service (caller's token forwarded) |
| `search_application_logs` | read | — | log-service |
| `get_service_metrics` | read | — | metrics-service |
| `search_historical_incidents` | read | — | incident-service |
| `search_knowledge_base` | read | — | rag-service |
| `get_incident` | read | — | incident-service (incident + evidence) |
| `get_kubernetes_pods` | read | — | runtime adapter (Docker: containers of the Compose project reported as pods) |
| `get_pod_logs` | read | — | runtime adapter; only pods of services in `REMEDIATION_ALLOWLIST` (platform and datastore output is not exposed) |
| `get_github_commits` | read | — | GitHub, configured repositories only |
| `create_incident_report` | write | — | incident-service `POST /reports/{ref}` |
| `restart_demo_service` | write | required | runtime adapter, allowlisted services only |
| `scale_deployment` | write | required | Kubernetes runtime, allowlisted services only |
| `create_github_issue` | write | required | GitHub, configured repositories only, `GITHUB_TOKEN` with issues:write |

Approval-gated tools take `approval_id`; all other arguments must equal the approved parameters exactly. Errors are returned as `isError` results (`Permission denied: …`, `Invalid arguments …`, adapter messages). Every call — allowed, denied, invalid or failed — is one `mcp.tool.call` audit entry (query it with `GET /audit?action=mcp.tool.call`).

## Notification Service

Notifications are created from `incidents.events` (created, escalated, failed, resolved) and `approvals.events`
(requested, decided incl. expired, executed). Audience: everyone, or a role and every higher role (approval and
remediation notifications go to engineers and admins). New notifications are announced on `notifications.events`
and pushed to dashboards over the gateway WebSocket.

| Method | Path | Perm | Description |
|---|---|---|---|
| GET | `/notifications` | user token | own + role + broadcast notifications with `read` flag; `unread_only`, `limit`, `offset`; returns `unread` count |
| GET | `/notifications/unread-count` | user token | `{unread}` |
| POST | `/notifications/{id}/read` | user token | mark read (per user); invisible notification → `404` |
| POST | `/notifications/read-all` | user token | `{marked}` |
| GET / POST | `/notifications/channels` | `settings:write` | list / create `{kind: webhook\|slack\|email, name, config, events[], min_severity, enabled}`; response includes `problems` (e.g. missing env var, SMTP not configured) |
| PATCH / DELETE | `/notifications/channels/{id}` | `settings:write` | update (config re-validated per kind) / delete |
| POST | `/notifications/channels/{id}/test` | `settings:write` | send a test message now → `{delivered, status, error, retryable}` |
| GET | `/notifications/channels/{id}/deliveries` | `settings:write` | recent deliveries with status, attempts, last error |

Channel configs: webhook `{url, secret_env?}`, Slack `{webhook_url_env}`, email `{recipients[]}`; secrets are named by
environment variable (only `NOTIFY_*` or `SLACK_*` variables), never stored. Webhooks are signed: `X-AgentOps-Signature: sha256=<hex HMAC-SHA256(secret,
"<X-AgentOps-Timestamp>." + body)>`, plus `X-AgentOps-Event` and `X-AgentOps-Delivery`; receivers should reject
timestamps older than five minutes. Targets must resolve to public addresses unless listed in
`WEBHOOK_ALLOWED_PRIVATE_HOSTS`; redirects are not followed. Deliveries are retried with exponential backoff on network
errors, `408/425/429` and `5xx` (up to `DELIVERY_MAX_ATTEMPTS`); other `4xx` fail immediately.

## Demo services (through gateway)

Business APIs of the demo services (`/api/users`, `/api/products`, `/api/inventory/check`, `/api/payments`, `/api/orders`) are internal to the cluster and exercised by the traffic generator; only fault injection is exposed through the gateway.

| Method | Path | Perm | Description |
|---|---|---|---|
| GET | `/demo/services` | `services:read` | gateway aggregation: reachability, active and supported faults per demo service |
| GET | `/demo/{service}/faults` | `services:read` | active faults |
| POST | `/demo/{service}/faults` | `demo:faults` | `{type: db_failure\|http_500\|latency\|crash\|cpu_overload\|kafka_consumer_failure, duration_seconds?, error_rate?, latency_ms?, cpu_threads?}` (audited) |
| DELETE | `/demo/{service}/faults?type=` | `demo:faults` | clear one fault type or all |

Every service also serves `GET /service-info` (name, version, kind, declared dependencies), used for the dependency graph.

## WebSocket `/ws`

1. Connect with `?token=<access_token>` (or send `{"type":"auth","token":"…"}` as first frame).
2. Subscribe: `{"type":"subscribe","channels":["logs","incidents","agent","approvals","notifications","metrics"],"filters":{"service":"payment-service","level":["ERROR","CRITICAL"]}}`.
3. Server frames: `{"channel":"logs","event_type":"log.ingested","data":{…}}`. Heartbeat `{"type":"ping"}` every 20 s.

## RBAC matrix

| Permission | viewer | engineer | admin |
|---|:-:|:-:|:-:|
| `incidents:read`, `logs:read`, `services:read`, `metrics:read`, `agent:read`, `knowledge:read`, `mcp:read` | ✅ | ✅ | ✅ |
| `incidents:write`, `approvals:decide`, `agent:run`, `knowledge:write`, `demo:faults` | | ✅ | ✅ |
| `audit:read`, `settings:write`, `users:manage` | | | ✅ |

Service scopes (client credentials only): `logs:ingest`, `approvals:validate`, `mcp:write`, `internal:read`, `internal:write`.

# Database Schemas

One PostgreSQL 16 server. Each service owns exactly one schema (two for auth). The demo services connect as `agentops_demo`, a login limited to the `demo` schema (plus read access to `public.alembic_version`), created by migration `0008` from `DEMO_DATABASE_PASSWORD`. Services never query a schema they do not own; cross-service data is obtained through HTTP APIs or Kafka events. Migrations live in `backend/migrations` (Alembic). All timestamps are `timestamptz` in UTC. Primary keys are UUIDv4 unless noted.

## `auth` (Auth Service)

```mermaid
erDiagram
    users ||--o{ refresh_tokens : has
    users {
        uuid id PK
        text email UK "lowercased"
        text full_name
        text password_hash "argon2id"
        text role "admin|engineer|viewer"
        bool is_active
        int failed_login_attempts
        timestamptz locked_until
        timestamptz last_login_at
        timestamptz created_at
        timestamptz updated_at
    }
    refresh_tokens {
        uuid id PK "jti"
        uuid user_id FK
        uuid family_id "rotation family"
        text token_hash UK "sha256"
        timestamptz expires_at
        timestamptz revoked_at
        uuid replaced_by
        text user_agent
        text ip_address
        timestamptz created_at
    }
    service_clients {
        uuid id PK
        text client_id UK
        text secret_hash "argon2id"
        text name
        text[] scopes
        bool is_active
        timestamptz created_at
    }
```

## `audit` (Auth Service)

| Column | Type | Notes |
|---|---|---|
| id | uuid PK | = `event_id` of the `audit.events` envelope (idempotency) |
| occurred_at | timestamptz | indexed desc |
| actor_type | text | `user`, `service`, `agent`, `system` |
| actor_id | text | user UUID or client id |
| actor_name | text | email or service name |
| action | text | e.g. `auth.login`, `mcp.tool.call`, `approval.approve` (indexed) |
| resource_type | text | e.g. `incident`, `mcp_tool`, `user` |
| resource_id | text | |
| outcome | text | `success`, `failure`, `denied` |
| details | jsonb | sanitized; secrets never logged |
| correlation_id | text | |
| ip_address | text | |
| source_service | text | producer |

## `logs` (Log Collection)

| Column | Type | Notes |
|---|---|---|
| id | bigint identity PK | |
| event_id | uuid UK | idempotent ingestion |
| timestamp | timestamptz | event time |
| ingested_at | timestamptz | |
| service | text | |
| level | text | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| message | text | |
| logger | text | |
| request_id / trace_id / span_id | text | indexed (trace_id, request_id) |
| exception_type | text | |
| stacktrace | text | |
| host | text | |
| attributes | jsonb | arbitrary structured fields |

Indexes: `(service, timestamp desc)`, `(level, timestamp desc)`, `trace_id`, `request_id`, GIN `to_tsvector('simple', message)`. Retention job deletes rows older than `LOG_RETENTION_DAYS`.

## `metrics` (Metrics Collection)

- `services`: `name` PK, `display_name`, `base_url`, `kind` (`demo`/`platform`), `version`, `dependencies` jsonb (declared by each service at `/service-info`), `status` (`healthy`/`degraded`/`down`/`unknown`), `status_reason`, `last_seen_at`, `last_status_change_at`, `latest_metrics` jsonb + `latest_metrics_at` (last snapshot, for fast dashboard reads), `created_at`.
- `metric_samples`: `id` bigint PK, `service`, `metric` (`cpu_percent`, `memory_mb`, `latency_p95_ms`, `request_rate`, `error_rate`, `consumer_lag`, `up`), `value` double, `timestamp`. Indexes `(service, metric, timestamp)` and `(timestamp)`; purged after `SAMPLE_RETENTION_HOURS`.

## `incidents` (Incident Management)

```mermaid
erDiagram
    incidents ||--o{ incident_events : timeline
    incidents ||--o{ incident_evidence : evidence
    incidents ||--o{ approval_requests : approvals
    incidents ||--o{ incident_reports : reports
    incidents {
        uuid id PK
        int number UK "INC-0001"
        text title
        text description
        text severity "critical|high|medium|low"
        text status "OPEN|INVESTIGATING|AWAITING_APPROVAL|RESOLVING|RESOLVED|FAILED"
        text source "detection|manual"
        text fingerprint "rule + service"
        jsonb related_fingerprints "correlated signals"
        text rule_id
        jsonb affected_services
        int occurrence_count
        timestamptz first_signal_at
        timestamptz created_at
        timestamptz last_occurrence_at
        timestamptz resolved_at
        jsonb ai_analysis
        jsonb suggested_remediation
        text resolution_summary
        text created_by
    }
    incident_events {
        uuid id PK
        uuid incident_id FK
        timestamptz occurred_at
        text type
        text actor
        text message
        jsonb data
    }
    incident_evidence {
        uuid id PK
        uuid incident_id FK
        text kind "log|metric"
        text ref_id
        text service
        timestamptz observed_at
        text summary
        jsonb data
    }
    approval_requests {
        uuid id PK
        uuid incident_id FK
        uuid agent_run_id
        text action "allowlisted tool"
        jsonb parameters
        text reasoning
        text expected_impact
        jsonb translations "{lang: {reasoning, expected_impact}}"
        text risk_level
        jsonb evidence
        text status "pending|approved|rejected|expired|executing|executed|failed"
        timestamptz requested_at
        timestamptz decided_at
        text decided_by
        text decision_comment
        text requested_by
        timestamptz expires_at
        timestamptz executed_at
        text executed_by
        jsonb execution_result
    }
    incident_reports {
        uuid id PK
        uuid incident_id FK
        int version
        text content_markdown
        jsonb structured
        timestamptz generated_at
        text generated_by
    }
    detection_rules {
        text id PK
        text name
        text kind
        jsonb params "thresholds, windows"
        text severity
        bool enabled
        int cooldown_seconds
        timestamptz updated_at
    }
```

A partial unique index on `incidents(fingerprint) WHERE status <> 'RESOLVED'` guarantees at most one unresolved incident per fingerprint even under concurrent detectors (`FAILED` still means "unresolved"; the Redis lock is an optimization, the index is the guarantee). Incident numbers come from the sequence `incidents.incident_number_seq`. `approval_requests` and `incident_reports` were added in migration `0005` (Phase 5): approval status values are `pending`, `approved`, `rejected`, `expired`, `executing` (claimed once by the MCP server), `executed`, `failed`; the parameters are compared as canonical JSON. Reports are unique per `(incident_id, version)` and store the Markdown and the structured JSON. Expiry is applied lazily when approvals are read, decided or claimed.

## `agent` (AI Agent Service)

Migration `0004`.

- `agent_runs`: `id`, `incident_id`, `incident_key`, `trigger` (`auto`, `manual`), `triggered_by`, `status` (`running`, `awaiting_approval`, `completed`, `failed`, `timed_out`, `cancelled`), `provider`, `model`, `iterations`, `tool_calls`, `prompt_tokens`, `completion_tokens`, `tokens_estimated` (true when the provider reports no usage and tokens are estimated), `started_at`, `finished_at`, `error`, `result` jsonb (`analysis`, `remediation`, `rejected_actions`, `approvals`, `executions`, `verification`, `outcome`). Indexes on `incident_id`, `status`, `started_at`. Tokens and tool calls accumulate across the segments of a paused run; `finished_at` stays empty while `awaiting_approval`. Runs still `running` when the service starts are marked `failed` ("Interrupted by a service restart"); `awaiting_approval` runs survive restarts with the PostgreSQL checkpointer (with `CHECKPOINTER=memory` they are marked failed).
- `agent_steps`: `id`, `run_id` FK (cascade), `seq`, `node`, `kind` (`node`, `tool_call`, `llm_call`), `name`, `status`, `started_at`, `finished_at`, `duration_ms`, `input` jsonb (truncated), `output` jsonb (truncated), `prompt_tokens`, `completion_tokens`, `error`. Index `(run_id, seq)`.
- LangGraph checkpoint tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) are created and migrated by `langgraph-checkpoint-postgres` on service startup (connection `search_path=agent`). Alembic ignores them (`migrations/env.py`), and downgrading `0004` drops the schema with `CASCADE`.
- `llm_settings` (migration `0007`): one row (`id = 1`) with the runtime provider override: `provider` (`mock`, `openai_compatible`, or `environment` after a reset), `base_url`, `model`, `structured_method`, `temperature`, `api_key_encrypted` (Fernet token, never returned), `version` (incremented on every change; replicas compare it before each run), `updated_by`, `updated_at`.

## `rag` (RAG Service)

Migration `0004`.

- `documents`: `id`, `title`, `source_type` (`markdown`, `pdf`, `runbook`, `incident`, `architecture`, `github`, `text`), `source_uri` (indexed; `seed://…`, `incident://…` and GitHub blob URLs make re-imports idempotent), `mime_type`, `size_bytes`, `content_hash` (sha256; unchanged content is not re-indexed), `tags` jsonb, `services` jsonb, `status` (`indexing`, `indexed`, `failed`), `chunk_count`, `error`, `version`, `created_by`, `created_at`, `updated_at`, `indexed_at`.
- `document_blobs`: `document_id` PK/FK, `content` bytea (max `MAX_UPLOAD_MB`), `extracted_text` text.
- Vectors live in Qdrant collection `agentops_knowledge` (cosine) with payload `{document_id, chunk_index, title, source_type, source_uri, section, page, tags, services, text}` and payload indexes on `document_id`, `source_type`, `tags`, `services`. Point IDs are deterministic (`uuid5(document_id, chunk_index)`); re-indexing deletes the document's points first.

## `notifications` (Notification Service)

Migration `0006`.

- `notifications`: `id`, `source_event_id` (unique: one notification per event, redeliveries are ignored), `user_id` (nullable), `audience_role` (nullable; a role includes every higher role), both null → broadcast, `type`, `severity`, `title`, `body`, `incident_id`, `link`, `created_at`. Indexes on `created_at`, `user_id`.
- `notification_reads`: `(notification_id, user_id)` PK, `read_at` — read state is per user.
- `channels`: `id`, `kind` (`webhook`, `slack`, `email`), `name` (unique), `config` jsonb (URL / recipients; secrets referenced by env var name only), `events` jsonb (empty = all types), `min_severity`, `enabled`, `created_by`, `created_at`, `updated_at`.
- `deliveries`: `id`, `notification_id` FK, `channel_id` FK (both cascade), `status` (`pending` → `sending` → `delivered` | `pending` (retry) | `failed`), `attempts`, `next_attempt_at`, `last_error`, `response_status`, `delivered_at`, `created_at`, `updated_at`. Index `(status, next_attempt_at)` for the worker; claims use a conditional update, so any number of replicas can deliver; `sending` rows older than `DELIVERY_STUCK_SECONDS` are retried.

## `demo` (Demo services)

Shared schema, but each demo service only touches its own tables:

| Table | Owner | Notes |
|---|---|---|
| `users` | user-service | seeded (25) on first start |
| `products` | inventory-service | seeded (30) with `stock`; low stock is replenished every 30 s |
| `reservations` | inventory-service | PK `order_id` makes `order.created` consumption idempotent |
| `payments` | payment-service | unique `order_id` makes payment creation idempotent |
| `orders` | order-service | `status`: `pending`, `confirmed`, `payment_failed` |

## Test databases

The fast test suite runs on SQLite; each PostgreSQL schema is emulated with an attached in-memory database, so schema-qualified names are identical. The same suite runs against PostgreSQL in CI (`TEST_DATABASE_URL`).

## Consumer idempotency

Consumer idempotency uses Redis keys `processed:{consumer_group}:{event_id}` (TTL 7 days). Handlers that write to PostgreSQL additionally rely on unique constraints (`logs.event_id`, `audit.id`) so that a Redis flush cannot create duplicates.

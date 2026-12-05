# AgentOps — AI Incident Resolution Platform

AgentOps is an open-source platform that monitors distributed microservices, detects incidents from logs and metrics, investigates them with a tool-using AI agent (LangGraph + MCP + RAG), and resolves them through **human-approved**, allowlisted remediation actions.

> **Project status: Phase 7 of 8 complete** — the platform runs the whole loop (fault → detection → AI investigation with RAG → human approval → remediation through MCP → verified recovery → resolution → report, with notifications) and ships a real-time React dashboard for all of it. Kubernetes manifests and the final security and documentation pass (Phase 8) are **not implemented yet**. Progress is tracked in [TASKS.md](TASKS.md).

![Overview](docs/images/dashboard-overview.png)

## Features

### Implemented

| Area | What works today |
|---|---|
| **Authentication** | Email/password login, Argon2id hashing, 15-min JWT access tokens, rotating opaque refresh tokens with **reuse detection** (replaying an old token revokes the whole session family), logout, account lockout, per-IP and per-account login rate limits. |
| **Authorization** | RBAC with `admin`, `engineer`, `viewer` roles mapped to fine-grained permissions, enforced in every service (zero trust behind the gateway). Client-credentials **service tokens** with explicit scopes. |
| **User management** | Admin CRUD, last-admin protection, password change (revokes sessions), idempotent bootstrap of users and service clients from a file with env-referenced secrets. |
| **Audit trail** | Every login, failure, lockout, token issuance and user change recorded with actor, outcome, IP and correlation ID; queryable API; idempotent `audit.events` Kafka consumer for other services; secrets redacted. |
| **API Gateway** | Route table for all planned services, streaming reverse proxy, JWT pre-validation, Redis sliding-window rate limits (per user / per IP), CORS, security headers, spoof-resistant `X-Forwarded-For`, 503/504 mapping for unavailable/slow upstreams, request size limits. |
| **Real-time channel** | `/ws` WebSocket hub: token auth (query or first frame, in-band re-auth), per-channel RBAC, per-user notification filtering, service/level/incident filters, heartbeat, bounded per-client queues, Kafka fan-out feed. |
| **Demo environment** | User, Order, Payment and Inventory services with a real order saga (HTTP calls + `order.created` over Kafka with idempotent stock reservation), deterministic seed data, business metrics and a traffic generator. |
| **Fault injection** | `db_failure`, `http_500`, `latency`, `crash`, `cpu_overload`, `kafka_consumer_failure` — each produces genuine symptoms (driver connection errors, unhandled exceptions, process exit, CPU saturation, a stalled consumer). RBAC-protected, audited, optional auto-expiry. |
| **Log collection** | Services ship structured JSON logs to Kafka without blocking; the log service stores them idempotently, offers full-text search (PostgreSQL GIN), filters by service/level/trace/request/exception, keyset cursor pagination, per-minute stats, HTTP ingest and retention. Every line carries `trace_id`/`request_id` (W3C `traceparent`). |
| **Metrics collection** | Service registry with health probes and dependency discovery (`/service-info`), Prometheus queries (CPU, memory, p95 latency, request rate, 5xx rate), Kafka consumer lag, snapshots and health-change events on Kafka, topology graph, platform summary and time series. |
| **Incident detection** | Eight editable rules (5xx rate, unavailability, database connection failures, CPU, memory, latency, Kafka consumer lag, repeated exceptions) evaluated on metric snapshots and logs with Redis-backed streaks, sliding windows and cooldowns. Fingerprint deduplication, dependency-aware correlation across services, severity escalation, a validated lifecycle state machine, timeline, log/metric evidence, MTTD/MTTR statistics and `incidents.events` on Kafka. |
| **AI investigation agent** | LangGraph workflow (intake → identify services → collect evidence → similar incidents → runbooks → hypothesize ⇄ evaluate → recommend → finalize) started automatically for new incidents or on demand. Produces a structured root cause analysis (primary and alternative hypotheses, confidence, cited evidence) and a remediation proposal that always requires approval. Loop controls: iteration and tool-call budgets, run and tool timeouts, retries with backoff for transient LLM errors, context trimming, token accounting. Every node, tool call and LLM call is persisted and visible through the runs API; checkpoints in PostgreSQL. |
| **No fabrication, constrained actions** | Evidence is collected by code and gets stable IDs; an analysis citing anything that was not collected is retried once and then rejected. Proposed actions are checked against an action allowlist, parameter schemas, a service allowlist and the incident's affected services. The model only ever gets read-only tools. |
| **Prompt-injection defenses** | Logs, documents and incident text are treated as untrusted data: pattern-based flagging, delimiter breakout neutralization, `<untrusted>` wrapping, size caps, guardrail system prompt, and capability enforcement in code so injected text cannot widen what the agent may do. |
| **LLM providers** | `mock` (default): deterministic, evidence-driven, offline, used by tests and the demo. `openai_compatible`: OpenAI, LM Studio, Ollama, vLLM and other OpenAI-compatible servers (tool calling + structured output). |
| **Knowledge base (RAG)** | Markdown, text and PDF upload, GitHub repository docs import, automatic indexing of resolved incidents, seeded runbooks for every demo failure mode. Heading-aware chunking, deterministic hash or OpenAI-compatible embeddings, Qdrant with metadata filters (source type, service, tag), per-document diversity, grounded answers with citations (title, section, page, source). |
| **MCP server** | Official MCP Python SDK; one server definition over Streamable HTTP (`/api/v1/mcp`, stateless) and stdio. 13 tools: service status, log search, metrics, past incidents, knowledge base, incident details, pods and pod logs (Docker or Kubernetes), GitHub commits, incident reports, and the approval-gated `restart_demo_service`, `scale_deployment`, `create_github_issue`. Bearer auth, `mcp:read` / `mcp:write` scopes, the caller's token forwarded to the owning services, every call audited. The agent discovers its tools from this server at runtime. |
| **Human-in-the-loop remediation** | The agent requests an approval per proposed action and pauses (`awaiting_approval`, checkpointed in PostgreSQL, survives restarts). A decision resumes it: approved actions are executed through MCP, recovery is verified against a fresh healthy metrics snapshot, and the incident is resolved — or marked failed / handed back. Rejections, expiry and manual resolution are handled. |
| **Notifications** | In-app inbox (broadcast or role-and-above audiences, per-user read state) for incidents created / escalated / failed / resolved, approvals and remediation results; signed webhooks (HMAC-SHA256), Slack and email channels with a durable retry queue, SSRF protection and a test endpoint; live push over the gateway WebSocket. |
| **Approvals and reports** | Approval requests with reasoning, expected impact, risk and evidence; approve/reject with audit; expiry; the MCP server claims an approval atomically for exactly one execution with exactly the approved parameters. Versioned incident reports (executive summary, timeline, root cause, evidence, remediation, outcome, recommendations) composed only from stored facts, generated on every resolution, exported as Markdown or PDF. |
| **Dashboard** | React + TypeScript, dark, real-time over WebSocket: overview KPIs and charts, live log explorer, services with metrics, dependency graph and fault simulation, incidents with AI analysis, timeline, evidence and reports, approval center, agent execution timeline, knowledge base management and search, MCP tool registry, audit log, settings (rules, notification channels, users). Every number comes from the API; permissions shape the UI. Served by nginx on the same origin as the API under a strict CSP. |
| **Event backbone** | Versioned Kafka event contracts (Pydantic), envelope with correlation IDs, idempotent consumers, exponential backoff with jitter, dead-letter topics, manual offset commits. |
| **Operability** | Structured JSON logs, correlation IDs across HTTP/Kafka, RFC 9457 problem+json errors, `/health/live` + `/health/ready` (dependency checks), Prometheus `/metrics`, graceful shutdown, production config guards. |
| **Infrastructure** | Docker Compose (PostgreSQL, Redis, Kafka KRaft + topic init, Qdrant, Prometheus, Grafana with a provisioned platform dashboard), per-service Dockerfiles (non-root, health checks), Alembic migrations, Makefile, GitHub Actions CI (lint, mypy strict, tests, integration tests, migration drift check, Compose smoke test). |

### Planned (designed, not yet implemented)

Kubernetes manifests, runtime LLM settings from the dashboard, security review and final documentation (Phase 8). See [TASKS.md](TASKS.md) for the phase plan.

## Architecture

```mermaid
flowchart LR
    ui[Dashboard] -->|REST + WebSocket| gw[API Gateway]
    gw --> auth[Auth Service]
    gw --> logs[Log Collection]
    gw --> met[Metrics Collection]
    gw -->|fault injection| demo[Demo services<br/>user · order · payment · inventory]
    gw --> inc[Incident Management]
    kf -->|snapshots · logs| inc
    inc -->|incidents.events| kf
    inc -->|topology| met
    gw -.planned.-> svc[Agent · RAG · MCP · Notifications]
    demo -->|logs.raw · demo.orders| kf[(Kafka)]
    kf --> logs
    logs -->|logs.ingested| kf
    met -->|metrics.snapshots · services.health| kf
    kf -->|live events| gw
    auth & logs & met & demo --> pg[(PostgreSQL)]
    prom[(Prometheus)] -->|scrape /metrics| demo & gw & auth & logs
    met -->|PromQL| prom
    met -->|probes| demo
    graf[Grafana] --> prom
```

The full design — service boundaries, the end-to-end incident sequence, the agent workflow, security model and ADRs — is in [ARCHITECTURE.md](ARCHITECTURE.md). Contracts: [database](docs/database.md) · [Kafka events](docs/events.md) · [HTTP API](docs/api.md) · [frontend](docs/frontend.md).

## Quick start (Docker)

Requirements: Docker with Compose v2.24+.

```bash
docker compose up --build
```

No `.env` is required for local use; to customise, copy `.env.example` to `.env`.

| URL | What |
|---|---|
| http://localhost:8000/docs | API Gateway |
| http://localhost:3001 | Grafana (`admin` / value of `GRAFANA_ADMIN_PASSWORD`, default `agentops`) |
| http://localhost:9090 | Prometheus |

Demo accounts are created on first start from [deploy/bootstrap/bootstrap.json](deploy/bootstrap/bootstrap.json); their passwords come from `DEMO_ADMIN_PASSWORD`, `DEMO_ENGINEER_PASSWORD` and `DEMO_VIEWER_PASSWORD` (development defaults are in `docker-compose.yml` — **change them for anything but local use**).

Open the dashboard at **http://localhost:3000** and sign in with one of the demo accounts from
`deploy/bootstrap/bootstrap.json` (passwords from `.env`, defaults in `docker-compose.yml`). The API stays available
directly at http://localhost:8000.

<p>
  <img src="docs/images/dashboard-agent-run.png" alt="Agent execution timeline" width="49%">
  <img src="docs/images/dashboard-services.png" alt="Dependency graph and fault simulation" width="49%">
</p>

### Try the demo environment

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"engineer@agentops.local","password":"Engineer!Pass2026"}' | jq -r .access_token)
```

The traffic generator places orders continuously. Inject a database outage into the payment service:

```bash
curl -s -X POST http://localhost:8000/api/v1/demo/payment-service/faults -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"type":"db_failure","duration_seconds":120}'
```

Within one collection interval the platform shows the symptoms:

```bash
curl -s http://localhost:8000/api/v1/services/payment-service -H "Authorization: Bearer $TOKEN" | jq '{status, status_reason}'
curl -s "http://localhost:8000/api/v1/logs?level=ERROR&limit=5" -H "Authorization: Bearer $TOKEN" | jq '.items[] | {service, message, trace_id}'
```

A few seconds later an incident is open, with the failing log lines as evidence:

```bash
curl -s "http://localhost:8000/api/v1/incidents?active=true" -H "Authorization: Bearer $TOKEN" | jq '.items[] | {key, title, severity, affected_services}'
curl -s "http://localhost:8000/api/v1/incidents/INC-0001/evidence" -H "Authorization: Bearer $TOKEN" | jq '.[].summary'
```

The agent investigates the new incident on its own and, because it proposes a restart, asks for approval and waits (a few seconds with the mock LLM):

```bash
curl -s "http://localhost:8000/api/v1/agent/runs?limit=1" -H "Authorization: Bearer $TOKEN" | jq '.items[] | {id, status, trigger}'
curl -s "http://localhost:8000/api/v1/approvals?status=pending" -H "Authorization: Bearer $TOKEN" \
  | jq '.items[] | {id, action, parameters, reasoning, expected_impact, risk_level}'
curl -s "http://localhost:8000/api/v1/incidents/INC-0001" -H "Authorization: Bearer $TOKEN" \
  | jq '{status, root_cause: .ai_analysis.summary, confidence: .ai_analysis.confidence}'
```

Approve it; the agent resumes, restarts payment-service through the MCP server, waits for a healthy metrics snapshot and resolves the incident:

```bash
APPROVAL=$(curl -s "http://localhost:8000/api/v1/approvals?status=pending" -H "Authorization: Bearer $TOKEN" | jq -r '.items[0].id')
curl -s -X POST "http://localhost:8000/api/v1/approvals/$APPROVAL/approve" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"comment":"go"}' | jq .status
sleep 30
curl -s "http://localhost:8000/api/v1/incidents/INC-0001" -H "Authorization: Bearer $TOKEN" | jq '{status, resolution_summary}'
curl -s "http://localhost:8000/api/v1/reports/INC-0001/export?format=pdf" -H "Authorization: Bearer $TOKEN" -o INC-0001.pdf
curl -s "http://localhost:8000/api/v1/notifications" -H "Authorization: Bearer $TOKEN" | jq '.items[] | {type, title}'
```

Ask the knowledge base (answers cite their sources):

```bash
curl -s -X POST http://localhost:8000/api/v1/knowledge/ask -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"question":"How do I recover from database connection failures?"}' | jq '{answer, sources: [.citations[].title]}'
```

Other faults: `http_500` (`error_rate`), `latency` (`latency_ms`), `crash`, `cpu_overload`, `kafka_consumer_failure` (inventory only). `GET /api/v1/demo/services` lists active faults; `DELETE /api/v1/demo/{service}/faults` clears them. A crashed demo service stays down until it is restarted — by the agent after an approval, as shown above, or manually with `docker compose start <service>`.

## Local development

Requirements: [uv](https://docs.astral.sh/uv/) (installs Python 3.12 automatically).

```bash
make install        # uv sync --all-extras
make check          # ruff + mypy --strict + pytest
make coverage       # tests with coverage
make up-infra       # only Postgres/Redis/Kafka/Qdrant/Prometheus/Grafana in Docker
make migrate        # alembic upgrade head (DATABASE_URL)
make run-auth       # auth service on :8001
make run-gateway    # gateway on :8000
make run-logs       # log collection on :8002
make run-metrics    # metrics collection on :8003
make run-incidents  # incident management on :8004
make run-agent      # AI agent on :8005 (SERVICE_CLIENT_ID/SECRET of the agent-service client)
make run-rag        # knowledge base on :8006 (QDRANT_URL)
make run-mcp        # MCP server on :8007 (Streamable HTTP)
make run-mcp-stdio  # MCP server over stdio (SERVICE_CLIENT_ID/SECRET)
make run-notifications  # notification service on :8008
make fe-install && make fe-dev   # dashboard on :5173, proxying /api and /ws to the gateway on :8000
make fe-check       # dashboard type-check + tests
make run-demo role=order port=9002   # one demo service
```

The default test suite needs no infrastructure (SQLite, fakeredis, in-memory event bus). The same tests run against real PostgreSQL and Redis when `TEST_DATABASE_URL` and `TEST_REDIS_URL` are set (`make test-integration`), which is what CI does.

## Configuration

All services read environment variables (see [.env.example](.env.example) and `backend/src/agentops/common/config.py`).

| Variable | Default | Purpose |
|---|---|---|
| `ENVIRONMENT` | `development` | `production` refuses default/short JWT secrets and wildcard CORS |
| `DATABASE_URL` | local Postgres | async SQLAlchemy URL |
| `REDIS_URL` | `redis://localhost:6379/0` | rate limiting, locks, idempotency |
| `KAFKA_ENABLED` / `KAFKA_BOOTSTRAP_SERVERS` | `true` / `localhost:9092` | event backbone |
| `JWT_ALGORITHM` | `HS256` | `RS256` supported with `JWT_PRIVATE_KEY` (auth) / `JWT_PUBLIC_KEY` (all) |
| `JWT_SECRET` | dev value | HS256 signing secret — **must be set in production** |
| `ACCESS_TOKEN_TTL_SECONDS` / `REFRESH_TOKEN_TTL_SECONDS` | `900` / `604800` | token lifetimes |
| `LOGIN_MAX_FAILED_ATTEMPTS` / `LOGIN_LOCKOUT_SECONDS` | `5` / `900` | lockout policy |
| `BOOTSTRAP_CONFIG_FILE` | — | JSON file with users / service clients to create on startup |
| `TRUSTED_PROXY_HOPS` | `1` (gateway: `0`) | proxies in front of the service, for client-IP resolution |
| `CORS_ORIGINS` | localhost:3000,5173 | comma-separated allowed origins |
| `LOG_RETENTION_DAYS` (`RETENTION_DAYS` in the log service) | `7` | log retention |
| `MONITORED_SERVICES` | Compose service names | metrics service: `name=url` pairs to probe |
| `CONSUMER_LAG_TARGETS` | inventory, log service | metrics service: `service=group:topic` pairs |
| `PROMETHEUS_URL` / `COLLECT_INTERVAL_SECONDS` | `http://prometheus:9090` / `15` | metrics collection |
| `CORRELATION_WINDOW_SECONDS` | `600` | incident service: correlation window for related signals |
| `SERVICE_CLIENT_ID` / `SERVICE_CLIENT_SECRET` | — | client credentials of incident, agent and RAG services (see `deploy/bootstrap/bootstrap.json` for their scopes) |
| `LLM_PROVIDER` | `mock` | agent and RAG: `mock` (offline, deterministic) or `openai_compatible` |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | OpenAI / — / `gpt-4o-mini` | OpenAI-compatible endpoint; the key is optional for local servers |
| `LLM_STRUCTURED_METHOD` | `function_calling` | structured output: `function_calling`, `json_schema` or `json_mode` (pick what your model server supports) |
| `LLM_TEMPERATURE` / `LLM_TIMEOUT_SECONDS` | `0` / `60` | sampling temperature, per-call timeout |
| `AUTO_INVESTIGATE` / `AUTO_INVESTIGATE_MIN_SEVERITY` | `true` / `medium` | agent: investigate new incidents automatically from this severity up |
| `MAX_ITERATIONS` / `MAX_TOOL_CALLS_PER_ITERATION` | `3` / `4` | agent loop budgets |
| `CONFIDENCE_THRESHOLD` | `0.6` | agent: below this, another hypothesize/evaluate iteration runs (budget permitting) |
| `RUN_TIMEOUT_SECONDS` / `TOOL_TIMEOUT_SECONDS` | `300` / `20` | agent deadlines |
| `MAX_CONTEXT_TOKENS` / `MAX_CONCURRENT_RUNS` | `12000` / `2` | agent context budget and parallel runs per instance |
| `REMEDIATION_ALLOWLIST` | the four demo services | services remediation proposals may target |
| `QDRANT_URL` / `QDRANT_COLLECTION` | `http://qdrant:6333` / `agentops_knowledge` | RAG vector store |
| `EMBEDDING_PROVIDER` | `hash` | `hash` (offline) or `openai_compatible` with `EMBEDDING_BASE_URL`, `EMBEDDING_API_KEY`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS` |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` / `MAX_UPLOAD_MB` | `800` / `120` / `10` | RAG ingestion |
| `GITHUB_TOKEN` | — | optional read-only token for GitHub docs import |
| `MCP_SERVER_URL` | `http://mcp-server:8007/api/v1/mcp` | agent: where tools are discovered and called |
| `RUNTIME` | `none` (Compose: `docker`) | MCP server: `docker`, `kubernetes` or `none` for the pod and remediation tools |
| `DOCKER_URL` / `COMPOSE_PROJECT` | socket proxy / `agentops` | MCP server, Docker runtime: Engine API endpoint and the only visible project |
| `KUBERNETES_NAMESPACE` / `KUBERNETES_LABEL_SELECTOR` | `agentops` / `app.kubernetes.io/part-of=agentops` | MCP server, Kubernetes runtime |
| `GITHUB_REPOSITORIES` | — | MCP server: repositories the GitHub tools may use (first = default) |
| `APPROVAL_TTL_SECONDS` | `1800` | incident service: how long an approval stays decidable / executable |
| `REQUEST_APPROVALS` | `true` | agent: request approvals for proposed actions and continue after the decision (`false`: analysis only) |
| `VERIFY_TIMEOUT_SECONDS` / `VERIFY_INTERVAL_SECONDS` | `180` / `10` | agent: how long / how often to check recovery after an action |
| `DASHBOARD_URL` | `http://localhost:3000` | notification service: base URL for links |
| `DASHBOARD_PORT` | `3000` | host port of the dashboard (Compose) |
| `TRUSTED_PROXY_NETWORKS` | — (Compose: the dashboard's address) | gateway: proxies allowed to set X-Forwarded-For |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USERNAME` / `SMTP_PASSWORD` / `SMTP_FROM` | — / `587` | notification service: email channel |
| `WEBHOOK_ALLOWED_PRIVATE_HOSTS` | — | notification service: hosts webhooks may reach despite private addresses |
| `DELIVERY_MAX_ATTEMPTS` | `5` | notification service: delivery retries before giving up |
| `DEMO_ROLE` | `user` | demo image role: `user`, `order`, `payment`, `inventory` |
| `TRAFFIC_REQUESTS_PER_SECOND` | `3` | traffic generator load |

### Connecting an MCP client

External MCP clients use the gateway endpoint with a bearer token. A user access token (15 min) gives read tools only; a service client with `mcp:write` is needed for write tools, and system-changing tools additionally need an approved `approval_id`.

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"engineer@agentops.local","password":"Engineer!Pass2026"}' | jq -r .access_token)
curl -s -X POST http://localhost:8000/api/v1/mcp -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

For stdio, launch `uv --directory backend run python -m agentops.mcp --stdio` with `SERVICE_CLIENT_ID`, `SERVICE_CLIENT_SECRET`, `AUTH_SERVICE_URL` and the service URLs in its environment; the process then acts as that service client.

### Using a local or hosted LLM

The default `mock` provider needs no model and gives reproducible results. To use a real model, set in `.env`:

```bash
# LM Studio (load a tool-calling model, start the server)
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=http://host.docker.internal:1234/v1
LLM_MODEL=qwen2.5-7b-instruct
LLM_STRUCTURED_METHOD=json_schema

# Ollama
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=http://host.docker.internal:11434/v1
LLM_MODEL=llama3.1:8b

# OpenAI
LLM_PROVIDER=openai_compatible
LLM_API_KEY=sk-...
LLM_MODEL=gpt-4o-mini
```

then `docker compose up -d agent-service rag-service` and check connectivity with `POST /api/v1/agent/settings/test` (admin). The same safeguards apply to every provider: read-only tools, evidence validation and the action allowlist are enforced in code.

## API

Every service serves OpenAPI at `/docs`. Public endpoints are documented in [docs/api.md](docs/api.md); errors use `application/problem+json` and include a `correlation_id`.

## Security

- Argon2id passwords, short-lived JWTs, hashed rotating refresh tokens with reuse detection, lockout and rate limiting.
- RBAC re-checked in every service; service-only scopes are never granted to human roles.
- Audit trail for all security-relevant actions, with secret redaction.
- Untrusted input (logs, documents, incident text, tool output) is delimited and flagged before it reaches the model; the agent only has read-only tools, may only cite evidence it actually collected, and may only propose allowlisted actions for affected services. Every system-changing action requires a human approval that the MCP server checks at execution time (single use, exact parameters) — see the security section of [ARCHITECTURE.md](ARCHITECTURE.md#8-security-architecture).

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Infrastructure and core backend | ✅ Done |
| 2 | Observability and demo microservices | ✅ Done |
| 3 | Incident detection | ✅ Done |
| 4 | AI agent and RAG | ✅ Done |
| 5 | MCP integration | ✅ Done |
| 6 | Human approval and remediation | ✅ Done |
| 7 | Frontend dashboard | ✅ Done |
| 8 | Testing, security, documentation | ⏳ Next |

## License

[MIT](LICENSE)

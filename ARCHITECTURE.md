# AgentOps — Architecture

> Status: living document. Sections marked **(planned)** describe components that are designed but not yet implemented. See [TASKS.md](TASKS.md) for implementation status.

## 1. Goals and Non-Goals

**Goals**

- Detect incidents in a distributed system automatically from logs and metrics.
- Investigate incidents with a tool-using AI agent that cites real evidence.
- Keep a human in control of every state-changing action.
- Run fully offline (deterministic mock LLM, local embeddings) or with any OpenAI-compatible provider (OpenAI, LM Studio, Ollama, vLLM, Azure OpenAI, ...).
- Be operable: health/readiness probes, structured logs, metrics, migrations, graceful shutdown.

**Non-goals**

- Replacing a full observability stack (Loki, Tempo, Elasticsearch). Log storage is PostgreSQL, sized for demo and small-team workloads.
- Arbitrary remediation. Remediation is limited to an allowlisted set of actions on an allowlisted demo environment. There is no shell execution path.

## 2. Architectural Principles

| Principle | How it is applied |
|---|---|
| Clear service boundaries | Each service owns one PostgreSQL schema and exposes HTTP + Kafka contracts. No service reads another service's schema. |
| Clean Architecture | Per service: `domain` (entities, rules) → `service` (use cases) → `repository` / adapters → `api` (HTTP). Dependencies point inward. |
| Dependency injection | A per-service `Container` is built in the FastAPI lifespan (composition root) and injected with `Depends`. Tests swap adapters (in-memory bus, fakeredis, SQLite). |
| Asynchronous by default | Cross-service facts travel as versioned Kafka events. Synchronous HTTP is used for queries and commands that need an immediate answer. |
| Zero trust between services | The gateway authenticates, but every service re-validates the JWT and enforces RBAC. Service-to-service calls use client-credential tokens with explicit scopes. |
| Untrusted data stays data | Logs, documents and tool output are never interpreted as instructions. The LLM can only call read-only tools; write actions require human approval and are executed by code, not by the model. |
| Honest failure | Integrations that are not configured return explicit errors instead of fabricated data. |

## 3. System Context

```mermaid
flowchart LR
    user([Engineer / Admin / Viewer])
    extmcp([External MCP client<br/>e.g. an IDE or desktop assistant])
    llm[(LLM provider<br/>OpenAI-compatible / LM Studio / Ollama / Mock)]
    gh[(GitHub API)]
    chat[(Slack / Webhook / SMTP)]

    subgraph AgentOps
        ui[Dashboard<br/>React + TS]
        platform[AgentOps backend services]
        demo[Demo microservices<br/>user · order · payment · inventory]
    end

    user --> ui
    ui -->|REST + WebSocket| platform
    extmcp -->|MCP Streamable HTTP / stdio| platform
    platform -->|observe + allowlisted remediation| demo
    platform --> llm
    platform --> gh
    platform --> chat
```

## 4. Containers and Service Boundaries

```mermaid
flowchart TB
    ui[Frontend Dashboard :3000]
    gw[API Gateway :8000<br/>routing · JWT · rate limit · WebSocket hub]

    subgraph core[Core services]
        auth[Auth Service :8001<br/>users · tokens · RBAC · audit trail]
        logs[Log Collection :8002<br/>ingest · search · stream]
        metrics[Metrics Collection :8003<br/>service registry · health · Prometheus]
        inc[Incident Management :8004<br/>detection · dedup · approvals · reports]
        notif[Notification Service :8008<br/>in-app · webhook · Slack · email]
    end

    subgraph ai[AI services]
        agent[AI Agent Service :8005<br/>LangGraph investigation workflow]
        rag[RAG Service :8006<br/>ingestion · chunking · retrieval]
        mcp[MCP Server :8007<br/>tools · permissions · audit]
    end

    subgraph demo[Demo environment]
        us[user-service :9001]
        os[order-service :9002]
        ps[payment-service :9003]
        is[inventory-service :9004]
        lg[traffic-generator]
    end

    subgraph infra[Infrastructure]
        pg[(PostgreSQL)]
        rd[(Redis)]
        kf[(Kafka)]
        qd[(Qdrant)]
        prom[(Prometheus)]
        graf[Grafana]
    end

    ui --> gw
    gw --> auth & logs & metrics & inc & agent & rag & mcp & notif
    agent -->|MCP client| mcp
    mcp --> logs & metrics & inc & rag
    mcp -->|allowlisted actions| demo
    rag --> qd
    metrics --> prom
    prom -->|scrape /metrics| demo
    demo -->|logs.raw| kf
    core & ai --> pg & rd & kf
    graf --> prom
    lg --> os
```

### 4.1 Responsibilities

| Service | Owns (schema) | Responsibilities | Produces | Consumes |
|---|---|---|---|---|
| **API Gateway** | — | Single entry point, route table, JWT pre-validation, Redis rate limiting, CORS, correlation IDs, WebSocket fan-out, dashboard aggregation (BFF). | — | `logs.ingested`, `incidents.events`, `agent.events`, `approvals.events`, `notifications.events` (instance-unique group) |
| **Auth Service** | `auth`, `audit` | Users, password hashing (Argon2id), access/refresh JWTs with rotation and reuse detection, login lockout, RBAC, service client credentials, audit trail storage and query. | `audit.events` | `audit.events` |
| **Log Collection** | `logs` | Validate and persist structured logs, full-text search with filters and cursor pagination, HTTP ingest for external sources. | `logs.ingested` | `logs.raw` |
| **Metrics Collection** | `metrics` | Service registry, active health probing, Prometheus queries (CPU, memory, latency, request rate, error rate), Kafka consumer-lag measurement, metric snapshots. | `metrics.snapshots`, `services.health` | — |
| **Incident Management** | `incidents` | Detection rule engine, correlation and deduplication, incident lifecycle state machine, timeline, evidence, approval requests, incident reports (Markdown/PDF). | `incidents.events`, `approvals.events` | `logs.ingested`, `metrics.snapshots`, `services.health`, `agent.events`, `remediation.events` |
| **AI Agent Service** | `agent` | LangGraph investigation workflow, LLM provider abstraction (OpenAI-compatible, mock), MCP client, token accounting, run/step history, approval resume, verification. | `agent.events`, `remediation.events` | `incidents.events`, `approvals.events` |
| **RAG Service** | `rag` | Document upload/update/delete, text extraction (Markdown, PDF, GitHub docs), chunking, embeddings, Qdrant storage, filtered similarity search with citations, grounded Q&A, automatic indexing of resolved incidents. | — | `incidents.events` |
| **MCP Server** | — (audit via events) | Official MCP SDK server (stdio + Streamable HTTP), read/write tool permissions, approval-token enforcement for write tools, runtime adapters (Docker / Kubernetes), GitHub integration. | `audit.events` | — |
| **Notification Service** | `notifications` | In-app notifications with per-user read state, webhook (HMAC-signed), Slack, SMTP email, delivery retries. | `notifications.events` | `incidents.events`, `approvals.events` |
| **Demo services** | `demo` | Realistic business flows, Prometheus metrics, JSON logs to Kafka, fault injection API. | `logs.raw`, `demo.orders` | `demo.orders` |

### 4.2 Why these boundaries

- **Detection lives with incidents**, not with collectors: rules need the incident state (open/active) to deduplicate, so splitting them would require a distributed transaction.
- **Approvals live with incidents**: an approval is part of the incident lifecycle and its state machine (`AWAITING_APPROVAL`). The agent and the MCP server ask the incident service whether an approval is valid.
- **Audit storage lives with auth**: identity and accountability share an owner. Every service emits `audit.events`; the auth service persists them.
- **The MCP server owns no data**: it is a capability boundary. All tools delegate to the owning service, so permissions and audit are enforced in one place.

## 5. Key Flows

### 5.1 End-to-end incident resolution

```mermaid
sequenceDiagram
    autonumber
    actor U as Engineer
    participant UI as Dashboard
    participant D as payment-service
    participant L as Log Collection
    participant M as Metrics Collection
    participant I as Incident Mgmt
    participant A as AI Agent
    participant P as MCP Server
    participant R as RAG
    participant N as Notifications

    U->>UI: Trigger "database connection failure"
    UI->>D: POST /admin/faults (via gateway)
    D-->>L: logs.raw (ERROR OperationalError ...)
    L-->>I: logs.ingested
    M-->>I: metrics.snapshots (error_rate 38%)
    I->>I: rule db_connection_failure fires<br/>fingerprint dedup + Redis lock
    I-->>A: incidents.events: incident.created
    I-->>N: incident.created → in-app + webhook
    A->>P: search_application_logs / get_service_metrics / get_service_status
    A->>P: search_historical_incidents / search_knowledge_base
    P->>R: similarity search (runbook)
    A->>A: hypotheses → evidence evaluation → RCA (Pydantic schema)
    A->>I: POST approval request (restart_demo_service payment-service)
    I-->>UI: approvals.events: approval.requested
    U->>UI: Approve
    UI->>I: POST /approvals/{id}/approve
    I-->>A: approvals.events: approval.decided (approved)
    A->>P: restart_demo_service(approval_id)
    P->>I: claim approval (action + params match, single use)
    P->>D: restart (allowlisted runtime adapter, socket proxy)
    P->>I: complete approval (executed)
    A->>P: get_service_status (until a healthy snapshot newer than the restart)
    A-->>UI: remediation.events: executed / verified
    A->>I: PATCH status RESOLVED (resolution summary)
    I->>I: MTTR recorded, report generated, open approvals cancelled
    I-->>N: incident.resolved → in-app + channels
```

### 5.2 Incident lifecycle

```mermaid
stateDiagram-v2
    [*] --> OPEN: detection rule fired / manual
    OPEN --> INVESTIGATING: agent run started
    INVESTIGATING --> AWAITING_APPROVAL: remediation needs approval
    INVESTIGATING --> RESOLVED: auto-recovered / no action needed
    INVESTIGATING --> FAILED: agent failed or timed out
    INVESTIGATING --> OPEN: agent gave up
    AWAITING_APPROVAL --> RESOLVING: approved
    AWAITING_APPROVAL --> OPEN: rejected (back to humans)
    AWAITING_APPROVAL --> RESOLVED: resolved manually
    RESOLVING --> RESOLVED: verification passed
    RESOLVING --> FAILED: action or verification failed
    FAILED --> INVESTIGATING: re-run agent
    FAILED --> OPEN: handed back to humans
    FAILED --> RESOLVED: resolved manually
    OPEN --> RESOLVED: resolved manually
    RESOLVED --> [*]
```

Transitions are enforced by a pure domain function (`incidents/domain.py`) and rejected with HTTP 409 when invalid. Every state except `RESOLVED` counts as an unresolved problem: new signals attach to it, and a partial unique index guarantees one unresolved incident per fingerprint.

### 5.3 Detection, deduplication and correlation

```mermaid
flowchart LR
    snap[metrics.snapshots] --> eng
    logs[logs.ingested] --> eng
    eng[Detection engine<br/>rules from DB, state in Redis] -->|signal| mgr
    eng -->|condition cleared| mgr
    mgr{Incident manager<br/>global Redis lock}
    mgr -->|same fingerprint| dedup[Deduplicate<br/>occurrence_count++ · evidence]
    mgr -->|same service or direct dependency<br/>within correlation window| corr[Correlate<br/>add service · escalate severity]
    mgr -->|otherwise| new[Create incident<br/>INC-n · evidence · timeline]
    dedup & corr & new --> ev[incidents.events]
```

- **Metric rules** (5xx rate, unavailability, CPU, memory, latency, consumer lag) need N consecutive breaching snapshots; missing data is neither a breach nor a recovery. A streak that ends records `condition_cleared` on the incident timeline (input for verification in Phase 6).
- **Log rules** (database connection failures, repeated exceptions) count matching records in a Redis sorted-set sliding window; repeated exceptions are grouped by a fingerprint of service, exception type and the message with volatile tokens (UUIDs, numbers) removed. The matching log rows become incident evidence.
- **Cooldowns** per rule and service throttle repeats; a repeat after the cooldown deduplicates into the open incident.
- **Correlation** uses the dependency graph from the metrics service (read with a client-credentials token): a 5xx spike in `order-service` joins an open `payment-service` database incident instead of opening a second one.
- **Settling** (`SETTLE_SECONDS`, default 120): rate-window rules (5xx rate, latency) on the services of a just-resolved incident and their neighbours are not turned into a new incident during the settling period when the breach is an after-effect: the tail of the rate window (it started before the resolution), or the expected impact of an executed fix (a restart fails or slows the requests in flight, so callers' p95 jumps right after it). The rule is re-armed meanwhile, so a breach that is still there when the period ends opens an incident: a real problem is delayed by at most the settling period, never hidden. After a resolution without an executed action, a breach that starts afterwards opens an incident right away.
- **Stale input** (`MAX_EVENT_AGE_SECONDS`, default 300): logs and metric snapshots older than this are skipped (counted in `agentops_detector_stale_events_total`). After a consumer outage the detector catches up on a backlog, and replaying it would open incidents for problems that are long over.
- **Stalled probes:** the metrics collector does not record a round in which every readiness probe timed out at once (with at least three services). Services fail on their own; all of them going silent in the same second means the collector or its host was stalled, and recording it would open an incident per service.
- **Evidence** is stored once per record: related signals often cite the same log lines, which are attached to the incident only the first time.
- **MTTD** = incident creation − first breaching observation; **MTTR** = resolution − creation.

## 6. AI Agent Design

### 6.1 Workflow

```mermaid
flowchart TD
    start([incident.created]) --> intake[intake<br/>load incident + budget]
    intake --> ident[identify_services<br/>affected + dependencies]
    ident --> collect[collect_evidence<br/>logs · metrics · status]
    collect --> history[search_history<br/>similar incidents]
    history --> docs[retrieve_docs<br/>runbooks via RAG]
    docs --> hyp[hypothesize<br/>LLM tool loop · read-only tools]
    hyp --> eval{evaluate_evidence<br/>confidence ≥ threshold?}
    eval -- no, iterations left --> hyp
    eval -- yes / budget exhausted --> rec[recommend<br/>structured remediation plan]
    rec --> needs{state-changing<br/>action?}
    needs -- no --> report
    needs -- yes --> approval[[request_approval<br/>LangGraph interrupt]]
    approval -- rejected --> report
    approval -- approved --> exec[execute_action<br/>MCP write tool + approval token]
    exec --> verify[verify<br/>poll health + metrics with backoff]
    verify --> report[finalize<br/>report · resolve or fail]
    report --> done([END])
```

### 6.2 Agent loop controls

| Control | Implementation |
|---|---|
| Tool calling | LLM is bound to the **read-only** MCP tools discovered at runtime. |
| Conditional execution | LangGraph conditional edges (`evaluate`, `needs_approval`, `approval decision`). |
| State management | Typed `InvestigationState`; checkpoints persisted with the LangGraph Postgres checkpointer so a run survives restarts and resumes after approval. |
| Max iterations | `AGENT_MAX_ITERATIONS` caps hypothesize/evaluate cycles and tool calls per cycle. |
| Timeouts | Per-tool timeout, per-LLM-call timeout, and a run-level deadline. |
| Retries | Exponential backoff with jitter for transient LLM/tool failures; non-retryable errors fail fast. |
| Context window | Evidence is summarized and truncated per source; message history is trimmed to `AGENT_MAX_CONTEXT_TOKENS`. |
| Token tracking | `usage_metadata` per call aggregated per run and exported to Prometheus and the dashboard. |
| Structured output | Every LLM decision is parsed into Pydantic models (`RootCauseAnalysis`, `RemediationPlan`); invalid output is retried, then fails the step. |
| No fabrication | The RCA schema requires evidence items to reference IDs of collected logs/metrics/documents; references that do not exist in state are rejected by a validator. |

### 6.3 Root cause analysis schema (summary)

```text
RootCauseAnalysis
  summary: str
  primary_hypothesis: Hypothesis
  alternative_hypotheses: list[Hypothesis]
  confidence: float [0,1] + confidence_level (low|medium|high)
  evidence: list[EvidenceRef]          # each must reference collected evidence IDs
  recommended_next_steps: list[str]
  prompt_injection_detected: bool
Hypothesis: title, description, likelihood, supporting_evidence_ids, contradicting_evidence_ids
RemediationPlan
  actions: list[ProposedAction]        # tool name from allowlist + validated parameters
  requires_approval: bool, risk_level, expected_impact, rollback_plan
```

### 6.4 LLM providers

| Provider | Configuration |
|---|---|
| `mock` (default) | Deterministic, evidence-driven responses. No network. Used in tests and the offline demo. |
| `openai_compatible` | `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`. Works with OpenAI, LM Studio (`http://host.docker.internal:1234/v1`), Ollama (`http://ollama:11434/v1`), vLLM, OpenRouter, Azure-compatible gateways. |

The environment is the baseline; an administrator can switch the agent's provider at runtime (`PUT /agent/settings`,
Settings → AI provider). The workflow holds a switchable provider, so the change applies to the next LLM call without
a restart; the override is stored in `agent.llm_settings` with a version that every replica checks before a run. The
API key is write-only and encrypted (Fernet, key derived from `SETTINGS_ENCRYPTION_KEY`); a stored key is never sent
to a different origin, and provider URLs refuse credentials, link-local and cloud-metadata addresses (private
addresses stay allowed for local model servers; `LLM_ALLOWED_HOSTS` narrows them further).

### 6.5 Implementation status (Phase 4)

- Implemented nodes: `intake → identify_services → collect_evidence → search_history → retrieve_docs → hypothesize ⇄ evaluate → recommend → finalize`. `finalize` stores the analysis on the incident (`PUT /incidents/{ref}/analysis`, timeline event `analysis_ready`) and moves it from `INVESTIGATING` back to `OPEN`; a failed or timed-out run sets the incident to `FAILED`. Since Phase 6 runs with proposed actions continue with the approval loop (6.7); `finalize` remains the path when nothing is proposed or `REQUEST_APPROVALS=false`.
- Tools are discovered from the MCP server at runtime (Phase 5, see 6.6) and called with the `agent-service` client-credentials token. A tool counts as read-only for the agent only if the server classifies it `read` *and* annotates it `readOnlyHint`; write tools are never offered to the model and are refused if requested.
- Evidence collection is deterministic code, not model-driven, so the minimum evidence set never depends on the model. Each evidence item gets a stable ID (`log:{id}`, `status:{service}`, `metric:{service}:{metric}`, `history:{key}`, `doc:{document_id}:{hash}`, `incident_evidence:{id}`); the RCA may only cite these IDs. A fabricated reference triggers one corrective retry, after which the run fails.
- Remediation proposals are validated against the action allowlist, the parameter schema of each action, the service allowlist (`REMEDIATION_ALLOWLIST`) and the incident's affected services; rejected actions are kept in the run result with the reason.
- Untrusted text (logs, documents, incident descriptions) is inspected for injection patterns, neutralized (`</untrusted>` breakouts, control characters), wrapped in `<untrusted source=… flagged=…>` blocks and capped in size. Flags are reported in the RCA (`prompt_injection_detected`) but cannot widen what the agent may do: capabilities are enforced in code, not in the prompt.
- Runs are executed as background tasks with a Redis lock plus a "one running run per incident" check, bounded by `MAX_CONCURRENT_RUNS`, `RUN_TIMEOUT_SECONDS`, `MAX_ITERATIONS`, `MAX_TOOL_CALLS_PER_ITERATION` and `MAX_CONTEXT_TOKENS`. Every node, tool call and LLM call is persisted as an `agent_steps` row and published as `agent.step_completed`.

### 6.6 MCP server (Phase 5)

- **One definition, two transports.** A low-level MCP `Server` (official Python SDK 2.x) lists and calls tools; the transport only decides who the caller is. Streamable HTTP runs stateless with JSON responses at `/api/v1/mcp` (any replica can serve any request, the gateway proxies it like a normal API call). stdio (`python -m agentops.mcp --stdio`) acts as the configured service client.
- **Single enforcement point.** `ToolExecutor` handles every call: lookup → scope (`mcp:read` for read tools, `mcp:write` for write tools; `mcp:write` is a service-only scope, so humans approve but never execute) → schema validation → approval claim → handler with timeout → approval completion → one `mcp.tool.call` audit event for every outcome, including denials and invalid calls.
- **Approvals enforced at execution time (ADR-5).** `restart_demo_service`, `scale_deployment` and `create_github_issue` require an `approval_id`. The MCP server claims it at the incident service with its own `approvals:validate` token; the incident service checks status, expiry, action and canonical parameters and moves it `approved → executing` with a conditional update, so an approval is used at most once even under concurrent calls. The result is recorded with `complete` (`executed` / `failed`) and on the incident timeline.
- **The caller's identity reaches the data.** Read tools forward the caller's bearer token to the owning service, so a viewer using an MCP client sees exactly what the viewer may see, and service audit trails name the real caller. The MCP server owns no data and holds no platform credentials beyond `approvals:validate`.
- **Runtime adapters.** Docker: only containers labelled with the Compose project are visible; restarts only for `REMEDIATION_ALLOWLIST`; the Engine API is reached through `linuxserver/socket-proxy` (`CONTAINERS=1`, `ALLOW_RESTARTS=1`, `POST=0`) on an internal network that only the MCP server joins. Kubernetes: one namespace, a pod label selector, rollout restart via the `restartedAt` annotation, scaling via the `scale` subresource, ServiceAccount token re-read per call. `RUNTIME=none` disables these tools with an explicit error.
- **GitHub.** Only repositories in `GITHUB_REPOSITORIES`; owner, name and paths are validated against traversal; issues carry an `agentops` label and a footer naming the incident, approval and approver.
- **Reports.** `create_incident_report` asks the incident service to compose a new report version from stored facts only (incident, timeline, evidence, analysis, approvals); untrusted text is escaped in the Markdown.

### 6.7 Human-in-the-loop remediation (Phase 6)

- **Answers in the reader's language.** Investigations reason and cite in English. Before the analysis is attached (in `finalize` or `request_approval`), one extra structured call per language in `AGENT_OUTPUT_LANGUAGES` (default `tr`) translates its human-readable text (`agent/localize.py`); the mock provider uses Turkish templates. Only text is taken from a translation, its shape must match the original and service names, incident keys and evidence IDs must survive, otherwise it is discarded and recorded as a skipped `localize` step. The result is stored as `translations` on the analysis, the plan and each approval; the dashboard shows the user's language and the original on request.
- **Pause, not poll.** `request_approval` attaches the analysis, moves the incident to `AWAITING_APPROVAL` and requests one approval per proposed action (with reasoning, expected impact, risk and the cited evidence). `await_decision` then calls LangGraph `interrupt()`: the run is checkpointed and marked `awaiting_approval`, and no task waits in memory. Nodes with side effects never precede an `interrupt` in the same node, because a resumed node runs again from its start.
- **Resume on events.** The agent consumes `approvals.events` (consumer group `agent-service.approvals`, from the earliest uncommitted offset); `approval.decided` for an agent-requested approval resumes the run with `Command(resume=decision)` after a conditional `awaiting_approval → running` update, so only one consumer resumes it. Two races are closed explicitly: a decision made before the run reaches the interrupt is read by `await_decision` before pausing, and a decision that lands while the run is being marked `awaiting_approval` is re-checked right after. On startup the service reconciles paused runs whose approvals were decided while it was down.
- **Execution by code.** Approved actions are executed with the agent's `mcp:write` identity and the approval id; the MCP server claims the approval again (ADR-5). The model never receives write tools. Restart/scale move the incident to `RESOLVING`; other approved actions (GitHub issues) hand the incident back as `OPEN`.
- **Verification is evidence, not assumption.** `verify` polls `get_service_status` until the service is `healthy` in a metrics snapshot taken *after* the action, or `VERIFY_TIMEOUT_SECONDS` passes. Verified → the agent resolves the incident with a summary naming the action, the approver and the healthy services; not verified or failed → `FAILED`. `remediation.executed` / `remediation.verified` are published for dashboards.
- **Durability.** With the PostgreSQL checkpointer a paused run survives agent restarts (tested against PostgreSQL); with `CHECKPOINTER=memory` paused runs are failed on startup with an explicit reason. Tokens, tool calls and the step sequence continue across segments, so the execution timeline is one list.
- **Approvals outside the agent.** Expired approvals are announced by the incident service's sweeper as `approval.decided` (`expired`), which resumes the run like a rejection. Resolving an incident rejects its open approvals (`approval_cancelled`), so nothing can still be executed afterwards; a run that resumes into a resolved incident ends as `resolved_manually`.

### 6.8 Notifications (Phase 6)

The notification service turns incident and approval events into in-app notifications (broadcast, or a role and every higher role) and queues deliveries to the matching channels (type filter, minimum severity). A delivery worker sends them with retries and exponential backoff; claims are conditional updates, so replicas need no coordination. Webhooks are HMAC-SHA256 signed over timestamp and body, may not resolve to private addresses (unless allowlisted) and do not follow redirects; Slack only accepts `hooks.slack.com` URLs; email goes through the configured SMTP server. Secrets live in the environment and are referenced by name. New notifications are published on `notifications.events` for the gateway WebSocket.

## 7. RAG Design (summary)

1. **Ingestion**: upload (Markdown, PDF, plain text), GitHub repository docs (README + `docs/**.md` through the GitHub API), resolved incidents (automatic on `incident.resolved`).
2. **Extraction**: Markdown as-is with heading structure; PDF via `pypdf` per page.
3. **Chunking**: heading-aware recursive splitter (default 800 chars, 120 overlap); chunk metadata keeps document ID, title, source type, section heading, page.
4. **Embeddings**: `hash` (deterministic feature-hashing, offline default) or `openai_compatible` (`/v1/embeddings`, also served by Ollama/LM Studio).
5. **Storage**: Qdrant collection `agentops_knowledge` with payload indexes on `source_type`, `document_id`, `tags`, `services`.
6. **Retrieval**: cosine similarity + metadata filters, score threshold, per-document diversity (at most two chunks per document in a result set).
7. **Generation**: answers cite `[n]` sources; retrieved text is wrapped as untrusted context. With the `mock` provider the answer is extractive (sentences taken from the top sources, remediation sections preferred for "how do I…" questions), so it can never contain text that is not in the knowledge base.
8. **Seed content**: one runbook per demo failure mode (database connection failure, HTTP 5xx, crash, CPU saturation, high latency, Kafka consumer lag) plus an architecture overview, indexed idempotently on startup.

## 8. Security Architecture

| Concern | Control |
|---|---|
| Authentication | Short-lived access JWT (15 min, RS256: the auth service signs with a private key no other service holds; everyone else verifies with the public key) + rotating refresh token (7 days, stored hashed, family-based reuse detection revokes the whole family). Production refuses HS256 and every public development secret. |
| Password storage | Argon2id (`argon2-cffi`). |
| Brute force | Per-IP and per-account rate limits on login; account lockout after repeated failures. |
| Authorization | RBAC: `admin`, `engineer`, `viewer` mapped to fine-grained permissions (`incidents:read`, `approvals:decide`, `mcp:write`, ...). Enforced in every service. |
| Service identity | Client-credentials flow issues service tokens with explicit scopes (e.g. agent: `mcp:read mcp:write`). |
| MCP | Bearer token required on Streamable HTTP (`401`/`403` before any MCP processing); read tools need `mcp:read`; write tools need `mcp:write` (service-only) and, for system-changing tools, an approved, unexpired, unused approval whose action and parameters match exactly (claimed atomically, single use). Read tools forward the caller's own token. Every call is audited. |
| Remediation blast radius | Runtime adapters only act on services in `REMEDIATION_ALLOWLIST`, only see the platform's own containers/pods and only return logs of allowlisted (demo) pods; the demo services use a database login limited to their schema; no shell, exec, image or volume operations exist in the code. Docker access goes through a socket proxy (container list/inspect/logs + restart only) on an internal network shared with the MCP server alone; Kubernetes access is a namespaced Role. |
| Prompt injection | Untrusted content is delimited in blocks it cannot close (also against spacing and case variants) and labeled; Unicode is NFKC-normalized and invisible format characters removed; heuristics (override phrasing in several languages, chat-template tokens, role markers, approval bypass, analysis steering, encoded payloads, exfiltration) flag content; evidence headers outside the blocks are sanitized; the model never holds write capability; tool arguments are schema-validated. `tests/security` checks that an obedient model cannot widen what the agent does. |
| Audit | Every login, permission denial, approval decision, MCP tool call and remediation is recorded with actor, outcome and correlation ID. |
| Secrets | Read from environment / Docker secrets / Kubernetes Secrets; never committed. `.env.example` and `k8s/production/secrets.env.example` contain no values. LLM API keys set from the dashboard are encrypted at rest and never returned. |
| Transport | TLS termination at the ingress in Kubernetes; CORS restricted to configured origins. The dashboard is served by nginx on the same origin as the API (`/api`, `/ws` proxied) under a strict CSP. |
| Client IPs | The gateway honours X-Forwarded-For only from `TRUSTED_PROXY_NETWORKS` (the dashboard's nginx); services behind it trust a fixed number of hops, so rate limits and audit records see the real client and direct clients cannot spoof it. |

## 9. Cross-Cutting Concerns

- **Configuration**: `pydantic-settings`, environment-based, validated at startup; production refuses default secrets.
- **Logging**: `structlog` JSON logs with `service`, `correlation_id`, `request_id`, `trace_id`.
- **Correlation IDs**: `X-Correlation-ID` accepted or generated by the gateway, propagated over HTTP headers and Kafka envelopes.
- **Errors**: domain exceptions mapped centrally to RFC 9457 `application/problem+json` responses.
- **Health**: `/health/live` (process) and `/health/ready` (dependencies: DB, Redis, Kafka) on every service.
- **Graceful shutdown**: lifespan stops consumers, drains in-flight handlers, flushes producers, disposes DB pools.
- **Kafka reliability**: envelope schema with versioning, idempotent consumers (Redis `SET NX` on `event_id` + DB unique constraints), exponential backoff retries, dead-letter topics (`<topic>.dlq`).
- **Observability of the platform itself**: every service exposes `/metrics` (HTTP latency, Kafka consumer stats, agent token usage).
- **Log shipping**: demo services render each log record with the same JSON processor chain as stdout and ship it to `logs.raw` through a bounded, non-blocking queue (records are dropped and counted, never back-pressure requests). W3C `traceparent` propagation puts `trace_id` / `span_id` / `request_id` on every line.
- **Fault simulation**: faults produce genuine symptoms (driver connection errors, unhandled exceptions, latency, CPU saturation, a paused Kafka consumer, process exit). The simulator's own control-plane events are not shipped to the log pipeline, so the platform must diagnose faults from symptoms.

## 10. Deployment

- **Local**: `docker compose up --build` (all services + infrastructure + demo environment).
- **Kubernetes**: Kustomize base in `deploy/` (manifests in `deploy/kubernetes/`) with overlays `k8s/local` (kind, development defaults) and `k8s/production` (registry, secrets file, TLS host, production mode). StatefulSets with PVCs for PostgreSQL, Redis, Kafka and Qdrant; migration and topic Jobs (services wait for migrations with an init container); Deployments with startup/readiness/liveness probes, requests/limits and Prometheus annotations; an Ingress sending `/api` and `/ws` to the gateway and `/` to the dashboard; default-deny network policies. The namespace enforces the `restricted` Pod Security profile. The MCP server's Role allows `get/list` pods, `get` pod logs and `get/patch` only on the allowlisted demo deployments (by name); Prometheus discovers pods with a namespaced Role. See [k8s/README.md](k8s/README.md).
- **Monitoring**: Grafana dashboards *AgentOps Platform* (traffic, latency, errors, resources, Kafka, faults) and *AgentOps Incidents & AI Agent* (signals by outcome, incidents, agent runs and duration, LLM tokens, approvals, MCP tool calls and latency, notification deliveries) on the services' own metrics.

## 11. Detailed Contracts

| Topic | Document |
|---|---|
| Database schemas | [docs/database.md](docs/database.md) |
| Kafka event contracts | [docs/events.md](docs/events.md) |
| HTTP API contracts | [docs/api.md](docs/api.md) |
| Frontend structure | [docs/frontend.md](docs/frontend.md) |

## 12. Architecture Decision Records (condensed)

| # | Decision | Rationale | Trade-off |
|---|---|---|---|
| ADR-1 | Single Python monorepo package with one sub-package per service and per-service Docker images (extras). | Shared kernel (config, logging, events, security) without copy-paste; independent images and dependency sets. | Services must not import each other's internals — enforced by convention and review. |
| ADR-2 | One PostgreSQL server, one schema per service, single Alembic history. | Operational simplicity for a self-hosted platform while keeping ownership boundaries. | Migrations are deployed together; a schema can be moved to its own server later without code changes (separate DSN per service is supported). |
| ADR-3 | Logs stored in PostgreSQL (indexed + full-text). | One less system to operate; sufficient for demo/small team scale. | Not suited for very high log volumes — Loki/OpenSearch adapter is on the roadmap. |
| ADR-4 | Kafka for domain events, Redis pub/sub not used for delivery. | Durable, replayable, consumer groups, DLQs. | Gateway WebSocket hub needs an instance-unique consumer group. |
| ADR-5 | Approvals enforced in two places (agent workflow and MCP server). | Defense in depth: a compromised or misbehaving agent still cannot execute write tools without a matching approval. | Extra HTTP round-trip per write action. |
| ADR-6 | Deterministic mock LLM as default provider. | Demo and CI run without paid keys; tests are reproducible. | Mock reasoning is rule-based; real reasoning quality depends on the configured model. |
| ADR-7 | Remediation through a Docker socket proxy (compose) or namespaced RBAC (Kubernetes). | Real actions on a constrained surface instead of fake success messages. | Compose mode requires mounting the Docker socket into the proxy container only. |

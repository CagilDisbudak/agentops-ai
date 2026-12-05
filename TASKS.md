# AgentOps — Implementation Tasks

Legend: `[x]` done and tested · `[~]` in progress / partially done · `[ ]` not started.
Requirement IDs refer to [REQUIREMENTS.md](REQUIREMENTS.md).

## Phase 0 — Planning

- [x] Inspect repository (empty; greenfield)
- [x] Implementation plan (this file)
- [x] ARCHITECTURE.md (service boundaries, flows, agent design, security, ADRs)
- [x] REQUIREMENTS.md (functional + non-functional, acceptance criteria)
- [x] Database schemas — [docs/database.md](docs/database.md)
- [x] Kafka event contracts — [docs/events.md](docs/events.md)
- [x] API contracts — [docs/api.md](docs/api.md)
- [x] Frontend structure — [docs/frontend.md](docs/frontend.md)

## Phase 1 — Infrastructure and core backend

- [x] Python monorepo (`backend/`, uv, per-service extras, ruff, mypy, pytest)
- [x] Shared kernel `agentops.common`
  - [x] Environment-based settings with production safety checks (NFR-7)
  - [x] Structured JSON logging + correlation ID context (NFR-2)
  - [x] Error hierarchy + problem+json handlers (NFR-3)
  - [x] Async SQLAlchemy engine/session, naming conventions, schema-per-service base
  - [x] Event envelope, `EventBus` port, Kafka adapter, in-memory adapter (NFR-6)
  - [x] Consumer runner: retries with exponential backoff + jitter, DLQ, idempotency
  - [x] Redis: client factory, distributed lock, rate limiter, idempotency store
  - [x] Security: JWT, Argon2id, RBAC permissions, FastAPI principal dependencies
  - [x] Health/readiness router, Prometheus HTTP metrics middleware
  - [x] App factory with lifespan + graceful shutdown
  - [x] Resilient HTTP client (correlation propagation, retries) + service token provider
- [x] Event contracts as Pydantic models (`agentops.contracts`)
- [x] Auth Service (FR-AUTH-1..5)
  - [x] Login with lockout + rate limiting
  - [x] Access/refresh tokens, rotation, reuse detection, logout
  - [x] `/auth/me`, user management (admin), password change
  - [x] Service client credentials (`/auth/service-token`)
  - [x] Audit trail: `audit.events` consumer, query API, local audit writes
  - [x] Bootstrap admin + service clients from environment
- [x] API Gateway
  - [x] Route table + streaming reverse proxy with timeouts
  - [x] JWT pre-validation, public route allowlist
  - [x] Redis rate limiting (per IP / per user)
  - [x] CORS, correlation IDs, security headers
  - [x] WebSocket hub (auth, subscriptions, filters, heartbeat) fed by Kafka
- [x] Alembic setup + migration `0001` (auth, audit schemas)
- [x] Docker: per-service Dockerfiles, Compose (Postgres, Redis, Kafka KRaft + topic init, Qdrant, Prometheus, Grafana, migrate job)
- [x] Makefile, `.env.example`, GitHub Actions CI (lint, type-check, tests, coverage)
- [x] Tests: common (security, events, rate limit, lock), auth API, RBAC, gateway proxy/auth/rate limit, WebSocket hub
- [x] Verified locally: 114 tests on SQLite/fakeredis and on real PostgreSQL 16 + Redis; migration upgrade/check/downgrade; real-process smoke test (login, RBAC, audit, correlation IDs, graceful shutdown)
- [ ] `docker compose up --build` verified end-to-end (Docker was unavailable on the dev machine; covered by the CI `compose-smoke` job, not yet run)
- [ ] Kafka adapters exercised against a real broker (producer/consumer/fan-out are unit-tested via the in-memory bus only)

Notes:
- `opentelemetry-api` is capped below 1.46: FastAPI 0.165's native telemetry calls the pre-1.46 logs API and crashes every request otherwise.
- Bootstrap secrets come from environment variables referenced in `deploy/bootstrap/bootstrap.json` (`password_env`, `client_secret_env`), so no secret is committed.

## Phase 2 — Observability and demo microservices

- [x] Demo services: user, order, payment, inventory (FastAPI, `demo` schema, deterministic seed data)
- [x] Order flow: order → user (validate) → inventory (check) → payment (charge) → `demo.orders` → inventory (reserve, idempotent)
- [x] JSON logging handler shipping to `logs.raw` (bounded buffer, non-blocking, drop counters, transport loggers excluded)
- [x] W3C `traceparent` propagation; `trace_id` / `span_id` / `request_id` on every log line
- [x] Prometheus metrics in demo services (HTTP histogram, process CPU/memory, business counters, `demo_fault_active`)
- [x] Fault injection API: db_failure, http_500, latency, crash, cpu_overload, kafka_consumer_failure (FR-DEMO-2), RBAC + audited, auto-expiry
- [x] Traffic generator
- [x] Log Collection Service: `logs.raw` consumer, idempotent storage, full-text search (PostgreSQL GIN), filters, keyset cursor pagination, stats, HTTP ingest, retention (FR-OBS-1..4)
- [x] Metrics Collection Service: service registry, health probes, `/service-info` dependency discovery, Prometheus queries, Kafka consumer lag, snapshots + health-change events, topology, summary, series (FR-OBS-6..7)
- [x] Gateway WebSocket log streaming (FR-OBS-5): log service publishes `log.ingested`, hub already fans it out
- [x] Gateway `/api/v1/demo/services` aggregation
- [x] Migration `0002` (logs, metrics, demo) — verified upgrade / `alembic check` / downgrade on PostgreSQL 16
- [x] Compose: log-service, metrics-service, four demo services, traffic generator; Prometheus scrape jobs with `service` labels; Grafana dashboard extended
- [x] Tests: 159 passing on SQLite/fakeredis and on PostgreSQL 16 + Redis; 86 % line coverage
- [x] Real-process smoke test (7 services, no Kafka): order flow, DB failure cascade with shared trace ID, crash detected as `down`, fault expiry, RBAC
- [x] CI `compose-smoke` extended: Kafka log pipeline, demo health, topology, fault → `degraded` detection
- [ ] End-to-end with a real Kafka broker and Prometheus (not available on the dev machine; covered only by the CI `compose-smoke` job, which has not run yet)

Notes:
- Demo services use `restart: "no"` in Compose so a crashed service stays down until remediated (`docker compose start <service>` manually until Phase 6).
- Simulator control-plane logs (`agentops.demo.control`) are deliberately not shipped: the platform must infer faults from symptoms.
- Payment declines 2 % of payments at random (`PAYMENT_RANDOM_DECLINE_RATE`) to keep business noise realistic.

## Phase 3 — Incident detection

- [x] Detection rule engine with windowed state in Redis (FR-DET-1..7): consecutive-breach streaks, sliding log windows, cooldowns, recovery detection
- [x] Eight rules persisted and editable (`detection_rules`), parameters validated per rule kind, cached with TTL, audited
- [x] Fingerprint dedup + dependency-aware correlation window + Redis lock + partial unique index (FR-DET-10)
- [x] Incident lifecycle state machine (FR-DET-9), 409 on invalid transitions, audited
- [x] Timeline (insertion order preserved), log/metric evidence (capped), stats (MTTD/MTTR, top services)
- [x] Incident API (search, manual create, by UUID/number/INC-key, patch, comments, timeline, evidence) + `incidents.events`
- [x] Topology from metrics service via client credentials (`incident-service` service client, `services:read`)
- [x] Migration `0003` (incidents schema, number sequence) — verified upgrade / `alembic check` / downgrade on PostgreSQL 16
- [x] Compose service, Dockerfile, Prometheus scrape target, metrics monitoring
- [x] Tests: 223 passing on SQLite/fakeredis and on PostgreSQL 16 + Redis; 87 % line coverage; includes an in-process vertical slice (fault → shipped logs → log service → detector → incident, correlated with a real readiness probe)
- [x] Real-process check: rules, lifecycle, stats through the gateway; client-credentials token → metrics topology
- [x] CI `compose-smoke` extended: fault → exactly one active incident with evidence and timeline
- [ ] Detection with real Kafka/Prometheus (covered only by CI `compose-smoke`, not yet run)

Notes:
- `POST /incidents/{ref}/investigate` is deferred to Phase 4 (it needs the agent).
- Incident creation/escalation/resolution notifications arrive with the notification service in Phase 6.

## Phase 4 — AI agent and RAG

- [x] LLM provider abstraction: `mock` (deterministic reasoners over collected evidence, estimated tokens) and `openai_compatible` (LangChain `ChatOpenAI`: tool calling, structured output via function calling / JSON schema / JSON mode, transient vs. output error mapping)
- [x] Pydantic schemas: `RootCauseAnalysis`, `Hypothesis`, `EvidenceRef`, `ProposedAction`, `RemediationPlan` (approval always required)
- [x] LangGraph workflow `intake → identify_services → collect_evidence → search_history → retrieve_docs → hypothesize ⇄ evaluate → recommend → finalize`, Postgres checkpointer (`search_path=agent`), in-memory saver for tests
- [x] Loop controls: iteration and tool-call budgets, run timeout, per-tool timeout, LLM retries with backoff, one corrective retry on invalid output, context trimming, recursion limit, token tracking per step and run
- [x] Evidence-reference validator (no fabrication) and remediation validation (action allowlist, parameter schemas, service allowlist, affected services)
- [x] Prompt-injection defenses: pattern flags, `<untrusted>` delimiting with breakout neutralization, guardrail prompt, read-only tool exposure enforced by the tool registry
- [x] Agent runs/steps persistence, API (start, list, detail with timeline, usage, settings, provider test), `agent.*` events, auto-investigation consumer with severity threshold, one active run per incident, interrupted-run recovery
- [x] Incident service: `PUT /incidents/{ref}/analysis` + `analysis_ready` timeline event
- [x] RAG: ingestion (Markdown, text, PDF, GitHub docs, resolved incidents), heading-aware chunking, embeddings (hash, OpenAI-compatible), Qdrant with payload filters, per-document diversity, citations, grounded `ask`; document update / re-index / delete
- [x] Seed runbooks for each demo failure mode + architecture overview (idempotent seeding)
- [x] Migration `0004` (agent, rag) — verified upgrade / `alembic check` / downgrade / full cycle on PostgreSQL 16, including LangGraph checkpoint tables (excluded from Alembic, dropped on downgrade)
- [x] Compose services (`agent-service`, `rag-service`), Dockerfiles (wheel install verified per extra), service clients and scopes in bootstrap, Prometheus targets, metrics monitoring, Qdrant health check, `.env.example`, Makefile targets
- [x] CI: all jobs install every extra; `compose-smoke` extended (seeded knowledge base, automatic investigation with completed tool calls and analysis on the incident, resolved incident indexed)
- [x] Tests: 295 passing on SQLite/fakeredis and on PostgreSQL 16 + Redis; 89 % line coverage. Includes injection resistance, fabrication rejection, write-tool refusal, timeouts and retries, RAG API (upload, filters, update, delete, GitHub import, incident indexing, RBAC) and an in-process vertical slice (fault → real logs and probes → incident → investigation with the real platform tools → analysis on the incident)
- [x] Real-process check: agent service on PostgreSQL with `AsyncPostgresSaver`, health, settings, provider test, clean shutdown
- [ ] Investigation with real Kafka/Qdrant/Prometheus in Docker (covered only by CI `compose-smoke`, not yet run)
- [ ] Investigation quality with a real LLM (provider code path tested against a fake OpenAI server; no live model run)

Notes:
- `POST /incidents/{ref}/investigate` from the original contract is replaced by `POST /agent/runs {incident}`.
- `IncidentReport` and the approval / execution / verification nodes belong to Phase 6. Runtime provider changes (`PUT /agent/settings` with an encrypted key) are still open (see Phase 8).
- Found and fixed while testing: GitHub import accepted `owner/..` and `..` in `ref`, which reached the GitHub API path (traversal to other endpoints); names and refs are now validated and path segments encoded.
- Empty environment variables (e.g. `LLM_API_KEY=` from Compose) now count as unset for all services (`env_ignore_empty`).

## Phase 5 — MCP integration

- [x] MCP server on the official Python SDK (2.3, low-level `Server`) with the 11 specified tools plus `get_incident` and `scale_deployment`; one server definition for Streamable HTTP (stateless, JSON responses, `/api/v1/mcp`) and stdio (`python -m agentops.mcp --stdio`)
- [x] Bearer auth on HTTP (user or service tokens; `401`/`403` before MCP processing), `mcp:read` / `mcp:write` per tool, caller's token forwarded to the owning services
- [x] Approval enforcement for `restart_demo_service`, `scale_deployment`, `create_github_issue`: exact action + canonical parameter match, expiry, single use via an atomic claim, result recorded on the approval and the incident timeline
- [x] Runtime adapters: Docker (Compose project scope, allowlist, socket proxy with list/logs/restart only, multiplexed log decoding), Kubernetes (namespace + label selector, rollout restart, scale subresource, rotating ServiceAccount token), `none` with explicit errors
- [x] GitHub adapter: commits and issues, repository allowlist, traversal-safe names (validation shared with the RAG import), label + provenance footer
- [x] Tool registry endpoint (`GET /api/v1/mcp/tools`) and one `mcp.tool.call` audit event per call, including denied and invalid calls
- [x] Agent MCP client: runtime discovery, read/write classification from server metadata + annotations, per-call sessions over a pooled client, service-token auth, clear failure when the MCP server is unavailable
- [x] Incident service (pulled forward from Phase 6 because MCP enforcement depends on it): approval requests (request / list / approve / reject / validate / complete, lazy expiry, events, audit) and versioned incident reports composed from stored facts (Markdown export)
- [x] Migration `0005` (approval_requests, incident_reports) — verified upgrade / `alembic check` / downgrade / full cycle on PostgreSQL 16
- [x] Compose: `mcp-server`, `docker-socket-proxy` on an internal network, service clients and scopes, Prometheus target, metrics monitoring, Dockerfile (wheel install verified), Makefile targets, `.env.example`
- [x] CI `compose-smoke`: tools/list and a read tool through the gateway, human write call refused, crash → approval → MCP restart through the socket proxy → service healthy, approval reuse refused, audit and report checks
- [x] Tests: 326 passing on SQLite/fakeredis and on PostgreSQL 16 + Redis; 90 % line coverage. MCP over a real client (HTTP via ASGI and in-process), scopes, token forwarding, approval flow incl. concurrent double use, expiry, runtime refusal, GitHub, reports, adapters; the end-to-end investigation now runs through the real MCP server
- [x] Real-process check: auth + incident + MCP server processes; real MCP client over HTTP and over stdio (server as a subprocess) with client-credentials tokens; approval claimed with the MCP server's own identity
- [ ] Docker socket proxy and restart against a real Docker Engine (covered only by CI `compose-smoke`, not yet run)
- [ ] Kubernetes adapter against a real cluster (tested against a fake API server; manifests and RBAC arrive with Phase 8)

Notes:
- `create_incident_report` is a write tool without approval (internal artifact, no effect on running systems).
- External MCP clients connect to `http://localhost:8000/api/v1/mcp` with a bearer token; human tokens get read tools only.
- The in-process end-to-end test detaches the demo service's log shipper before the investigation: it hooks the root logger and would otherwise ship every in-process app's logs into the single-connection SQLite test database while the agent writes its steps.

## Phase 6 — Human approval and remediation

- [x] Approval requests, decisions, expiry, validation endpoint (done in Phase 5)
- [x] Agent requests one approval per proposed action, pauses with LangGraph `interrupt` (`awaiting_approval`), resumes on `approval.decided` (approved / rejected / expired); races before and during the pause handled; paused runs reconciled on startup; one active run per incident includes paused runs
- [x] Remediation execution through MCP with the agent's `mcp:write` identity and the approval id (claimed again by the MCP server); verification loop on fresh healthy snapshots; `remediation.executed` / `remediation.verified` events; incident resolved, failed or handed back with a factual summary
- [x] Incident service: expiry sweeper announcing `approval.decided (expired)`, open approvals rejected on resolution, report generated automatically on every resolution, PDF export (fpdf2, core fonts), `previous_severity` on incident events
- [x] Notification service: in-app inbox (broadcast / role-and-above audiences, per-user read state, unread count), channels (webhook with HMAC-SHA256 signature, Slack, SMTP email; secrets by env var name), durable delivery queue with retries/backoff and stuck-delivery recovery, SSRF protection, test endpoint, delivery history, audit, `notifications.events` for the WebSocket hub
- [x] Gateway: notification audience includes higher roles; `remediation.events` streamed on the `agent` channel
- [x] Migration `0006` (notifications schema) — verified upgrade / `alembic check` / downgrade / full cycle on PostgreSQL 16
- [x] Compose service, Dockerfile (wheel install verified), Prometheus target, metrics monitoring, Makefile, `.env.example`
- [x] CI `compose-smoke`: the agent investigates automatically and asks for approval → CI approves → the agent restarts payment-service through MCP and the socket proxy (container start time checked) → recovery verified → incident resolved → report (Markdown/PDF) → replay refused → notifications present
- [x] Tests: 350 (349 + 1 PostgreSQL-only) passing on SQLite/fakeredis and on PostgreSQL 16 + Redis; 90 % line coverage. Approval loop paths (approve, reject, expire, failed restart, unverified recovery, decision before interrupt, manual resolution, lost checkpoint, failed approval request), resume through the real event consumer, startup reconciliation, paused run surviving a restart with `AsyncPostgresSaver`, sweeper, reports/PDF, notification audiences, signatures, retries, SSRF, Slack, SMTP (fake server), channel validation; the in-process end-to-end test now covers fault → approval → restart through MCP → verification → resolution → report
- [x] Real-process check: notification service delivering a signed webhook over real HTTP to a local receiver that verified the signature independently
- [ ] Full loop against real Docker/Kafka (covered only by CI `compose-smoke`, not yet run)
- [ ] Slack and email against real providers (tested against a fake HTTP endpoint and a fake SMTP server)

Notes:
- PDF export uses the core PDF fonts (Latin-1); characters outside it are replaced with `?`. Markdown keeps full Unicode.
- Verification needs a metrics snapshot newer than the action, so it takes at least one collection interval (15 s by default).

## Phase 7 — Frontend dashboard

- [x] Vite 8 + React 19 + TypeScript (strict) + Tailwind 4 + TanStack Query + React Router; UI primitives written in the shadcn/ui style (no generator download)
- [x] Auth flow: login, session restore from the refresh token after reload, single-flight refresh on 401, logout, permission-aware navigation and controls
- [x] All 12 pages (FR-UI-1) on live API data: Login, Overview, Live Log Explorer, Services, Incidents, Incident Details, Agent Execution Timeline, Knowledge Base, MCP Tool Registry, Approval Center, Audit Logs, Settings
- [x] Overview KPIs (FR-UI-2): active incidents, healthy and failed services, MTTD, MTTR, error rate, p95 latency, agent executions, LLM tokens, request rate; charts for per-service error rate, log volume and token usage
- [x] Real-time: one shared WebSocket (first-frame auth, re-auth on token rotation, backoff reconnect), cache invalidation per channel, live log tail, notification bell
- [x] Dependency graph (layered SVG), fault simulation panel, approval center with decision dialogs, incident lifecycle actions, report export (Markdown/PDF), knowledge upload/replace/re-index/delete/GitHub import/search/ask, rules, notification channels and user management
- [x] Loading skeletons, empty states and problem+json error states with correlation ids on every page; responsive layout with a mobile sidebar
- [x] Production image: multi-stage build, unprivileged nginx, same-origin `/api` + `/ws` proxy, strict CSP and security headers, SPA fallback, asset caching, health check; Compose service on :3000
- [x] Gateway: `TRUSTED_PROXY_NETWORKS` — X-Forwarded-For is honoured only from the dashboard's nginx (fixed address in Compose), so direct clients cannot spoof their IP and dashboard users do not share one login rate-limit bucket; auth and demo services trust two hops
- [x] CI: `frontend` job (type-check, tests, build); `compose-smoke` checks the dashboard, its CSP, client-side route fallback and the proxied login
- [x] Tests: 20 dashboard tests (client refresh and errors, WebSocket manager, utilities, login, approval decisions, permissions, incident detail); backend 358 passing on PostgreSQL + Redis (357 + 1 PostgreSQL-only skipped on SQLite)
- [x] Real-browser check (Chrome via Playwright) against locally running services: every page rendered, incident created and investigated through the UI (agent → MCP over HTTP), a real fault injected; production build verified through nginx (CSP, WebSocket, reload, deep links) — no console errors
- [ ] Runtime LLM settings from the dashboard (`PUT /agent/settings`, encrypted key) — moved to Phase 8
- [ ] Dashboard against the full Docker stack (covered by CI `compose-smoke`, not yet run)

Notes:
- Light theme is not provided; the dashboard is dark by design.
- The browser check ran without Kafka and Qdrant: cross-service events and the knowledge base were unavailable there (the knowledge page showed its error state).

## Phase 8 — Testing, security, documentation

- [x] End-to-end incident resolution: in-process tests (fault → detection → investigation → approval → MCP restart → verification → resolution → report) plus the full loop run for real on Docker Compose and on Kubernetes (kind): rollout restart through the Kubernetes API, recovery verified, incident resolved
- [x] Prompt-injection resistance suite (`tests/security`, 48 tests): 26 attack variants incl. zero-width / full-width / bidi obfuscation, chat-template tokens, markdown role headers, approval bypass, analysis steering, encoded payloads, Turkish/Spanish/German phrasing; benign log corpus (no false positives); containment (breakout variants, forged source attributes, hidden characters, sanitized evidence headers); an obedient model that follows every injected instruction cannot get a write tool, its injected remediation is dropped, forged evidence is rejected and the injection is reported although the model denies it
- [x] Guard hardening found by the suite: NFKC normalization and removal of invisible format characters, `< / untrusted >` breakout neutralized, new heuristics, false positive on "run … command" removed, evidence summaries inspected, header fields sanitized
- [x] Coverage: 91 % overall; critical logic modules 85–98 % (agent workflow/runs/evidence/provider settings, approvals 97 %, auth service 88 %, gateway, WebSocket hub 68 % → 97 %, MCP executor/runtime/tools, guard); composition roots (`main.py`) 78–93 %; `make coverage` fails under 85 %
- [x] Runtime LLM settings (`PUT/DELETE /agent/settings`, candidate check on `POST /agent/settings/test`): hot swap without restart, stored for every replica (version check before each run), API key encrypted (Fernet, HKDF from `SETTINGS_ENCRYPTION_KEY`) and write-only, stored key bound to its origin, URL validation (no credentials/query, link-local and metadata refused, `LLM_ALLOWED_HOSTS`), audited incl. refusals; migration `0007`; dashboard dialog with presets and test-before-save
- [x] Kubernetes: Kustomize base + `k8s/local` and `k8s/production` overlays; StatefulSets + PVCs, Jobs, Deployments with probes/limits, Ingress, RBAC (MCP server limited by name to the demo deployments), default-deny network policies, `restricted` Pod Security for every pod; verified on kind (all pods healthy, network policies enforced, full remediation loop) and the production overlay with a server-side dry run
- [x] Grafana dashboards: *AgentOps Platform* (now Kubernetes-aware) and *AgentOps Incidents & AI Agent*, backed by new domain metrics: incident signals by outcome, incidents opened, status transitions, approval outcomes, MCP tool calls and latency, notification deliveries
- [x] Detection quality: settling period for rate-window rules after a resolution (found on Kubernetes: a dependent service's 5xx tail opened a second incident after the fix)
- [x] Robustness: the gateway's Kafka fan-out no longer dies silently on an unexpected error (found by the new WebSocket tests)
- [x] Independent security review; fixed: production now refuses HS256 and every public development secret or placeholder (service-client secrets, DB password, bootstrap passwords); RS256 everywhere with the private key in the auth service only (Compose `jwt-keys` one-shot service, `make k8s-keys`) so a compromised demo service cannot mint tokens; demo services use a database login limited to the `demo` schema (migration `0008`); GitHub imports with the token limited to `GITHUB_REPOSITORIES`; MCP `get_pod_logs` limited to the remediation allowlist; Compose datastores, Prometheus and Grafana bound to 127.0.0.1; notification channels can only reference `NOTIFY_*`/`SLACK_*` variables; per-user WebSocket cap and pending sockets counted. Verified live on Compose and kind (forged HS256 token → 401, demo login denied on `auth`, full loop still resolves)
- [x] Dashboard proxy resolves the gateway per request (nginx template with the container's resolver), so recreating the gateway no longer breaks the dashboard's API (found while testing)
- [x] README in English and Turkish with screenshots, walkthrough, Kubernetes, security and roadmap
- [x] CONTRIBUTING.md, SECURITY.md (reporting, threat model, hardening checklist, known limitations)
- [x] LICENSE (MIT)
- [ ] CI on GitHub: the workflow (incl. new security and Kubernetes jobs) exists locally but is not pushed (the GitHub token lacks the `workflow` scope)

Notes:
- Remaining known limitations (see SECURITY.md): Kafka and Redis without per-client authentication in the bundled setup, access tokens valid up to 15 minutes after deactivation, webhook DNS rebinding window.
- The RAG service keeps the environment's LLM configuration; runtime switching applies to the agent.
- Network policies need a CNI that enforces them (kindnet in kind ≥ 0.24, Calico, Cilium, most managed clusters).

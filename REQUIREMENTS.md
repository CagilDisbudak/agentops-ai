# AgentOps — Requirements

Each requirement has an ID referenced from [TASKS.md](TASKS.md) and from tests (`@pytest.mark.req("FR-AUTH-1")` where useful). Acceptance criteria are written so that they can be verified by an automated test or a scripted demo step.

## Functional Requirements

### Observability (FR-OBS)

| ID | Requirement | Acceptance criteria |
|---|---|---|
| FR-OBS-1 | Collect structured JSON logs from multiple services. | Logs from all four demo services appear in `GET /logs` within 5 s of emission. |
| FR-OBS-2 | Support levels INFO, WARNING, ERROR, CRITICAL (and DEBUG). | Invalid levels are rejected by schema validation and dead-lettered. |
| FR-OBS-3 | Associate logs with service, timestamp, request ID, trace ID. | Fields are persisted and filterable. |
| FR-OBS-4 | Search, filter and paginate logs. | Full-text `q`, service/level/trace/request/time filters, cursor pagination stable under concurrent inserts. |
| FR-OBS-5 | Stream logs to the frontend over WebSocket. | A subscribed client receives `log.ingested` frames matching its filters. |
| FR-OBS-6 | Collect CPU, memory, latency, request count, error rate. | Metric snapshots per service every `METRICS_INTERVAL_SECONDS`. |
| FR-OBS-7 | Integrate with Prometheus. | Demo and platform services expose `/metrics`; metrics service queries the Prometheus HTTP API. |

### Incident detection (FR-DET)

| ID | Requirement | Acceptance criteria |
|---|---|---|
| FR-DET-1 | Detect high HTTP 5xx rate. | `error_rate > threshold` with `request_rate ≥ min` creates an incident. |
| FR-DET-2 | Detect service unavailability. | `up == 0` / readiness failure for N consecutive checks. |
| FR-DET-3 | Detect database connection failures. | ≥ N DB connection error logs within a window. |
| FR-DET-4 | Detect high CPU or memory. | Sustained threshold breach over N snapshots. |
| FR-DET-5 | Detect excessive latency. | p95 above threshold. |
| FR-DET-6 | Detect Kafka consumer lag. | Lag above threshold for N snapshots. |
| FR-DET-7 | Detect repeated exceptions. | Same exception fingerprint ≥ N times within a window. |
| FR-DET-8 | Incidents carry ID, title, description, services, severity, status, created/resolved time, related logs/metrics, AI analysis, remediation. | Fields present in `GET /incidents/{id}`. |
| FR-DET-9 | Statuses OPEN, INVESTIGATING, AWAITING_APPROVAL, RESOLVING, RESOLVED, FAILED with a validated state machine. | Invalid transitions return 409. |
| FR-DET-10 | Deduplicate and correlate. | Repeated signals for an active fingerprint increment `occurrence_count`; signals for the same service inside the correlation window attach to the active incident. |

### AI agent (FR-AGT)

| ID | Requirement | Acceptance criteria |
|---|---|---|
| FR-AGT-1 | LangGraph workflow covering the 11 investigation steps. | Each step appears as a node in the execution timeline. |
| FR-AGT-2 | Tool calling via MCP-discovered tools. | Agent lists tools from the MCP server at runtime. |
| FR-AGT-3 | Conditional execution, state, max iterations, timeouts, retries. | Tests cover loop termination, timeout and retry paths. |
| FR-AGT-4 | Context window management and token tracking. | Token totals persisted per run and visible in the dashboard. |
| FR-AGT-5 | Structured Pydantic outputs with evidence, alternatives, confidence, next steps. | Invalid model output is rejected and retried. |
| FR-AGT-6 | No fabricated evidence. | Evidence references not present in collected state fail validation. |
| FR-AGT-7 | Human approval for state-changing actions; verification after remediation. | Run pauses in `awaiting_approval`, resumes on decision, verifies recovery. |
| FR-AGT-8 | Deterministic mock LLM. | Full demo passes with `LLM_PROVIDER=mock` and no network. |
| FR-AGT-9 | Local (LM Studio, Ollama) and cloud OpenAI-compatible providers. | Configurable base URL/model/key; connectivity test endpoint. |

### RAG (FR-RAG)

| ID | Requirement | Acceptance criteria |
|---|---|---|
| FR-RAG-1 | Sources: Markdown, PDF, runbooks, previous incidents, architecture docs, GitHub docs. | Each source type can be ingested and retrieved. |
| FR-RAG-2 | Pipeline: ingest → extract → chunk → embed → store (Qdrant) → search → retrieve → generate. | Integration test against in-memory Qdrant. |
| FR-RAG-3 | Metadata filtering and citations. | Filters on source type, tags, services; answers include source references. |
| FR-RAG-4 | Upload, index, update, delete via dashboard. | Buttons call working endpoints; vectors removed on delete. |

### MCP (FR-MCP)

| ID | Requirement | Acceptance criteria |
|---|---|---|
| FR-MCP-1 | Custom server with the official MCP SDK exposing the 11 listed tools. | `tools/list` returns them with JSON schemas. |
| FR-MCP-2 | stdio and Streamable HTTP transports. | Both start from the same server definition. |
| FR-MCP-3 | Separate read and write permissions. | Write tools reject tokens without `mcp:write` and without a matching approval. |
| FR-MCP-4 | Audit trail of every tool execution. | Audit entry per call including denied calls. |

### Human-in-the-loop (FR-HITL)

| ID | Requirement | Acceptance criteria |
|---|---|---|
| FR-HITL-1 | Approval before restart, scale, external issue creation, remediation commands, configuration change. | Those actions are classified `write` and blocked without approval. |
| FR-HITL-2 | Approval dashboard with action, reasoning, impact, risk, evidence, approve/reject. | All fields rendered from API data. |
| FR-HITL-3 | No unrestricted shell execution; allowlisted demo environment only. | No code path executes shell commands; non-allowlisted targets are rejected. |

### Reports (FR-REP)

| ID | Requirement | Acceptance criteria |
|---|---|---|
| FR-REP-1 | Structured report: summary, timeline, services, RCA, evidence, remediation, outcome, prevention. | Report schema validated. |
| FR-REP-2 | Markdown and PDF export. | Both downloads succeed with correct content type. |

### Auth (FR-AUTH)

| ID | Requirement | Acceptance criteria |
|---|---|---|
| FR-AUTH-1 | JWT access + refresh tokens. | Login returns both; refresh rotates; reused refresh token revokes the family. |
| FR-AUTH-2 | RBAC with admin, engineer, viewer. | Permission matrix enforced (tests per role). |
| FR-AUTH-3 | Password hashing. | Argon2id hashes; plaintext never stored or logged. |
| FR-AUTH-4 | Rate limiting. | Login and API limits return 429 with `Retry-After`. |
| FR-AUTH-5 | Audit logging. | Security-relevant actions recorded. |
| FR-AUTH-6 | Prompt-injection protection for ingested logs/documents. | Injection test suite passes. |

### Notifications (FR-NOT)

| ID | Requirement | Acceptance criteria |
|---|---|---|
| FR-NOT-1 | In-app notifications. | Created on incident created/escalated/resolved; unread count; mark read. |
| FR-NOT-2 | Webhook notifications (HMAC-SHA256 signed). | Delivery with retries; signature header verifiable. |
| FR-NOT-3 | Optional Slack and email. | Enabled only when configured; test endpoint. |

### Frontend (FR-UI)

| ID | Requirement |
|---|---|
| FR-UI-1 | Pages: Login, Overview, Live Log Explorer, Services, Incidents, Incident Details, Agent Execution Timeline, Knowledge Base, MCP Tool Registry, Approval Center, Audit Logs, Settings. |
| FR-UI-2 | Overview metrics: active incidents, healthy/failed services, MTTD, MTTR, error rate, average latency, agent executions, LLM token consumption. |
| FR-UI-3 | Real-time charts, dependency visualization, severity indicators, searchable tables, responsive layout, loading and error states, no hardcoded data. |

### Demo (FR-DEMO)

| ID | Requirement |
|---|---|
| FR-DEMO-1 | User, Order, Payment, Inventory services with realistic flows. |
| FR-DEMO-2 | Fault simulation: DB failure, HTTP 500, latency, crash, CPU overload, Kafka consumer failure. |
| FR-DEMO-3 | The 11-step end-to-end scenario runs locally with the mock LLM. |

## Non-Functional Requirements

| ID | Requirement |
|---|---|
| NFR-1 | Clean Architecture, SOLID, dependency injection, type hints throughout (mypy-clean core). |
| NFR-2 | Structured JSON logging with correlation IDs across HTTP and Kafka. |
| NFR-3 | Centralized exception handling with problem+json. |
| NFR-4 | Alembic migrations; no `create_all` in production. |
| NFR-5 | Health and readiness endpoints; graceful shutdown. |
| NFR-6 | Versioned Kafka event schemas, idempotent consumers, exponential backoff, DLQs. |
| NFR-7 | Environment-based configuration; secrets never committed; production refuses insecure defaults. |
| NFR-8 | OpenAPI documentation for every HTTP service. |
| NFR-9 | ≥ 80 % test coverage for critical backend logic (auth, detection, agent, MCP permissions, approvals, events). |
| NFR-10 | `docker compose up --build` starts the complete platform. |
| NFR-11 | All code, comments, docs and UI text in English. |

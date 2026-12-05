<div align="center">

# AgentOps

**AI-powered incident detection, investigation and resolution — with a human in the loop.**

[English](README.md) · [Türkçe](README.tr.md)

![AgentOps dashboard](docs/images/readme/overview.png)

</div>

AgentOps watches a fleet of microservices, notices when something breaks, lets an AI agent work out *why*, proposes a
fix, waits for a human to approve it, applies it safely and checks that the service really recovered. Everything runs
locally with one command and works fully offline with a deterministic mock LLM — or with OpenAI, LM Studio or Ollama.

> **Status:** all eight phases are complete: backend, AI agent, RAG, MCP, approvals, notifications, dashboard,
> Kubernetes, security review and tests. The full loop is verified on Docker Compose and on Kubernetes (kind).
> See [TASKS.md](TASKS.md).

## Contents

- [What it does](#what-it-does)
- [A tour of the dashboard](#a-tour-of-the-dashboard)
- [Quick start](#quick-start)
- [Walkthrough: from fault to resolved incident](#walkthrough-from-fault-to-resolved-incident)
- [Architecture](#architecture)
- [Run it on Kubernetes](#run-it-on-kubernetes)
- [Monitoring with Grafana](#monitoring-with-grafana)
- [Safety by design](#safety-by-design)
- [Using a real LLM](#using-a-real-llm)
- [Connecting an MCP client](#connecting-an-mcp-client)
- [Local development and tests](#local-development-and-tests)
- [Configuration](#configuration)
- [Roadmap](#roadmap) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [License](#license)

## What it does

```mermaid
flowchart LR
    A[Fault in a service] --> B[Logs and metrics<br/>collected]
    B --> C[Detection rule fires<br/>incident opened]
    C --> D[AI agent investigates<br/>logs · metrics · history · runbooks]
    D --> E[Root cause analysis<br/>+ remediation proposal]
    E --> F{Human approval}
    F -- approved --> G[Action executed<br/>through MCP]
    G --> H[Recovery verified]
    H --> I[Incident resolved<br/>report generated]
    F -- rejected --> J[Handed back<br/>to the on-call team]
```

| Capability | In short |
|---|---|
| **Observability** | Structured JSON logs over Kafka, full-text log search, live tail; health probes and Prometheus metrics (CPU, memory, p95 latency, request and error rate, consumer lag); service dependency graph. |
| **Incident detection** | Eight editable rules (5xx rate, unavailability, database failures, CPU, memory, latency, consumer lag, repeated exceptions) with deduplication, dependency-aware correlation, escalation, a validated lifecycle, timeline and evidence. MTTD and MTTR statistics. |
| **AI investigation** | A LangGraph agent collects evidence through tools, retrieves runbooks and past incidents (RAG over Qdrant), forms hypotheses, evaluates its confidence and produces a structured root cause analysis — primary and alternative explanations, confidence, cited evidence, next steps. It may only cite evidence it actually collected. |
| **Human-in-the-loop remediation** | The agent requests one approval per proposed action and pauses. On approval it executes the action through the MCP server, waits for a fresh healthy metrics snapshot and resolves the incident — or marks it failed. Approvals are single use and parameter-exact. |
| **MCP server** | 13 tools over Streamable HTTP and stdio (official SDK) with read/write scopes, approval enforcement, Docker and Kubernetes runtime adapters, GitHub integration and an audit entry for every call. |
| **Reports and notifications** | Versioned incident reports composed from stored facts (Markdown and PDF). In-app notifications plus HMAC-signed webhooks, Slack and email with a durable retry queue. |
| **Dashboard** | Real-time React dashboard for everything above; every number comes from the API, permissions shape the UI. |
| **Platform** | 10 Python microservices, Kafka, PostgreSQL, Redis, Qdrant, Prometheus, Grafana; JWT + refresh tokens, RBAC, audit trail; one `docker compose up`. |

## A tour of the dashboard

### Overview
KPIs for active incidents, healthy and failed services, MTTD, MTTR, error rate, latency, agent executions and LLM token
usage; per-service error rates, log volume, token consumption and the dependency graph — all live over WebSocket.
The bell collects in-app notifications for incidents, approvals and remediations.

![Overview with notifications](docs/images/readme/overview-notifications.png)

### Services and fault simulation
Health, status reasons and metric time series per service, the dependency graph, and a fault panel that injects real
failures (database outage, HTTP 500s, latency, crash, CPU saturation, stalled Kafka consumer).

![Services](docs/images/readme/services.png)

### Live log explorer
Search by text, service and level with cursor paging, while new lines stream in as they are ingested. Rows expand to
trace ids, stack traces and structured attributes.

![Live logs](docs/images/readme/logs.png)

### Incidents and AI analysis
The root cause analysis with confidence, the primary hypothesis, alternative explanations, cited evidence and the
proposed remediation; the incident timeline records every signal, decision and action.

<p>
  <img src="docs/images/readme/incident-analysis.png" alt="AI root cause analysis" width="49%">
  <img src="docs/images/readme/incident-timeline.png" alt="Incident timeline" width="49%">
</p>

### Approval center
Nothing that changes a running system happens without a decision here: the action and its exact parameters, the
agent's reasoning, expected impact, risk and supporting evidence, with approve and reject.

<p>
  <img src="docs/images/readme/approvals.png" alt="Approval center" width="49%">
  <img src="docs/images/readme/approve-dialog.png" alt="Approve dialog" width="49%">
</p>

### Agent execution timeline
Every investigation step by step — graph nodes, tool calls through MCP and LLM calls with inputs, outputs, durations
and tokens — continuing across the pause for approval, with the execution and verification result.

![Agent execution timeline](docs/images/readme/agent-run.png)

### Incident reports
Generated on every resolution from stored facts only: executive summary, timeline, root cause, evidence, remediation,
outcome and preventive recommendations; downloadable as Markdown or PDF.

![Incident report](docs/images/readme/report.png)

### Knowledge base, MCP tools, audit and settings
Upload and index runbooks, PDFs and repository docs and ask grounded questions with citations; inspect the MCP tool
registry and every tool call; search the audit trail; tune detection rules, notification channels and users.

<p>
  <img src="docs/images/readme/knowledge.png" alt="Knowledge base" width="49%">
  <img src="docs/images/readme/mcp.png" alt="MCP tool registry" width="49%">
</p>
<p>
  <img src="docs/images/readme/audit.png" alt="Audit log" width="49%">
  <img src="docs/images/readme/rules.png" alt="Detection rules" width="49%">
</p>

### Works on mobile
The layout adapts down to phone width, so an on-call engineer can review and approve from anywhere.

<p align="center"><img src="docs/images/readme/mobile.png" alt="Approval center on a phone" width="300"></p>

## Quick start

**Requirements:** Docker Desktop (or Docker Engine) with Compose v2.24+, about 8 GB of memory for Docker.

```bash
git clone https://github.com/CagilDisbudak/agentops-ai.git
cd agentops-ai
docker compose up --build -d
```

The first build takes a few minutes. `docker compose ps` shows every service as `healthy` when it is ready. No `.env`
file is needed for local use; copy `.env.example` to `.env` to change anything.

> On macOS, if the `docker` command is not found after installing Docker Desktop, add `~/.docker/bin` to your `PATH`
> (or enable *Settings → Advanced → System* in Docker Desktop).

| URL | What |
|---|---|
| **http://localhost:3000** | **Dashboard** |
| http://localhost:8000/docs | API gateway (OpenAPI) |
| http://localhost:3001 | Grafana (`admin` / `agentops`) |
| http://localhost:9090 | Prometheus |

Demo accounts (development defaults from `docker-compose.yml` — **change them for anything but local use**):

| Role | Email | Password | Can |
|---|---|---|---|
| Admin | `admin@agentops.local` | `Admin!Pass2026` | everything, incl. audit log, rules, channels, users |
| Engineer | `engineer@agentops.local` | `Engineer!Pass2026` | approve actions, run the agent, inject faults, manage incidents and documents |
| Viewer | `viewer@agentops.local` | `Viewer!Pass2026` | read-only |

Stop with `docker compose down`; add `-v` to also delete the data volumes.

## Walkthrough: from fault to resolved incident

1. **Sign in** at http://localhost:3000 as the engineer or admin. The traffic generator is already placing orders.
2. **Break something:** *Services* → *Fault simulation* → **Inject** on `payment-service` → *Database connection
   failures*. The service now really fails: its database driver gets "connection refused".
3. **Watch detection:** within seconds the service turns *degraded*, error logs stream into *Live logs*, and an
   incident appears under *Incidents* with the failing log lines as evidence.
4. **Read the AI analysis:** the agent starts automatically. Open the incident: the root cause analysis names
   `payment-service`'s database connection with its confidence, alternative explanations and evidence, and proposes a
   restart.
5. **Decide:** the incident is *Awaiting approval*. In the *Approval center* review the reasoning, impact and risk,
   then **Approve**.
6. **See it fixed:** the agent restarts the container through the MCP server, waits for a healthy metrics snapshot
   newer than the restart and resolves the incident. The *Report* tab has the incident report (Markdown/PDF), the bell
   shows the notifications, and *Agent runs* shows every step.

The same flow is available through the API:

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"engineer@agentops.local","password":"Engineer!Pass2026"}' | jq -r .access_token)
curl -s -X POST http://localhost:8000/api/v1/demo/payment-service/faults -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"type":"db_failure"}'
curl -s "http://localhost:8000/api/v1/approvals?status=pending" -H "Authorization: Bearer $TOKEN" | jq '.items[0]'
```

Other faults: `http_500`, `latency`, `crash`, `cpu_overload`, `kafka_consumer_failure` (inventory only).

## Architecture

```mermaid
flowchart LR
    ui[Dashboard<br/>React · nginx] -->|REST + WebSocket| gw[API Gateway]
    gw --> auth[Auth]
    gw --> logs[Log Collection]
    gw --> met[Metrics Collection]
    gw --> inc[Incident Management<br/>approvals · reports]
    gw --> agent[AI Agent<br/>LangGraph]
    gw --> rag[RAG<br/>knowledge base]
    gw --> mcp[MCP Server]
    gw --> notif[Notifications]
    gw -->|fault injection| demo[Demo services<br/>user · order · payment · inventory]
    agent -->|tools over MCP| mcp
    mcp --> logs & met & inc & rag
    mcp -->|approved restarts| proxy[Docker socket proxy]
    proxy --> demo
    demo -->|logs · orders| kf[(Kafka)]
    kf --> logs & inc & agent & rag & notif & gw
    rag --> qd[(Qdrant)]
    auth & logs & met & inc & agent & rag & notif --> pg[(PostgreSQL)]
    met -->|PromQL| prom[(Prometheus)]
    prom --> graf[Grafana]
```

Each service owns its PostgreSQL schema and talks to the others through REST (with service tokens) and versioned
Kafka events. The design — service boundaries, the end-to-end sequence, the agent workflow, the security model and the
architecture decisions — is in [ARCHITECTURE.md](ARCHITECTURE.md). Contracts: [HTTP API](docs/api.md) ·
[Kafka events](docs/events.md) · [database](docs/database.md) · [frontend](docs/frontend.md).

## Run it on Kubernetes

Kustomize manifests deploy the same platform to any cluster: StatefulSets with persistent volumes for the
datastores, Deployments with probes and resource limits, an Ingress, RBAC and default-deny network policies. Every
pod passes the `restricted` Pod Security profile, and the MCP server's Kubernetes role can only restart or scale the
four demo deployments, by name.

```bash
make k8s-up                       # kind cluster + images + token signing keys + kubectl apply -k k8s/local
kubectl -n agentops get pods -w
kubectl -n agentops port-forward svc/dashboard 3000:8080
```

On Kubernetes the agent's restarts become rollout restarts through the Kubernetes API. `k8s/production` is a template
for a real cluster (your registry, a git-ignored secrets file, TLS hostname, production mode). Details:
[k8s/README.md](k8s/README.md).

## Monitoring with Grafana

Two dashboards are provisioned (http://localhost:3001, `admin` / `agentops`): **AgentOps Platform** (traffic,
latency, errors, CPU, memory, Kafka, active faults) and **AgentOps Incidents & AI Agent** (detection signals by
outcome, incidents, agent runs and duration, LLM tokens, approvals, MCP tool calls and latency, notifications).

![Grafana: incidents and AI agent](docs/images/readme/grafana-incidents-ai.png)

## Safety by design

- **No unrestricted execution.** The model only ever receives read-only tools. State-changing actions are executed by
  code, only through the MCP server, only for allowlisted demo services, and only with an approved, unexpired,
  unused approval whose action and parameters match exactly. There is no shell or exec path anywhere.
- **Defence in depth for approvals.** The agent requests approval and the MCP server checks it again at execution
  time; the incident service claims it atomically, so it can be used once even under concurrent calls.
- **No fabrication.** Evidence gets stable IDs when it is collected; an analysis citing anything else is rejected.
  Reports are composed only from stored facts; verification needs a real healthy snapshot after the action.
- **Untrusted input.** Logs, documents and incident text are normalized (no hidden Unicode), delimited in blocks they
  cannot close, flagged for injection patterns and capped before they reach the model; capabilities are enforced in
  code, not in the prompt. A dedicated suite (`make test-security`) checks that even a model obeying every injected
  instruction cannot widen what the agent does.
- **Least privilege.** Tokens are signed with RS256 and only the auth service holds the private key, so no other
  service, least of all the breakable demo services, can mint one. The demo services use a database login limited
  to their own schema. Docker access goes through a socket proxy (list, logs, restart only) on a private network;
  `mcp:write` is a service-only scope; RBAC is re-checked in every service.
- **Accounts and audit.** Argon2id, 15-minute JWTs, rotating refresh tokens with reuse detection, lockout and rate
  limits; every login, denial, approval, tool call, settings change and remediation is audited with the real client IP.
- **Safe defaults.** With `ENVIRONMENT=production`, services refuse to start with any public development secret or
  placeholder. The threat model and a hardening checklist are in [SECURITY.md](SECURITY.md).

## Using a real LLM

The default `mock` provider needs no model and gives reproducible results. For a real model set in `.env`:

```bash
# OpenAI
LLM_PROVIDER=openai_compatible
LLM_API_KEY=sk-...
LLM_MODEL=gpt-4o-mini

# LM Studio (load a tool-calling model and start its server)
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=http://host.docker.internal:1234/v1
LLM_MODEL=qwen2.5-7b-instruct
LLM_STRUCTURED_METHOD=json_schema

# Ollama
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=http://host.docker.internal:11434/v1
LLM_MODEL=llama3.1:8b
```

Then `docker compose up -d agent-service rag-service` and use *Settings → AI provider → Test connection*.

Administrators can also switch the agent's provider at runtime under *Settings → AI provider → Change provider*,
test the candidate before saving, and go back to the environment configuration with one click. The change applies
to the next LLM call without a restart and reaches every agent replica; the API key is encrypted at rest and never
shown again, and it is never sent to a different server than the one it was entered for. The same safeguards apply
to every provider.

![Changing the LLM provider at runtime](docs/images/readme/provider-dialog.png)

## Connecting an MCP client

External MCP clients (IDEs, desktop assistants, agents) use the gateway endpoint with a bearer token. A user token gives read tools;
write tools need a service client with `mcp:write` and, for system-changing tools, an approved `approval_id`.

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"engineer@agentops.local","password":"Engineer!Pass2026"}' | jq -r .access_token)
curl -s -X POST http://localhost:8000/api/v1/mcp -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

For stdio, run `uv --directory backend run python -m agentops.mcp --stdio` with `SERVICE_CLIENT_ID`,
`SERVICE_CLIENT_SECRET`, `AUTH_SERVICE_URL` and the service URLs in its environment.

## Local development and tests

Requirements: [uv](https://docs.astral.sh/uv/) (installs Python 3.12) and Node.js 22+.

```bash
make install            # backend dependencies (all service extras)
make check              # ruff + mypy --strict + pytest
make test-security      # prompt-injection resistance suite
make coverage           # coverage report, fails under 85 %
make up-infra           # only Postgres, Redis, Kafka, Qdrant, Prometheus, Grafana in Docker
make migrate            # alembic upgrade head (DATABASE_URL)
make run-gateway        # also run-auth, run-logs, run-metrics, run-incidents, run-agent, run-rag, run-mcp, run-notifications
make fe-install && make fe-dev   # dashboard on :5173, proxying /api and /ws to the gateway on :8000
make fe-check           # dashboard type-check + tests
```

The backend test suite (≈450 tests, 91 % line coverage) needs no infrastructure — SQLite, fakeredis and an in-memory
event bus — and runs unchanged against real PostgreSQL and Redis with `TEST_DATABASE_URL` / `TEST_REDIS_URL`. It
includes end-to-end tests that drive a fault through detection, investigation, approval, remediation and resolution
in-process. The dashboard has its own Vitest + Testing Library suite.

## Configuration

All services read environment variables; [.env.example](.env.example) documents the ones you are likely to change.

| Variable | Default | Purpose |
|---|---|---|
| `ENVIRONMENT` | `development` | `production` refuses development secrets, HS256 tokens and wildcard CORS |
| `JWT_PRIVATE_KEY_FILE` / `JWT_PUBLIC_KEY_FILE` | generated | RS256 signing key (auth service only) / verification key (every service); Compose generates them on first start |
| `POSTGRES_PASSWORD` / `DEMO_DATABASE_PASSWORD` | dev values | platform database login / the demo services' login (demo schema only) |
| `DEMO_ADMIN_PASSWORD` / `DEMO_ENGINEER_PASSWORD` / `DEMO_VIEWER_PASSWORD` | dev values | demo account passwords |
| `LLM_PROVIDER` / `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | `mock` | AI provider (see above) |
| `SETTINGS_ENCRYPTION_KEY` / `LLM_ALLOWED_HOSTS` | — | encrypts API keys entered in the dashboard / restricts provider hosts |
| `AGENT_AUTO_INVESTIGATE` / `AGENT_AUTO_INVESTIGATE_MIN_SEVERITY` | `true` / `medium` | automatic investigations |
| `AGENT_REQUEST_APPROVALS` | `true` | request approvals and remediate (`false`: analysis only) |
| `AGENT_VERIFY_TIMEOUT_SECONDS` | `180` | how long to wait for recovery after an action |
| `APPROVAL_TTL_SECONDS` | `1800` | how long an approval stays valid |
| `EMBEDDING_PROVIDER` | `hash` | `hash` (offline) or `openai_compatible` embeddings |
| `GITHUB_TOKEN` / `GITHUB_REPOSITORIES` | — | GitHub docs import, commits and (approved) issues; with a token only listed repositories |
| `SETTLE_SECONDS` | `120` | after a resolution, error-rate/latency tails on related services do not open new incidents |
| `SMTP_HOST` … / `SLACK_WEBHOOK_URL` / `NOTIFY_WEBHOOK_SECRET` | — | notification channels |
| `DASHBOARD_PORT` / `GATEWAY_PORT` | `3000` / `8000` | host ports |

The complete list, per service, is in [docs/api.md](docs/api.md), [ARCHITECTURE.md](ARCHITECTURE.md) and each
service's `config.py` under `backend/src/agentops/`.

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
| 8 | Testing, security review, Kubernetes, Grafana, runtime LLM settings, documentation | ✅ Done |

Next ideas: Kafka SASL/ACLs and Redis ACLs in the bundled setup, a Helm chart, and pushing the CI workflow to GitHub.

## License

[MIT](LICENSE)

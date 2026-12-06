<div align="center">

# AgentOps

**AI-powered incident detection, investigation and resolution — with a human in the loop.**

[English](README.md) · [Türkçe](README.tr.md)

![AgentOps demo: a service breaks, the AI finds the cause, a person approves the fix, the service recovers](docs/images/readme/demo.gif)

<sub>A real run, recorded from the dashboard. Waiting periods are sped up (marked ⏩).</sub>

</div>

## What is AgentOps?

**AgentOps is an AI assistant for keeping online services running.** When one of your services breaks, it notices
within seconds, finds out *why*, explains it in plain words and proposes a fix. A person approves the fix with one
click; AgentOps applies it safely and checks that the service has really recovered.

- **The problem:** when something fails in production, engineers lose precious minutes digging through logs and charts
  across many services to find the cause — often at night, under pressure.
- **What AgentOps does:** it watches logs and measurements of every service, opens an incident when a rule detects a
  problem, and lets an AI agent collect the evidence (logs, metrics, past incidents, runbooks) and reason about the
  root cause.
- **Why it is safe:** the AI can only *read*. Anything that changes a running system (restart, scale, open an issue)
  is a proposal that runs only after a human approves it, only once, and only on an allowlisted set of services.
  The AI may only cite evidence it actually collected, and every step is recorded.

A concrete example: the payment service loses its database connection → AgentOps opens an incident a second later →
the AI reports "payment-service cannot connect to its database (very likely)" with the failing log lines as proof and
proposes "Restart payment-service" → an engineer clicks **Approve** → the service is restarted, recovery is verified,
the incident is closed and a report is written. Typically in under a minute.

Everything runs on your machine with one command, fully offline with a built-in demo model, or with OpenAI,
LM Studio or Ollama.

## Technology stack

| Area | Technologies |
|---|---|
| Backend services | Python 3.12, FastAPI, Pydantic, SQLAlchemy (async), Alembic, uv |
| AI agent | LangGraph (stateful workflow with human-in-the-loop pauses), LangChain, OpenAI-compatible APIs (OpenAI, LM Studio, Ollama), built-in deterministic model for offline use |
| Knowledge base (RAG) | Qdrant vector database, document chunking and embeddings, PDF and Markdown ingestion, GitHub import |
| Tool access | Model Context Protocol (MCP, official Python SDK) over Streamable HTTP and stdio |
| Data and messaging | PostgreSQL 16, Redis, Apache Kafka (KRaft) |
| Observability | Prometheus, Grafana, structured JSON logs, W3C trace context |
| Dashboard | React 19, TypeScript, Vite, Tailwind CSS 4, TanStack Query, React Router, Recharts; English and Turkish, dark and light theme |
| Security | JWT (RS256) with rotating refresh tokens, Argon2id, role-based access control, encrypted secrets, audit trail, prompt-injection defences |
| Deployment | Docker Compose, Kubernetes (Kustomize, RBAC, network policies, Pod Security), nginx |
| Quality | pytest (≈450 tests, 91 % coverage), mypy (strict), Ruff, Vitest + Testing Library, Playwright for screenshots |

> **Status:** all eight phases are complete: backend, AI agent, RAG, MCP, approvals, notifications, dashboard,
> Kubernetes, security review and tests. The full loop is verified on Docker Compose and on Kubernetes (kind).
> See [TASKS.md](TASKS.md).

## Contents

- [What is AgentOps?](#what-is-agentops) · [Technology stack](#technology-stack)
- [How it works](#how-it-works)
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

## How it works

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

The dashboard is written for two readers at once: someone who has never seen the platform should understand in a
minute what is going on and whether anything needs them, and an engineer finds every technical detail one click
away. It speaks **English and Turkish** (switch in the header), is **dark by default** with a light theme, and works
on phones. Colour always means the same thing: green is healthy, amber means a person has to decide, red is a
problem and violet is the AI.

### Overview: is everything OK?
When all is well, one sentence says so, next to three numbers (open incidents, time to detect, time to resolve) and a
live map of the demo shop built from the services' real dependencies, with traffic moving along its lines.

![Overview when everything is healthy](docs/images/readme/home-calm.png)

During an incident the same page says what broke, what the AI found and how sure it is, and puts the decision right
there: the proposed fix in one sentence, why, what will happen, the risk, and *Approve and apply* or *Reject*. The
failing service lights up on the map; below are what the AI did, step by step, and the impact.

![Overview during an incident, with a decision waiting](docs/images/readme/home.png)

Afterwards the overview tells the last incident from start to finish: detected, cause found, approved, fix applied,
recovery verified, and how long each step took.

![The last incident, start to finish](docs/images/readme/home-story.png)

### An incident, told as a story
Every incident shows where it stands (Detected → AI investigating → Your decision → Fixing → Resolved). When the AI
proposes a fix, the decision is at the top of the page: what it wants to do in one sentence ("Restart
payment-service"), why, what will happen, and the risk explained.

![Incident waiting for a decision](docs/images/readme/incident-decision.png)

Below it, the analysis in plain words: what happened, the most likely cause with the AI's confidence ("Very likely"),
the evidence behind it (detections, log lines, runbooks and past incidents), other possible explanations and the
recommended next steps. The timeline, evidence IDs and raw data are in the tabs underneath.

![Incident page: where the time went, the analysis and the timeline](docs/images/readme/tour-incident.gif)

### Deciding
Approving explains exactly what the approval allows: this one action, once, followed by a recovery check.

![Approve dialog](docs/images/readme/approve-dialog.png)

A resolved incident opens with **How it was solved**: the problem the AI found, what was done (which action, who
approved it, when, the result) and the verified recovery, under the total time from detection to recovery and where
that time went (AI analysis, human decision, fix, verification). The report is one click away.

![Resolved incident: how it was solved](docs/images/readme/incident-resolved.png)

### Notifications
Every incident, decision and fix also lands in the bell, written in the language you use; each notification opens its
incident. The same events can go to webhooks, Slack or email.

![Notifications](docs/images/readme/tour-notifications.gif)

### Decisions, report and AI activity
The *Decisions* page lists every fix the AI wants to apply.

![Decisions](docs/images/readme/decisions.png)

The incident report is written from recorded facts only: a summary, **how it was fixed** (which action ran, who
approved it, when, and the verified recovery), the outcome and how to prevent it. It is shown, and downloaded as
Markdown or PDF, in the language you choose.

![Incident report, switching between English and Turkish](docs/images/readme/tour-report.gif)

*AI activity* shows each investigation step by step: what the AI looked at, through which tool, and what it
concluded.

![AI activity](docs/images/readme/tour-agent.gif)

### Services, logs and fault simulation
Health and measurements of every service, with a panel to break a demo service on purpose (database outage, failing
requests, slow responses, crash, CPU overload, stuck message processing) and watch AgentOps react. *Live logs* streams
and searches every log line.

![Services and their measurements](docs/images/readme/tour-services.gif)

![Live logs](docs/images/readme/tour-logs.gif)

### Knowledge base, AI tools, audit and settings
Upload runbooks and repository docs and ask questions answered with citations; see what the AI is allowed to look at
and do (MCP tools) and every call it made; search the audit log; tune detection rules, notification channels, users
and the AI provider.

![Asking the knowledge base](docs/images/readme/tour-knowledge.gif)

<p>
  <img src="docs/images/readme/mcp.png" alt="AI tools" width="32%">
  <img src="docs/images/readme/audit.png" alt="Audit log" width="32%">
  <img src="docs/images/readme/rules.png" alt="Detection rules" width="32%">
</p>

### Look and feel
A sign-in page that says what AgentOps does; in the demo stack the form comes filled in with the demo admin, so
signing in is one Enter.

![Signing in](docs/images/readme/tour-login.gif)

English or Turkish, dark or light, switched from the header; and a ⌘K quick search that jumps to any page or incident
from the keyboard.

<p>
  <img src="docs/images/readme/tour-look.gif" alt="Switching language and theme" width="49%">
  <img src="docs/images/readme/tour-palette.gif" alt="Quick search" width="49%">
</p>

### On a phone
<p align="center"><img src="docs/images/readme/tour-mobile.gif" alt="The dashboard on a phone" width="300"></p>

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

The sign-in form comes filled in with the demo admin, so signing in is a single Enter. Set
`DASHBOARD_DEMO_LOGIN=false` (and rebuild the dashboard) when others can reach it.

Stop with `docker compose down`; add `-v` to also delete the data volumes.

## Walkthrough: from fault to resolved incident

1. **Sign in** at http://localhost:3000 as the engineer or admin. The traffic generator is already placing orders.
2. **Break something:** *Services* → *Fault simulation* → **Break** on `payment-service` → *Database connection
   failures* → **Start the fault**. The service now really fails: its database driver gets "connection refused".
3. **Watch detection:** within seconds the service shows *Having problems*, error lines stream into *Live logs*, and
   the home page reports the new problem.
4. **Read the AI analysis:** the AI starts automatically. Open the incident: it explains what happened, names the most
   likely cause (`payment-service` cannot reach its database) with its confidence and evidence, and proposes
   "Restart payment-service".
5. **Decide:** the home page says *A decision is waiting for you*. Review the reasoning, impact and risk on the
   incident page (or under *Decisions*), then **Approve**.
6. **See it fixed:** the restart runs through the MCP server, AgentOps waits for a healthy measurement taken after the
   restart and resolves the incident. *Read the report* opens the incident report (Markdown/PDF), the bell shows the
   notifications, and *AI activity* shows every step.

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
| `SETTLE_SECONDS` | `120` | after a resolution, error-rate/latency after-effects on related services (the rate-window tail, the blip of a restart) wait this long before they can open an incident |
| `MAX_EVENT_AGE_SECONDS` | `300` | logs and metric snapshots older than this are not evaluated (no incidents from a replayed backlog) |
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

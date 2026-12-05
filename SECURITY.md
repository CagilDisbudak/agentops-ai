# Security

AgentOps gives an AI agent a view into production systems and a path to change them. This document describes
how that path is constrained, what is assumed, and how to report a vulnerability.

## Reporting a vulnerability

Please do not open a public issue for security problems. Use GitHub's private vulnerability reporting
(**Security → Report a vulnerability**) on this repository, with:

- the affected component and version (commit),
- steps to reproduce or a proof of concept,
- the impact you observed or expect.

You will get an acknowledgement within five working days. Fixes are released as soon as they are verified, and
reporters are credited unless they prefer otherwise.

## Security review

An independent review of the code and manifests was done in Phase 8. Fixed as a result: production acceptance of
placeholder and development secrets, the shared HMAC signing key reaching every service (now RS256 with the private
key in the auth service only), the demo services' platform database login, GitHub imports with the platform token
not limited to `GITHUB_REPOSITORIES`, raw platform/datastore logs readable through MCP, datastores published on all
host interfaces in Docker Compose, notification channels able to reference any environment variable, and a single
user being able to take every WebSocket slot. The remaining items are listed under known limitations.

## Supported versions

The project is pre-1.0: only the latest commit on `main` receives security fixes.

## Threat model in brief

| Asset | Threat | Main controls |
|---|---|---|
| Running services | The agent (or someone steering it) changes systems it should not | Read-only tools for the model; actions only via the MCP server, only for allowlisted demo services, only with an approved, unexpired, single-use, parameter-exact approval; Kubernetes Role limited to those deployments by name |
| Agent behaviour | Prompt injection through logs, documents, incident text, tool output | Delimited untrusted blocks the content cannot close; Unicode normalization; injection heuristics surfaced in the analysis; capabilities enforced in code, not in the prompt (see `backend/tests/security`) |
| Truthfulness | The agent invents evidence or results | Evidence IDs assigned at collection; analyses citing unknown IDs are rejected; reports built from stored facts; recovery verified with a fresh metrics snapshot taken after the action |
| Accounts and tokens | Credential stuffing, token theft, privilege escalation, token forgery from a compromised service | Tokens signed with RS256: only the auth service holds the private key, every other service (including the breakable demo services) only verifies; Argon2id, lockout and rate limits, 15-minute access tokens, rotating refresh tokens with reuse detection, RBAC re-checked in every service, service tokens with explicit scopes (`mcp:write` is service-only) |
| Data | A compromised demo service reads or changes platform data | The demo services use their own database login limited to the `demo` schema; platform pod and datastore logs are not readable through MCP (`get_pod_logs` only covers the remediation allowlist) |
| Secrets | Leakage through API, logs, audit, frontend | Secrets are write-only (LLM keys encrypted at rest with a key from `SETTINGS_ENCRYPTION_KEY`); audit details redacted; `.env.example` and the production secrets template contain no values |
| Network | SSRF through configurable URLs, IP spoofing | Webhooks must resolve to public addresses (allowlist for exceptions); LLM URLs refuse link-local and metadata addresses and a stored key never follows a changed origin; `X-Forwarded-For` honoured only from trusted proxy networks; Kubernetes network policies (default deny) |
| Container runtime | Breakout or host access through Docker | Docker access only through a socket proxy (list, logs, restart) on an internal network; Kubernetes pods meet the `restricted` Pod Security profile |

## Hardening checklist for a real deployment

- Set `ENVIRONMENT=production`. Services then refuse to start with HS256, without a public key, with wildcard CORS,
  or with any public development default or placeholder: service-client secrets, the database password, and in the
  auth service the bootstrap passwords and service-client secrets (it also requires the private key).
- Generate your own signing key pair (`python -m agentops.auth.keys --private ... --public ...`, or
  `make k8s-keys OVERLAY=production`); mount the private key into the auth service only.
- Replace every default secret (`openssl rand -hex 32`): `POSTGRES_PASSWORD`, `DEMO_DATABASE_PASSWORD`, the four
  service-client secrets, the demo account passwords (or disable the demo accounts in
  `deploy/bootstrap/bootstrap.json`), `GRAFANA_ADMIN_PASSWORD`, and set `SETTINGS_ENCRYPTION_KEY`.
- Restrict `GITHUB_REPOSITORIES`: with `GITHUB_TOKEN` set, the knowledge base imports only those repositories.
- Terminate TLS in front of the dashboard/gateway (the Kubernetes production overlay forces HTTPS on the Ingress).
- Set `TRUSTED_PROXY_NETWORKS` to the networks of your reverse proxy / ingress controller only.
- Keep `REMEDIATION_ALLOWLIST` (agent and MCP server) and the MCP server's Kubernetes Role in sync and as small as
  possible. Point the platform at real services only after reviewing what a restart or scale-out means for them.
- Restrict `LLM_ALLOWED_HOSTS` to your model provider and `WEBHOOK_ALLOWED_PRIVATE_HOSTS` to what you need.
- Use a CNI that enforces network policies, and managed or operator-run datastores with backups.
- Review the audit log (`/audit` in the dashboard) for `agent.settings.update`, `approval.*`, `mcp.tool.call` and
  denied logins.

## Known limitations

- The bundled datastores are single-node and unencrypted in transit inside the cluster network. Kafka and Redis
  have no per-client authentication in the bundled setup: a compromised workload inside the network could publish
  events (for example forged audit entries). Use managed services or operators with SASL/ACLs and Redis ACLs, and
  keep network policies enforced, for production.
- Access tokens stay valid until they expire (15 minutes) after a user is deactivated or demoted; refresh tokens are
  revoked immediately.
- The webhook SSRF check resolves the target before the request; a DNS-rebinding host could still switch addresses
  between check and connection (administrator-configured channels only).
- Heuristic injection detection cannot be complete; the design relies on the agent never holding write
  capabilities, so a missed pattern can mislead an analysis but cannot change a system without a human approval.
- PDF reports use Latin-1 core fonts; characters outside it are replaced (Markdown keeps full Unicode).

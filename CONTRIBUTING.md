# Contributing to AgentOps

Thanks for helping. This guide covers the setup, the checks a change must pass and the conventions the code
base follows.

## Setup

Requirements: [uv](https://docs.astral.sh/uv/) (installs Python 3.12), Node.js 22+, Docker with Compose v2.24+.

```bash
make install          # backend dependencies, all service extras
make fe-install       # dashboard dependencies
make up               # the full stack in Docker (http://localhost:3000)
```

For backend work without Docker for every service: `make up-infra` starts only the datastores, then run the
services you need with `make run-<service>` (see `make help`).

## Checks

Every change must pass, locally and in CI:

```bash
make check            # ruff (lint + format check), mypy --strict, pytest
make test-security    # prompt-injection resistance suite
make coverage         # fails under 85 % line coverage
make fe-check         # dashboard type-check and tests
```

The backend tests need no infrastructure (SQLite, fakeredis, in-memory event bus). Run them against real
PostgreSQL and Redis before changing queries or migrations:

```bash
TEST_DATABASE_URL=postgresql+asyncpg://agentops:agentops@localhost:5432/agentops_test \
TEST_REDIS_URL=redis://localhost:6379/15 make test
```

Kubernetes changes: render with `make k8s-render`, and deploy to kind with `make k8s-up` (see `k8s/README.md`).

## Conventions

- **Service boundaries.** Each service owns its PostgreSQL schema. Services talk through REST with service
  tokens and through versioned Kafka events (`backend/src/agentops/contracts`). Do not read another service's
  tables.
- **Migrations.** `make revision m="..."` autogenerates a migration; review it, then check
  `alembic upgrade head`, `alembic check` and a downgrade on PostgreSQL.
- **Security rules are not optional.** The model never receives a tool that changes state. Anything that acts on
  a running system goes through the MCP server with an approved approval. Text from logs, documents or tools is
  untrusted: render it with `wrap_untrusted`. Secrets are never returned by an API or written to logs and audit
  details. New endpoints declare their permission with `require_permissions`.
- **No fabricated data.** Features show real data from the API or an explicit empty or error state. No
  placeholder buttons or mock values in the UI.
- **Tests.** Add tests with the behaviour, including the failure and permission paths. End-to-end flows have
  in-process tests (`tests/api/test_investigation_e2e.py`, `tests/api/test_detection_e2e.py`).
- **Style.** Ruff and mypy settings are in `backend/pyproject.toml`; the dashboard uses strict TypeScript. Code,
  comments, docs and UI text are in English.

## Pull requests

Keep a pull request to one topic. Describe what changes and why, how you tested it (commands and results), and
anything reviewers should look at closely (migrations, security-relevant code, API changes). Update the docs
(`README.md`, `docs/`, `ARCHITECTURE.md`) when behaviour or configuration changes.

Security problems: see [SECURITY.md](SECURITY.md); please report them privately.

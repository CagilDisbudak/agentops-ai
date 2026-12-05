# syntax=docker/dockerfile:1.7
# One-shot migration job: `alembic upgrade head`. Build context: ./backend
FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim AS runtime
RUN groupadd --system --gid 10001 agentops && useradd --system --uid 10001 --gid agentops --home /app agentops
WORKDIR /app
COPY --from=builder --chown=agentops:agentops /app/.venv /app/.venv
COPY --chown=agentops:agentops alembic.ini ./
COPY --chown=agentops:agentops migrations ./migrations
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER agentops
CMD ["alembic", "upgrade", "head"]

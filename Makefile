# AgentOps developer commands. Run `make help` for the list.
SHELL := /bin/bash
BACKEND := backend
UV := uv --directory $(BACKEND)
COMPOSE := docker compose

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show available targets
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z_-]+:.*##/ {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# --- Backend --------------------------------------------------------------------------------------
.PHONY: install lint format typecheck test test-integration coverage test-security check
install: ## Install backend dependencies with every service extra (uv)
	$(UV) sync --all-extras

lint: ## Lint backend (ruff)
	$(UV) run ruff check src tests
	$(UV) run ruff format --check src tests

format: ## Auto-format backend
	$(UV) run ruff format src tests
	$(UV) run ruff check --fix src tests

typecheck: ## Static type check (mypy --strict)
	$(UV) run mypy

test: ## Run the fast test suite (SQLite, fakeredis, in-memory bus)
	$(UV) run pytest

test-integration: ## Run tests against real PostgreSQL/Redis (set TEST_DATABASE_URL, TEST_REDIS_URL)
	@test -n "$$TEST_DATABASE_URL" || (echo "TEST_DATABASE_URL is required" && exit 1)
	$(UV) run pytest

coverage: ## Run tests with coverage report (fails under 85 %)
	$(UV) run pytest --cov --cov-report=term-missing --cov-report=xml --cov-fail-under=85

test-security: ## Prompt-injection resistance suite
	$(UV) run pytest tests/security -v

check: lint typecheck test ## Lint, type-check and test

# --- Database -------------------------------------------------------------------------------------
.PHONY: migrate revision
migrate: ## Apply migrations (uses DATABASE_URL)
	$(UV) run alembic upgrade head

revision: ## Create a migration: make revision m="message"
	$(UV) run alembic revision --autogenerate -m "$(m)"

# --- Local services without Docker ---------------------------------------------------------------
.PHONY: run-auth run-gateway run-logs run-metrics run-incidents run-agent run-rag run-mcp run-mcp-stdio run-notifications run-demo
run-auth: ## Run the auth service locally on :8001
	$(UV) run python -m agentops.auth

run-gateway: ## Run the API gateway locally on :8000
	$(UV) run python -m agentops.gateway

run-logs: ## Run the log collection service locally on :8002
	$(UV) run python -m agentops.logs

run-metrics: ## Run the metrics collection service locally on :8003
	$(UV) run python -m agentops.metrics

run-incidents: ## Run the incident management service locally on :8004
	$(UV) run python -m agentops.incidents

run-agent: ## Run the AI agent service on :8005 (needs SERVICE_CLIENT_ID/SECRET of the agent-service client)
	$(UV) run python -m agentops.agent

run-rag: ## Run the RAG service on :8006 (needs Qdrant: QDRANT_URL=http://localhost:6333)
	$(UV) run python -m agentops.rag

run-mcp: ## Run the MCP server (Streamable HTTP) on :8007
	$(UV) run python -m agentops.mcp

run-mcp-stdio: ## Run the MCP server over stdio (SERVICE_CLIENT_ID/SECRET of a service client)
	$(UV) run python -m agentops.mcp --stdio

run-notifications: ## Run the notification service on :8008
	$(UV) run python -m agentops.notifications

run-demo: ## Run one demo service: make run-demo role=order port=9002
	DEMO_ROLE=$(role) SERVICE_NAME=$(role)-service PORT=$(port) $(UV) run python -m agentops.demo

# --- Dashboard ------------------------------------------------------------------------------------
.PHONY: fe-install fe-dev fe-check fe-build
fe-install: ## Install dashboard dependencies (npm ci)
	cd frontend && npm ci

fe-dev: ## Dashboard dev server on :5173 (proxies /api and /ws to AGENTOPS_GATEWAY, default :8000)
	cd frontend && npm run dev

fe-check: ## Type-check and test the dashboard
	cd frontend && npm run typecheck && npm test

fe-build: ## Production build of the dashboard into frontend/dist
	cd frontend && npm run build

# --- Docker Compose --------------------------------------------------------------------------------
.PHONY: up up-infra down logs ps clean
up: ## Build and start the full stack
	$(COMPOSE) up --build -d

up-infra: ## Start only infrastructure (Postgres, Redis, Kafka, Qdrant, Prometheus, Grafana)
	$(COMPOSE) up -d postgres redis kafka kafka-init qdrant prometheus grafana

down: ## Stop the stack
	$(COMPOSE) down

logs: ## Follow logs (make logs s=auth-service)
	$(COMPOSE) logs -f $(s)

ps: ## Show service status
	$(COMPOSE) ps

clean: ## Stop the stack and delete volumes
	$(COMPOSE) down -v --remove-orphans

# --- Kubernetes (kind) ------------------------------------------------------------------------------
KIND_CLUSTER ?= agentops
OVERLAY ?= local
.PHONY: k8s-keys k8s-render k8s-up k8s-down
k8s-keys: ## Create the token signing key pair for an overlay (OVERLAY=local|production; kept if present)
	$(UV) run python -m agentops.auth.keys --private ../k8s/$(OVERLAY)/keys/jwt.pem --public ../k8s/$(OVERLAY)/keys/jwt-public.pem

k8s-render: k8s-keys ## Render the Kubernetes manifests (local overlay) to stdout
	kubectl kustomize k8s/local

k8s-up: k8s-keys ## Create a kind cluster, build and load the images, deploy the local overlay
	kind get clusters | grep -qx $(KIND_CLUSTER) || kind create cluster --name $(KIND_CLUSTER)
	$(COMPOSE) build
	docker images --format '{{.Repository}}:{{.Tag}}' | grep '^agentops/.*:local$$' | xargs kind load docker-image --name $(KIND_CLUSTER)
	kubectl --context kind-$(KIND_CLUSTER) apply -k k8s/local
	@echo "Watch: kubectl --context kind-$(KIND_CLUSTER) -n agentops get pods -w   (see k8s/README.md)"

k8s-down: ## Delete the kind cluster
	kind delete cluster --name $(KIND_CLUSTER)

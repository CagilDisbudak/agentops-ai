"""RAG service API tests (FR-RAG-1..8): ingestion, filtered retrieval, grounded answers, GitHub and incidents."""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from qdrant_client import AsyncQdrantClient
from redis.asyncio import Redis

from agentops.common.config import Environment
from agentops.common.db import Database, utcnow
from agentops.common.events import InMemoryEventBus
from agentops.common.http import ServiceClient
from agentops.contracts.events import IncidentCreated, IncidentResolved, IncidentStatus, Severity
from agentops.contracts.topics import INCIDENTS_EVENTS
from agentops.rag.config import RagSettings
from agentops.rag.main import RagContainer, build_container, create_rag_app
from tests.conftest import DATABASE_URL, TEST_JWT_SECRET, SharedDatabase, bearer
from tests.unit.test_rag_processing import make_pdf

INCIDENT_ID = uuid.UUID("7a1d3c52-8f0e-4b8e-9a51-3d2f0c6b9e10")
DOCS = "/api/v1/knowledge/documents"


@dataclass
class FakeGithub:
    files: dict[str, str] = field(
        default_factory=lambda: {
            "README.md": "# Shop\n\nThe shop platform.",
            "docs/oncall.md": "# On-call\n\n## Payment outages\nFail over the payment gateway to the standby region.",
            "docs/diagram.png": "binary",
            "src/notes.md": "# Not documentation",
        }
    )
    requests: list[httpx.Request] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/repos/acme/shop":
            return httpx.Response(200, json={"default_branch": "main"})
        if path == "/repos/acme/shop/git/trees/main":
            tree = [{"path": p, "type": "blob"} for p in self.files] + [{"path": "docs", "type": "tree"}]
            return httpx.Response(200, json={"tree": tree})
        if path.startswith("/repos/acme/shop/contents/"):
            name = path.removeprefix("/repos/acme/shop/contents/")
            content = base64.b64encode(self.files[name].encode()).decode()
            return httpx.Response(200, json={"content": content, "encoding": "base64"})
        return httpx.Response(404, json={"message": "Not Found"})


def fake_incident_service(request: httpx.Request) -> httpx.Response:
    if request.url.path == f"/api/v1/incidents/{INCIDENT_ID}":
        return httpx.Response(
            200,
            json={
                "id": str(INCIDENT_ID),
                "key": "INC-0042",
                "title": "Payment database connection failures",
                "severity": "high",
                "affected_services": ["payment-service"],
                "rule_id": "db_connection_failure",
                "description": "payment-service cannot reach PostgreSQL",
                "created_at": "2026-12-01T10:00:00Z",
                "resolved_at": "2026-12-01T10:20:00Z",
                "resolution_summary": "Recycled the exhausted connection pool by restarting payment-service.",
                "ai_analysis": {
                    "summary": "Connection pool exhausted after a database failover",
                    "primary_hypothesis": {"title": "Stale pool", "description": "Pool kept dead sockets"},
                },
                "suggested_remediation": None,
            },
        )
    if request.url.path == f"/api/v1/incidents/{INCIDENT_ID}/timeline":
        return httpx.Response(
            200, json=[{"occurred_at": "2026-12-01T10:00:00Z", "type": "created", "message": "Incident detected"}]
        )
    return httpx.Response(404, json={"detail": "not found"})


@dataclass
class Env:
    app: FastAPI
    client: httpx.AsyncClient
    bus: InMemoryEventBus
    github: FakeGithub

    @property
    def container(self) -> RagContainer:
        container: RagContainer = self.app.state.container
        return container


def rag_settings(**overrides: Any) -> RagSettings:
    values: dict[str, Any] = {
        "environment": Environment.TEST,
        "database_url": DATABASE_URL,
        "kafka_enabled": False,
        "jwt_secret": SecretStr(TEST_JWT_SECRET),
        "log_json": False,
        "log_level": "WARNING",
        "seed_on_startup": False,
        "chunk_size": 400,
        "chunk_overlap": 40,
        "github_token": SecretStr("gh-token"),
        "github_repositories": "acme/shop,acme/missing",
    }
    values.update(overrides)
    return RagSettings(**values)


@pytest.fixture
def make_env(database: Database, redis: Redis) -> Callable[..., Any]:
    @asynccontextmanager_factory
    async def factory(**overrides: Any) -> AsyncIterator[Env]:
        bus = InMemoryEventBus("rag-service")
        github = FakeGithub()
        incidents = ServiceClient("http://incident-service", transport=httpx.MockTransport(fake_incident_service))

        def build(s: RagSettings) -> RagContainer:
            return build_container(
                s,
                redis=redis,
                bus=bus,
                db=SharedDatabase(database),
                qdrant=AsyncQdrantClient(location=":memory:"),
                incidents=incidents,
                github_http=httpx.AsyncClient(transport=httpx.MockTransport(github)),
            )

        app = create_rag_app(rag_settings(**overrides), container_factory=build)
        async with (
            LifespanManager(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://rag") as client,
        ):
            yield Env(app, client, bus, github)

    return factory


def asynccontextmanager_factory(func: Callable[..., AsyncIterator[Env]]) -> Callable[..., Any]:
    from contextlib import asynccontextmanager

    return asynccontextmanager(func)


@pytest.fixture
async def env(make_env: Callable[..., Any]) -> AsyncIterator[Env]:
    async with make_env() as environment:
        yield environment


@pytest.fixture
def engineer(make_token: Callable[..., str]) -> dict[str, str]:
    return bearer(make_token("engineer"))


@pytest.fixture
def viewer(make_token: Callable[..., str]) -> dict[str, str]:
    return bearer(make_token("viewer"))


async def upload(env: Env, headers: dict[str, str], name: str, content: bytes, **form: str) -> httpx.Response:
    return await env.client.post(DOCS, headers=headers, files={"file": (name, content)}, data=form)


RUNBOOK = b"""# Checkout runbook

## Symptoms
Checkout requests fail with zebra-quartz errors when the basket cache is cold.

## Remediation
Warm the basket cache and restart checkout-service.
"""


class TestSeedAndRetrieval:
    async def test_seeded_runbooks_ground_answers_with_citations(
        self, make_env: Callable[..., Any], viewer: dict[str, str]
    ) -> None:
        async with make_env(seed_on_startup=True) as env:
            page = (await env.client.get(DOCS, headers=viewer)).json()
            assert page["total"] == 7 and all(d["status"] == "indexed" for d in page["items"])

            hits = (
                await env.client.post(
                    "/api/v1/knowledge/search",
                    headers=viewer,
                    json={"query": "database connection refused", "filters": {"source_types": ["runbook"]}},
                )
            ).json()
            assert hits[0]["citation"]["title"].lower().startswith("runbook: database connection")
            assert {h["source_type"] for h in hits} == {"runbook"}

            answer = (
                await env.client.post(
                    "/api/v1/knowledge/ask",
                    headers=viewer,
                    json={"question": "How do I fix database connection failures in payment-service?"},
                )
            ).json()
            assert not answer["insufficient_context"] and answer["citations"] and answer["tokens"] > 0
            assert "[1]" in answer["answer"] or "[2]" in answer["answer"]

        async with make_env(seed_on_startup=True) as env:  # seeding is idempotent across restarts
            assert (await env.client.get(DOCS, headers=viewer)).json()["total"] == 7

    async def test_empty_knowledge_base_reports_insufficient_context(self, env: Env, viewer: dict[str, str]) -> None:
        answer = (
            await env.client.post(
                "/api/v1/knowledge/ask",
                headers=viewer,
                json={"question": "What is the payment gateway failover procedure?"},
            )
        ).json()
        assert answer["insufficient_context"] and answer["citations"] == [] and answer["tokens"] == 0
        assert answer["answer"] == "The knowledge base has no relevant sources for this question."

    async def test_answers_follow_the_requested_language(self, env: Env, viewer: dict[str, str]) -> None:
        question = {"question": "What is the payment gateway failover procedure?", "language": "tr"}
        answer = (await env.client.post("/api/v1/knowledge/ask", headers=viewer, json=question)).json()
        assert answer["answer"] == "Bilgi bankasında bu soru için ilgili bir kaynak yok."
        unsupported = {**question, "language": "xx"}
        assert (await env.client.post("/api/v1/knowledge/ask", headers=viewer, json=unsupported)).status_code == 422


class TestDocumentLifecycle:
    async def test_markdown_upload_filters_update_reindex_delete(self, env: Env, engineer: dict[str, str]) -> None:
        created = await upload(
            env,
            engineer,
            "checkout.md",
            RUNBOOK,
            tags="checkout, cache",
            services="checkout-service",
            source_type="runbook",
        )
        assert created.status_code == 201, created.text
        doc = created.json()
        assert (doc["title"], doc["source_type"], doc["status"], doc["version"]) == (
            "Checkout runbook",
            "runbook",
            "indexed",
            1,
        )
        assert doc["tags"] == ["cache", "checkout"] and doc["services"] == ["checkout-service"]
        assert doc["chunk_count"] >= 2 and doc["created_by"]

        async def search(query: str, **filters: list[str]) -> list[dict[str, Any]]:
            response = await env.client.post(
                "/api/v1/knowledge/search",
                headers=engineer,
                json={"query": query, "filters": filters, "min_score": 0.05},
            )
            assert response.status_code == 200, response.text
            result: list[dict[str, Any]] = response.json()
            return result

        [hit, *_] = await search("zebra-quartz errors checkout", services=["checkout-service"])
        assert hit["citation"]["document_id"] == doc["id"] and hit["citation"]["section"]
        assert await search("zebra-quartz errors checkout", services=["payment-service"]) == []
        assert await search("zebra-quartz errors checkout", source_types=["pdf"]) == []
        assert await search("zebra-quartz errors checkout", tags=["cache"])

        replaced = await env.client.put(
            f"{DOCS}/{doc['id']}",
            headers=engineer,
            files={"file": ("checkout.md", b"# Checkout runbook v2\n\nScale the lynx-orbit workers to recover.")},
        )
        assert replaced.status_code == 200, replaced.text
        assert (replaced.json()["version"], replaced.json()["title"]) == (2, "Checkout runbook v2")
        assert replaced.json()["tags"] == ["cache", "checkout"]  # metadata kept when not re-sent
        assert await search("zebra-quartz basket cache cold") == []
        assert (await search("lynx-orbit workers"))[0]["citation"]["document_id"] == doc["id"]
        assert await env.container.store.count(uuid.UUID(doc["id"])) == replaced.json()["chunk_count"]

        reindexed = await env.client.post(f"{DOCS}/{doc['id']}/reindex", headers=engineer)
        assert reindexed.status_code == 200 and reindexed.json()["status"] == "indexed"

        assert (await env.client.delete(f"{DOCS}/{doc['id']}", headers=engineer)).status_code == 204
        assert (await env.client.get(f"{DOCS}/{doc['id']}", headers=engineer)).status_code == 404
        assert await env.container.store.count(uuid.UUID(doc["id"])) == 0
        assert (await env.client.delete(f"{DOCS}/{doc['id']}", headers=engineer)).status_code == 404

    async def test_pdf_upload_cites_pages(self, env: Env, engineer: dict[str, str]) -> None:
        pdf = make_pdf("Introduction to the platform", "Rotate the vault credentials for payment-service")
        created = await upload(env, engineer, "security.pdf", pdf, services="payment-service")
        assert created.status_code == 201, created.text
        assert (created.json()["source_type"], created.json()["mime_type"]) == ("pdf", "application/pdf")
        hits = (
            await env.client.post(
                "/api/v1/knowledge/search",
                headers=engineer,
                json={"query": "rotate vault credentials", "filters": {"source_types": ["pdf"]}},
            )
        ).json()
        assert hits[0]["citation"]["page"] == 2

        listed = (await env.client.get(DOCS, headers=engineer, params={"source_type": "pdf"})).json()
        assert [d["id"] for d in listed["items"]] == [created.json()["id"]]

    @pytest.mark.parametrize(("name", "content"), [("blob.bin", b"\x00\xff\x00\xfe binary"), ("empty.md", b"  \n")])
    async def test_unreadable_documents_are_rejected(
        self, env: Env, engineer: dict[str, str], name: str, content: bytes
    ) -> None:
        response = await upload(env, engineer, name, content)
        assert response.status_code == 422
        assert response.headers["content-type"].startswith("application/problem+json")
        assert (await env.client.get(DOCS, headers=engineer)).json()["total"] == 0

    async def test_upload_size_limit(self, make_env: Callable[..., Any], engineer: dict[str, str]) -> None:
        async with make_env(max_upload_mb=1) as env:
            response = await upload(env, engineer, "big.md", b"# Big\n" + b"a" * (1024 * 1024))
            assert response.status_code == 422 and "1 MB" in response.json()["detail"]

    async def test_rbac(self, env: Env, viewer: dict[str, str], engineer: dict[str, str]) -> None:
        assert (await env.client.get(DOCS)).status_code == 401
        assert (await upload(env, viewer, "x.md", RUNBOOK)).status_code == 403
        assert (
            await env.client.post("/api/v1/knowledge/github", headers=viewer, json={"repo": "acme/shop"})
        ).status_code == 403
        doc = (await upload(env, engineer, "x.md", RUNBOOK)).json()
        assert (await env.client.delete(f"{DOCS}/{doc['id']}", headers=viewer)).status_code == 403
        assert (await env.client.get(f"{DOCS}/{doc['id']}", headers=viewer)).status_code == 200
        assert (
            await env.client.post("/api/v1/knowledge/search", headers=viewer, json={"query": "checkout"})
        ).status_code == 200


class TestGithubImport:
    async def test_imports_readme_and_docs_markdown_idempotently(self, env: Env, engineer: dict[str, str]) -> None:
        response = await env.client.post("/api/v1/knowledge/github", headers=engineer, json={"repo": "acme/shop"})
        assert response.status_code == 200, response.text
        docs = response.json()
        assert sorted(d["source_uri"] for d in docs) == [
            "https://github.com/acme/shop/blob/main/README.md",
            "https://github.com/acme/shop/blob/main/docs/oncall.md",
        ]
        assert all(d["source_type"] == "github" and "acme/shop" in d["tags"] for d in docs)
        assert env.github.requests[0].headers["authorization"] == "Bearer gh-token"

        again = await env.client.post("/api/v1/knowledge/github", headers=engineer, json={"repo": "acme/shop"})
        assert [d["version"] for d in again.json()] == [1, 1]
        assert (await env.client.get(DOCS, headers=engineer)).json()["total"] == 2

        hits = (
            await env.client.post(
                "/api/v1/knowledge/search",
                headers=engineer,
                json={"query": "payment gateway standby region", "filters": {"source_types": ["github"]}},
            )
        ).json()
        assert hits[0]["citation"]["source_uri"].endswith("docs/oncall.md")

    async def test_upstream_failures_and_validation(self, env: Env, engineer: dict[str, str]) -> None:
        missing = await env.client.post("/api/v1/knowledge/github", headers=engineer, json={"repo": "acme/missing"})
        assert missing.status_code == 502
        for body in (
            {"repo": "../etc"},
            {"repo": "acme/.."},
            {"repo": "acme/shop", "ref": "../../users"},
            {"repo": "acme/shop", "ref": "main//x"},
        ):
            invalid = await env.client.post("/api/v1/knowledge/github", headers=engineer, json=body)
            assert invalid.status_code == 422, body
        assert all(".." not in str(r.url) for r in env.github.requests)

    async def test_token_only_reaches_allowlisted_repositories(self, env: Env, engineer: dict[str, str]) -> None:
        before = len(env.github.requests)
        response = await env.client.post(
            "/api/v1/knowledge/github", headers=engineer, json={"repo": "victim-org/private-repo"}
        )
        assert response.status_code == 403 and "GITHUB_REPOSITORIES" in response.json()["detail"]
        assert len(env.github.requests) == before  # GitHub was never called with the token


class TestIncidentIndexing:
    def event(self, cls: type[IncidentCreated] | type[IncidentResolved], status: IncidentStatus) -> Any:
        now = utcnow()
        return cls(
            incident_id=INCIDENT_ID,
            number=42,
            title="Payment database connection failures",
            severity=Severity.HIGH,
            status=status,
            affected_services=["payment-service"],
            rule_id="db_connection_failure",
            created_at=now,
            resolved_at=now,
        )

    async def test_resolved_incidents_become_searchable_history(self, env: Env, engineer: dict[str, str]) -> None:
        await env.bus.publish(INCIDENTS_EVENTS, self.event(IncidentCreated, IncidentStatus.OPEN))
        assert (await env.client.get(DOCS, headers=engineer)).json()["total"] == 0  # only resolutions are indexed

        envelope = await env.bus.publish(INCIDENTS_EVENTS, self.event(IncidentResolved, IncidentStatus.RESOLVED))
        page = (await env.client.get(DOCS, headers=engineer, params={"source_type": "incident"})).json()
        [doc] = page["items"]
        assert (doc["title"], doc["source_uri"], doc["services"]) == (
            "INC-0042: Payment database connection failures",
            f"incident://{INCIDENT_ID}",
            ["payment-service"],
        )

        # Redelivery of the same event is a no-op (idempotent processing).
        await env.bus.publish_envelope(INCIDENTS_EVENTS, envelope)
        assert (await env.client.get(DOCS, headers=engineer)).json()["total"] == 1

        hits = (
            await env.client.post(
                "/api/v1/knowledge/search",
                headers=engineer,
                json={
                    "query": "connection pool exhausted restart payment-service",
                    "filters": {"source_types": ["incident"]},
                },
            )
        ).json()
        assert hits and hits[0]["citation"]["document_id"] == doc["id"]
        assert not env.bus.envelopes(f"{INCIDENTS_EVENTS}.dlq")


def test_fake_github_rejects_unknown_paths() -> None:
    response = FakeGithub()(httpx.Request("GET", "https://api.github.com/other"))
    assert response.status_code == 404 and json.loads(response.content)["message"] == "Not Found"

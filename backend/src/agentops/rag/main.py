"""RAG service composition root."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from fastapi import FastAPI
from qdrant_client import AsyncQdrantClient
from redis.asyncio import Redis

from agentops.common.app import create_app
from agentops.common.db import Database
from agentops.common.events import (
    EventBus,
    EventProcessor,
    InMemoryEventBus,
    KafkaConsumerWorker,
    KafkaEventBus,
    RetryPolicy,
)
from agentops.common.http import ServiceClient, ServiceTokenProvider
from agentops.common.lifecycle import ResourceStack
from agentops.common.logging import get_logger
from agentops.common.redis import DistributedLock, RedisIdempotencyStore, create_redis
from agentops.contracts.topics import INCIDENTS_EVENTS
from agentops.llm.base import LLMProvider
from agentops.llm.config import build_provider
from agentops.llm.providers import MockProvider
from agentops.rag import models  # noqa: F401 - register ORM models
from agentops.rag.api import router
from agentops.rag.config import RagSettings, get_settings
from agentops.rag.indexers import IncidentIndexer, load_seed_documents
from agentops.rag.processing import Embedder, HashEmbedder, OpenAICompatibleEmbedder
from agentops.rag.reasoning import extractive_answer
from agentops.rag.service import KnowledgeService
from agentops.rag.store import VectorStore

logger = get_logger(__name__)


@dataclass
class RagContainer:
    settings: RagSettings
    db: Database
    redis: Redis
    bus: EventBus
    store: VectorStore
    embedder: Embedder
    llm: LLMProvider
    knowledge: KnowledgeService
    incidents: ServiceClient | None


def build_embedder(settings: RagSettings) -> Embedder:
    if settings.embedding_provider == "hash":
        return HashEmbedder(settings.embedding_dimensions)
    return OpenAICompatibleEmbedder(
        base_url=settings.embedding_base_url,
        model=settings.embedding_model,
        api_key=settings.embedding_api_key,
        dimensions=settings.embedding_dimensions,
    )


def build_llm(settings: RagSettings) -> LLMProvider:
    provider = build_provider(settings)
    if isinstance(provider, MockProvider):
        provider.register("rag_answer", extractive_answer)
    return provider


def build_container(
    settings: RagSettings,
    *,
    redis: Redis | None = None,
    bus: EventBus | None = None,
    db: Database | None = None,
    qdrant: AsyncQdrantClient | None = None,
    incidents: ServiceClient | None = None,
    github_http: httpx.AsyncClient | None = None,
) -> RagContainer:
    bus = bus or (
        KafkaEventBus(settings.service_name, bootstrap_servers=settings.kafka_bootstrap_servers)
        if settings.kafka_enabled
        else InMemoryEventBus(settings.service_name)
    )
    db = db or Database(
        settings.database_url,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
    )
    embedder = build_embedder(settings)
    client = qdrant or AsyncQdrantClient(
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None,
    )
    store = VectorStore(client, settings.qdrant_collection, embedder.dimensions)
    llm = build_llm(settings)
    if incidents is None and settings.service_client_id and settings.service_client_secret:
        tokens = ServiceTokenProvider(
            auth_url=settings.auth_service_url,
            client_id=settings.service_client_id,
            client_secret=settings.service_client_secret.get_secret_value(),
            scopes=["incidents:read"],
        )
        incidents = ServiceClient(settings.incident_service_url, token_provider=tokens)
    return RagContainer(
        settings=settings,
        db=db,
        redis=redis or create_redis(settings.redis_url),
        bus=bus,
        store=store,
        embedder=embedder,
        llm=llm,
        incidents=incidents,
        knowledge=KnowledgeService(settings=settings, db=db, store=store, embedder=embedder, llm=llm, http=github_http),
    )


def create_rag_app(
    settings: RagSettings | None = None,
    *,
    container_factory: Callable[[RagSettings], RagContainer] = build_container,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = container_factory(settings)
        app.state.container = container
        stack = ResourceStack(grace_seconds=settings.shutdown_grace_seconds)
        stack.push("database", container.db.dispose)
        stack.push("redis", container.redis.aclose)
        stack.push("qdrant", container.store.aclose)
        stack.push("knowledge-http", container.knowledge.aclose)
        if isinstance(container.embedder, OpenAICompatibleEmbedder):
            stack.push("embedder", container.embedder.aclose)
        if container.incidents is not None:
            stack.push("incident-client", container.incidents.aclose)
        app.state.health_checks.update(
            {"database": container.db.ping, "redis": container.redis.ping, "qdrant": container.store.ping}
        )

        await container.store.ensure_collection()
        if settings.seed_on_startup:
            lock = DistributedLock(container.redis, "rag-seed", ttl_ms=120_000)
            async with lock.hold(timeout=120):
                seeded = await load_seed_documents(container.knowledge)
            logger.info("knowledge_seeded", documents=seeded)

        await container.bus.start()
        stack.push("event-bus", container.bus.stop)
        if container.incidents is not None:
            indexer = IncidentIndexer(container.knowledge, container.incidents)
            processor = EventProcessor(
                group_id=settings.incident_consumer_group,
                handler=indexer.handle,
                dlq_publisher=container.bus,
                idempotency=RedisIdempotencyStore(container.redis),
                policy=RetryPolicy(
                    max_retries=settings.kafka_max_retries,
                    base_delay_seconds=settings.kafka_retry_base_delay_seconds,
                    max_delay_seconds=settings.kafka_retry_max_delay_seconds,
                ),
            )
            if settings.kafka_enabled:
                worker = KafkaConsumerWorker(
                    bootstrap_servers=settings.kafka_bootstrap_servers,
                    topics=[INCIDENTS_EVENTS],
                    group_id=settings.incident_consumer_group,
                    processor=processor,
                )
                await worker.start()
                stack.push("incident-consumer", lambda: worker.stop(settings.shutdown_grace_seconds))
            elif isinstance(container.bus, InMemoryEventBus):
                container.bus.subscribe(INCIDENTS_EVENTS, processor.process)
        else:
            logger.warning("incident_indexing_disabled", reason="SERVICE_CLIENT_ID/SECRET not configured")
        if settings.kafka_enabled:
            app.state.health_checks["kafka"] = container.bus.check_ready

        logger.info("service_started", llm=container.llm.name, embedder=container.embedder.name)
        try:
            yield
        finally:
            app.state.shutting_down = True
            await stack.aclose()
            logger.info("service_stopped")

    app = create_app(
        settings,
        title="AgentOps RAG Service",
        description="Knowledge base: ingestion (Markdown, PDF, GitHub, incidents), Qdrant retrieval, grounded Q&A.",
        lifespan=lifespan,
    )
    app.state.service_info = {"dependencies": ["postgres", "redis", "kafka", "qdrant"]}
    app.include_router(router)
    return app

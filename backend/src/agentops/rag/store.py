"""Qdrant vector store adapter."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from qdrant_client import AsyncQdrantClient, models

from agentops.common.errors import DependencyUnavailableError
from agentops.common.logging import get_logger
from agentops.rag.processing import Chunk

logger = get_logger(__name__)

INDEXED_FIELDS = ("document_id", "source_type", "tags", "services")


@dataclass(frozen=True)
class SearchFilters:
    source_types: list[str] = field(default_factory=list)
    services: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    document_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Hit:
    score: float
    document_id: str
    chunk_index: int
    text: str
    title: str
    source_type: str
    section: str | None
    page: int | None
    source_uri: str | None
    services: list[str]
    tags: list[str]


def point_id(document_id: uuid.UUID, chunk_index: int) -> str:
    return str(uuid.uuid5(document_id, f"chunk-{chunk_index}"))


class VectorStore:
    def __init__(self, client: AsyncQdrantClient, collection: str, dimensions: int) -> None:
        self._client = client
        self.collection = collection
        self.dimensions = dimensions

    async def ensure_collection(self) -> None:
        try:
            exists = await self._client.collection_exists(self.collection)
            if not exists:
                await self._client.create_collection(
                    self.collection,
                    vectors_config=models.VectorParams(size=self.dimensions, distance=models.Distance.COSINE),
                )
                for name in INDEXED_FIELDS:
                    await self._client.create_payload_index(
                        self.collection, name, field_schema=models.PayloadSchemaType.KEYWORD
                    )
                logger.info("qdrant_collection_created", collection=self.collection, dimensions=self.dimensions)
                return
            info = await self._client.get_collection(self.collection)
            vectors = info.config.params.vectors
            size = vectors.size if isinstance(vectors, models.VectorParams) else None
            if size is not None and size != self.dimensions:
                raise DependencyUnavailableError(
                    f"Collection {self.collection} has dimension {size}, embedder produces {self.dimensions}; "
                    "use a new collection name or re-create it"
                )
        except DependencyUnavailableError:
            raise
        except Exception as exc:
            raise DependencyUnavailableError(f"Qdrant unavailable: {exc}") from exc

    async def upsert(
        self, document_id: uuid.UUID, chunks: list[Chunk], vectors: list[list[float]], payload: dict[str, Any]
    ) -> None:
        await self.delete_document(document_id)
        points = [
            models.PointStruct(
                id=point_id(document_id, c.index),
                vector=vector,
                payload={
                    **payload,
                    "document_id": str(document_id),
                    "chunk_index": c.index,
                    "text": c.text,
                    "section": c.section,
                    "page": c.page,
                },
            )
            for c, vector in zip(chunks, vectors, strict=True)
        ]
        for start in range(0, len(points), 128):
            await self._client.upsert(self.collection, points=points[start : start + 128], wait=True)

    async def delete_document(self, document_id: uuid.UUID) -> None:
        await self._client.delete(
            self.collection,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[models.FieldCondition(key="document_id", match=models.MatchValue(value=str(document_id)))]
                )
            ),
            wait=True,
        )

    async def count(self, document_id: uuid.UUID | None = None) -> int:
        flt = None
        if document_id is not None:
            flt = models.Filter(
                must=[models.FieldCondition(key="document_id", match=models.MatchValue(value=str(document_id)))]
            )
        result = await self._client.count(self.collection, count_filter=flt, exact=True)
        return int(result.count)

    async def search(
        self, vector: list[float], filters: SearchFilters, *, limit: int, score_threshold: float
    ) -> list[Hit]:
        must: list[models.Condition] = []
        for key, values in (
            ("source_type", filters.source_types),
            ("services", filters.services),
            ("tags", filters.tags),
            ("document_id", filters.document_ids),
        ):
            if values:
                must.append(models.FieldCondition(key=key, match=models.MatchAny(any=list(values))))
        result = await self._client.query_points(
            self.collection,
            query=vector,
            limit=limit,
            with_payload=True,
            score_threshold=score_threshold,
            query_filter=models.Filter(must=must) if must else None,
        )
        hits = []
        for point in result.points:
            p = point.payload or {}
            hits.append(
                Hit(
                    score=float(point.score),
                    document_id=str(p.get("document_id")),
                    chunk_index=int(p.get("chunk_index", 0)),
                    text=str(p.get("text", "")),
                    title=str(p.get("title", "")),
                    source_type=str(p.get("source_type", "")),
                    section=p.get("section"),
                    page=p.get("page"),
                    source_uri=p.get("source_uri"),
                    services=list(p.get("services") or []),
                    tags=list(p.get("tags") or []),
                )
            )
        return hits

    async def ping(self) -> None:
        await self._client.get_collections()

    async def aclose(self) -> None:
        await self._client.close()

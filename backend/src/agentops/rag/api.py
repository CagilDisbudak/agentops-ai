"""HTTP API of the RAG service."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field

from agentops.common.security.principal import Principal, require_permissions
from agentops.common.security.rbac import Permission
from agentops.rag.processing import SourceType
from agentops.rag.service import Citation, KnowledgeService, Upload
from agentops.rag.store import SearchFilters

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])
ReadKnowledge = Depends(require_permissions(Permission.KNOWLEDGE_READ))
WriteKnowledge = Depends(require_permissions(Permission.KNOWLEDGE_WRITE))


def knowledge(request: Request) -> KnowledgeService:
    service: KnowledgeService = request.app.state.container.knowledge
    return service


ServiceDep = Annotated[KnowledgeService, Depends(knowledge)]


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    source_type: str
    source_uri: str | None
    mime_type: str
    size_bytes: int
    tags: list[str]
    services: list[str]
    status: str
    chunk_count: int
    error: str | None
    version: int
    created_by: str | None
    created_at: datetime
    updated_at: datetime
    indexed_at: datetime | None


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    total: int
    limit: int
    offset: int


class Filters(BaseModel):
    source_types: list[SourceType] = Field(default_factory=list)
    services: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)

    def to_filters(self) -> SearchFilters:
        return SearchFilters(source_types=[s.value for s in self.source_types], services=self.services, tags=self.tags)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=50)
    min_score: float | None = Field(default=None, ge=0, le=1)
    filters: Filters = Field(default_factory=Filters)


class SearchHit(BaseModel):
    citation: Citation
    text: str
    source_type: str
    services: list[str]
    tags: list[str]


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    filters: Filters = Field(default_factory=Filters)
    #: Language of the answer (the dashboard sends the user's language). Quotations stay in the source language.
    language: Literal["en", "tr"] = "en"


class AskResponse(BaseModel):
    answer: str
    citations: list[Citation]
    insufficient_context: bool
    tokens: int


class GithubImport(BaseModel):
    repo: str = Field(pattern=r"^[\w.-]+/[\w.-]+$", examples=["owner/repository"])
    ref: str | None = Field(default=None, max_length=200)
    path_prefix: str = Field(default="docs/", max_length=200)


def _csv(value: str | None) -> tuple[str, ...]:
    return tuple(v.strip() for v in (value or "").split(",") if v.strip())


@router.get("/documents", response_model=DocumentPage)
async def list_documents(
    service: ServiceDep,
    source_type: SourceType | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: Principal = ReadKnowledge,
) -> DocumentPage:
    items, total = await service.list_documents(
        source_type=source_type.value if source_type else None, limit=limit, offset=offset
    )
    return DocumentPage(items=[DocumentOut.model_validate(d) for d in items], total=total, limit=limit, offset=offset)


@router.post(
    "/documents",
    response_model=DocumentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and index a Markdown, text or PDF document",
)
async def upload_document(
    service: ServiceDep,
    file: UploadFile = File(...),
    source_type: SourceType | None = Form(None),
    title: str | None = Form(None, max_length=300),
    tags: str | None = Form(None, description="Comma-separated"),
    services: str | None = Form(None, description="Comma-separated service names"),
    actor: Principal = WriteKnowledge,
) -> DocumentOut:
    upload = Upload(
        filename=file.filename or "document",
        content=await file.read(),
        content_type=file.content_type,
        source_type=source_type,
        title=title,
        tags=_csv(tags),
        services=_csv(services),
    )
    return DocumentOut.model_validate(await service.create(upload, actor=actor.display_name))


@router.get("/documents/{document_id}", response_model=DocumentOut)
async def get_document(document_id: uuid.UUID, service: ServiceDep, _: Principal = ReadKnowledge) -> DocumentOut:
    return DocumentOut.model_validate(await service.get(document_id))


@router.put("/documents/{document_id}", response_model=DocumentOut, summary="Replace content and re-index")
async def replace_document(
    document_id: uuid.UUID,
    service: ServiceDep,
    file: UploadFile = File(...),
    title: str | None = Form(None, max_length=300),
    tags: str | None = Form(None),
    services: str | None = Form(None),
    actor: Principal = WriteKnowledge,
) -> DocumentOut:
    upload = Upload(
        filename=file.filename or "document",
        content=await file.read(),
        content_type=file.content_type,
        title=title,
        tags=_csv(tags),
        services=_csv(services),
    )
    return DocumentOut.model_validate(await service.update(document_id, upload, actor=actor.display_name))


@router.post("/documents/{document_id}/reindex", response_model=DocumentOut)
async def reindex_document(document_id: uuid.UUID, service: ServiceDep, _: Principal = WriteKnowledge) -> DocumentOut:
    return DocumentOut.model_validate(await service.reindex(document_id))


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: uuid.UUID, service: ServiceDep, _: Principal = WriteKnowledge) -> Response:
    await service.delete(document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/github", response_model=list[DocumentOut], summary="Import README and docs/*.md from GitHub")
async def import_github(
    body: GithubImport, service: ServiceDep, actor: Principal = WriteKnowledge
) -> list[DocumentOut]:
    documents = await service.import_github(
        body.repo, ref=body.ref, path_prefix=body.path_prefix, actor=actor.display_name
    )
    return [DocumentOut.model_validate(d) for d in documents]


@router.post("/search", response_model=list[SearchHit], summary="Similarity search with metadata filters")
async def search(body: SearchRequest, service: ServiceDep, _: Principal = ReadKnowledge) -> list[SearchHit]:
    hits = await service.search(body.query, body.filters.to_filters(), top_k=body.top_k, min_score=body.min_score)
    return [
        SearchHit(
            citation=Citation(
                index=i + 1,
                document_id=h.document_id,
                title=h.title,
                section=h.section,
                page=h.page,
                source_uri=h.source_uri,
                score=round(h.score, 4),
            ),
            text=h.text,
            source_type=h.source_type,
            services=h.services,
            tags=h.tags,
        )
        for i, h in enumerate(hits)
    ]


@router.post("/ask", response_model=AskResponse, summary="Grounded answer with citations")
async def ask(body: AskRequest, service: ServiceDep, _: Principal = ReadKnowledge) -> AskResponse:
    result = await service.ask(body.question, body.filters.to_filters(), top_k=body.top_k, language=body.language)
    return AskResponse(
        answer=result.answer,
        citations=result.citations,
        insufficient_context=result.insufficient_context,
        tokens=result.usage.total_tokens,
    )

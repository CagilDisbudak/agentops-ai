"""Knowledge base use cases: document lifecycle, indexing, retrieval with citations, grounded answers."""

from __future__ import annotations

import base64
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from agentops.common.db import Database, utcnow
from agentops.common.errors import DomainValidationError, NotFoundError, PermissionDeniedError, UpstreamError
from agentops.common.github import safe_path, validate_ref, validate_repo
from agentops.common.logging import get_logger
from agentops.llm.base import ChatMessage, LLMProvider, ReasoningContext, TokenUsage
from agentops.llm.guard import SYSTEM_GUARDRAILS, wrap_untrusted
from agentops.llm.languages import write_in
from agentops.rag.config import RagSettings
from agentops.rag.models import Document, DocumentBlob
from agentops.rag.processing import Embedder, SourceType, chunk, content_hash, extract
from agentops.rag.store import Hit, SearchFilters, VectorStore

logger = get_logger(__name__)

#: Fixed answers in each dashboard language (anything the model writes follows ``write_in``).
NO_SOURCES: dict[str, str] = {
    "en": "The knowledge base has no relevant sources for this question.",
    "tr": "Bilgi bankasında bu soru için ilgili bir kaynak yok.",
}
NOT_ANSWERED: dict[str, str] = {
    "en": "The available sources do not answer this question.",
    "tr": "Mevcut kaynaklar bu soruyu yanıtlamıyor.",
}


@dataclass(frozen=True)
class Upload:
    filename: str
    content: bytes
    content_type: str | None
    source_type: SourceType | None = None
    title: str | None = None
    tags: tuple[str, ...] = ()
    services: tuple[str, ...] = ()
    source_uri: str | None = None


class Citation(BaseModel):
    index: int
    document_id: str
    title: str
    section: str | None = None
    page: int | None = None
    source_uri: str | None = None
    score: float


class GroundedAnswer(BaseModel):
    answer: str = Field(description="Answer using only the numbered sources; cite them as [1], [2].")
    cited_sources: list[int] = Field(default_factory=list, description="Numbers of the sources actually used")
    insufficient_context: bool = Field(default=False, description="True if the sources do not answer the question")


@dataclass
class AskResult:
    answer: str
    citations: list[Citation]
    insufficient_context: bool
    usage: TokenUsage


def _infer_source_type(filename: str, requested: SourceType | None, is_pdf: bool) -> SourceType:
    if requested is not None:
        return requested
    if is_pdf:
        return SourceType.PDF
    return SourceType.MARKDOWN if filename.lower().endswith((".md", ".markdown")) else SourceType.TEXT


class KnowledgeService:
    def __init__(
        self,
        *,
        settings: RagSettings,
        db: Database,
        store: VectorStore,
        embedder: Embedder,
        llm: LLMProvider,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._db = db
        self._store = store
        self._embedder = embedder
        self._llm = llm
        self._owns_http = http is None
        self._http = http or httpx.AsyncClient(timeout=20.0)

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    # -- documents ---------------------------------------------------------------------------------
    async def create(self, upload: Upload, *, actor: str | None) -> Document:
        self._check_size(upload.content)
        extracted = extract(upload.content, upload.filename, upload.content_type)
        source_type = _infer_source_type(upload.filename, upload.source_type, extracted.mime_type == "application/pdf")
        async with self._db.session() as session:
            document = Document(
                title=(upload.title or extracted.title)[:300],
                source_type=source_type.value,
                source_uri=upload.source_uri,
                mime_type=extracted.mime_type,
                size_bytes=len(upload.content),
                content_hash=content_hash(upload.content),
                tags=sorted(set(upload.tags)),
                services=sorted(set(upload.services)),
                status="indexing",
                created_by=actor,
            )
            session.add(document)
            await session.flush()
            session.add(DocumentBlob(document_id=document.id, content=upload.content, extracted_text=extracted.text))
        return await self._index(document.id)

    async def update(self, document_id: uuid.UUID, upload: Upload, *, actor: str | None) -> Document:
        self._check_size(upload.content)
        extracted = extract(upload.content, upload.filename, upload.content_type)
        async with self._db.session() as session:
            document = await session.get(Document, document_id)
            blob = await session.get(DocumentBlob, document_id)
            if document is None or blob is None:
                raise NotFoundError("Document not found")
            document.title = (upload.title or extracted.title)[:300]
            document.mime_type = extracted.mime_type
            document.size_bytes = len(upload.content)
            document.content_hash = content_hash(upload.content)
            if upload.tags:
                document.tags = sorted(set(upload.tags))
            if upload.services:
                document.services = sorted(set(upload.services))
            document.version += 1
            document.status = "indexing"
            blob.content = upload.content
            blob.extracted_text = extracted.text
        logger.info("document_updated", document_id=str(document_id), actor=actor)
        return await self._index(document_id)

    async def reindex(self, document_id: uuid.UUID) -> Document:
        return await self._index(document_id)

    async def delete(self, document_id: uuid.UUID) -> None:
        async with self._db.session() as session:
            document = await session.get(Document, document_id)
            if document is None:
                raise NotFoundError("Document not found")
            await session.delete(document)
        await self._store.delete_document(document_id)

    async def get(self, document_id: uuid.UUID) -> Document:
        async with self._db.session() as session:
            document = await session.get(Document, document_id)
            if document is None:
                raise NotFoundError("Document not found")
            return document

    async def list_documents(self, *, source_type: str | None, limit: int, offset: int) -> tuple[list[Document], int]:
        async with self._db.session() as session:
            conditions = [Document.source_type == source_type] if source_type else []
            total = int(await session.scalar(select(func.count()).select_from(Document).where(*conditions)) or 0)
            rows = await session.execute(
                select(Document).where(*conditions).order_by(Document.created_at.desc()).limit(limit).offset(offset)
            )
            return list(rows.scalars()), total

    async def find_by_source_uri(self, source_uri: str) -> Document | None:
        async with self._db.session() as session:
            row = await session.execute(select(Document).where(Document.source_uri == source_uri))
            return row.scalars().first()

    async def upsert_text(
        self,
        *,
        source_uri: str,
        filename: str,
        text: str,
        source_type: SourceType,
        title: str,
        tags: tuple[str, ...] = (),
        services: tuple[str, ...] = (),
        actor: str | None = None,
    ) -> Document:
        """Create or update a document identified by ``source_uri`` (idempotent for unchanged content)."""
        content = text.encode("utf-8")
        existing = await self.find_by_source_uri(source_uri)
        upload = Upload(
            filename=filename,
            content=content,
            content_type="text/markdown",
            source_type=source_type,
            title=title,
            tags=tags,
            services=services,
            source_uri=source_uri,
        )
        if existing is None:
            return await self.create(upload, actor=actor)
        if existing.content_hash == content_hash(content) and existing.status == "indexed":
            return existing
        return await self.update(existing.id, upload, actor=actor)

    def _check_size(self, content: bytes) -> None:
        limit = self._settings.max_upload_mb * 1024 * 1024
        if len(content) > limit:
            raise DomainValidationError(f"Document exceeds {self._settings.max_upload_mb} MB")

    async def _index(self, document_id: uuid.UUID) -> Document:
        async with self._db.session() as session:
            document = await session.get(Document, document_id)
            blob = await session.get(DocumentBlob, document_id)
            if document is None or blob is None:
                raise NotFoundError("Document not found")
            filename = (
                "document.pdf"
                if document.mime_type == "application/pdf"
                else ("document.md" if document.mime_type == "text/markdown" else "document.txt")
            )
            payload = {
                "title": document.title,
                "source_type": document.source_type,
                "source_uri": document.source_uri,
                "tags": list(document.tags),
                "services": list(document.services),
            }
            content = blob.content
        try:
            extracted = extract(content, filename, document.mime_type)
            chunks = chunk(extracted, size=self._settings.chunk_size, overlap=self._settings.chunk_overlap)
            vectors = await self._embedder.embed([f"{payload['title']}\n{c.section or ''}\n{c.text}" for c in chunks])
            await self._store.upsert(document_id, chunks, vectors, payload)
        except Exception as exc:
            async with self._db.session() as session:
                failed = await session.get(Document, document_id)
                if failed is not None:
                    failed.status, failed.error = "failed", str(exc)[:2000]
            logger.warning("document_index_failed", document_id=str(document_id), error=str(exc))
            raise
        async with self._db.session() as session:
            indexed = await session.get(Document, document_id)
            assert indexed is not None
            indexed.status, indexed.error = "indexed", None
            indexed.chunk_count = len(chunks)
            indexed.indexed_at = utcnow()
        logger.info("document_indexed", document_id=str(document_id), chunks=len(chunks))
        return indexed

    # -- retrieval ---------------------------------------------------------------------------------
    async def search(
        self, query: str, filters: SearchFilters, *, top_k: int | None = None, min_score: float | None = None
    ) -> list[Hit]:
        if not query.strip():
            raise DomainValidationError("Query must not be empty")
        k = top_k or self._settings.default_top_k
        [vector] = await self._embedder.embed([query])
        raw = await self._store.search(
            vector,
            filters,
            limit=k * 3,
            score_threshold=self._settings.min_score if min_score is None else min_score,
        )
        # Diversify: at most two chunks per document, keep score order.
        per_document: dict[str, int] = {}
        hits: list[Hit] = []
        for hit in raw:
            if per_document.get(hit.document_id, 0) >= 2:
                continue
            per_document[hit.document_id] = per_document.get(hit.document_id, 0) + 1
            hits.append(hit)
            if len(hits) == k:
                break
        return hits

    async def ask(
        self, question: str, filters: SearchFilters, *, top_k: int | None = None, language: str = "en"
    ) -> AskResult:
        hits = await self.search(question, filters, top_k=top_k)
        citations = [
            Citation(
                index=i + 1,
                document_id=h.document_id,
                title=h.title,
                section=h.section,
                page=h.page,
                source_uri=h.source_uri,
                score=round(h.score, 4),
            )
            for i, h in enumerate(hits)
        ]
        if not hits:
            return AskResult(NO_SOURCES.get(language, NO_SOURCES["en"]), [], True, TokenUsage())
        blocks = []
        for i, hit in enumerate(hits, start=1):
            block, _ = wrap_untrusted(
                f"source:{i}", f"[{i}] {hit.title} — {hit.section or ''}\n{hit.text}", max_chars=2500
            )
            blocks.append(block)
        messages = [
            ChatMessage(
                "system",
                "You answer operational questions using only the numbered sources. "
                "Cite sources as [n]. If they do not contain the answer, say so. "
                + write_in(language)
                + "\n\n"
                + SYSTEM_GUARDRAILS,
            ),
            ChatMessage("user", f"Question: {question}\n\nSources:\n" + "\n\n".join(blocks)),
        ]
        context = ReasoningContext(
            "rag_answer",
            {
                "question": question,
                "language": language,
                "sources": [
                    {"index": c.index, "title": h.title, "section": h.section, "text": h.text}
                    for c, h in zip(citations, hits, strict=True)
                ],
            },
        )
        result = await self._llm.structured(messages, GroundedAnswer, context=context)
        used = [c for c in citations if c.index in set(result.value.cited_sources)] or citations
        return AskResult(result.value.answer, used, result.value.insufficient_context, result.usage)

    # -- GitHub ------------------------------------------------------------------------------------
    async def import_github(self, repo: str, *, ref: str | None, path_prefix: str, actor: str | None) -> list[Document]:
        validate_repo(repo)
        validate_ref(ref)
        if self._settings.github_token and repo.lower() not in self._settings.github_allowed_repositories:
            raise PermissionDeniedError(
                f"{repo} is not in GITHUB_REPOSITORIES; the configured GitHub token may only import listed repositories"
            )
        headers = {"Accept": "application/vnd.github+json"}
        if self._settings.github_token:
            headers["Authorization"] = f"Bearer {self._settings.github_token.get_secret_value()}"
        api = self._settings.github_api_url.rstrip("/")

        async def get(url: str, **params: Any) -> Any:
            try:
                response = await self._http.get(url, headers=headers, params=params)
            except httpx.HTTPError as exc:
                raise UpstreamError(f"GitHub unreachable: {exc}") from exc
            if response.status_code != 200:
                raise UpstreamError(f"GitHub returned HTTP {response.status_code} for {url}")
            return response.json()

        branch = ref or str((await get(f"{api}/repos/{repo}"))["default_branch"])
        tree = await get(f"{api}/repos/{repo}/git/trees/{quote(branch, safe='')}", recursive="1")
        paths = [
            item["path"]
            for item in tree.get("tree", [])
            if item.get("type") == "blob"
            and item["path"].lower().endswith((".md", ".markdown"))
            and (item["path"].lower() == "readme.md" or item["path"].startswith(path_prefix))
            and safe_path(item["path"])
        ]
        documents = []
        for path in sorted(paths)[: self._settings.github_max_files]:
            blob = await get(f"{api}/repos/{repo}/contents/{quote(path, safe='/')}", ref=branch)
            text = base64.b64decode(blob["content"]).decode("utf-8", errors="replace")
            documents.append(
                await self.upsert_text(
                    source_uri=f"https://github.com/{repo}/blob/{branch}/{path}",
                    filename=path,
                    text=text,
                    source_type=SourceType.GITHUB,
                    title=f"{repo}: {path}",
                    tags=("github", repo),
                    actor=actor,
                )
            )
        return documents

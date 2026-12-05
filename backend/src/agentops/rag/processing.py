"""Ingestion pipeline pieces: text extraction, heading-aware chunking, embeddings."""

from __future__ import annotations

import hashlib
import io
import itertools
import math
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

import httpx
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
from pydantic import SecretStr
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from agentops.common.errors import DependencyUnavailableError, DomainValidationError


class SourceType(StrEnum):
    MARKDOWN = "markdown"
    PDF = "pdf"
    RUNBOOK = "runbook"
    INCIDENT = "incident"
    ARCHITECTURE = "architecture"
    GITHUB = "github"
    TEXT = "text"


# ---------------------------------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------------------------------
@dataclass
class Extracted:
    text: str
    title: str
    mime_type: str
    #: (page_number, text) for paginated formats.
    pages: list[tuple[int, str]] = field(default_factory=list)
    is_markdown: bool = False


_HEADING = re.compile(r"^\s{0,3}#\s+(.+?)\s*#*\s*$", re.M)


def extract(content: bytes, filename: str, content_type: str | None = None) -> Extracted:
    name = filename.lower()
    if name.endswith(".pdf") or content_type == "application/pdf":
        try:
            reader = PdfReader(io.BytesIO(content))
            pages = [(i + 1, (page.extract_text() or "").strip()) for i, page in enumerate(reader.pages)]
        except (PdfReadError, ValueError) as exc:
            raise DomainValidationError(f"Could not read PDF: {exc}") from exc
        text = "\n\n".join(t for _, t in pages if t)
        if not text.strip():
            raise DomainValidationError("PDF contains no extractable text (scanned images are not supported)")
        meta_title = (reader.metadata.title if reader.metadata else None) or ""
        return Extracted(text, meta_title.strip() or _stem(filename), "application/pdf", pages)
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DomainValidationError("Only UTF-8 text, Markdown and PDF documents are supported") from exc
    if not text.strip():
        raise DomainValidationError("Document is empty")
    is_markdown = name.endswith((".md", ".markdown")) or content_type in ("text/markdown", "text/x-markdown")
    heading = _HEADING.search(text) if is_markdown else None
    title = heading.group(1).strip() if heading else _stem(filename)
    return Extracted(text, title, "text/markdown" if is_markdown else "text/plain", is_markdown=is_markdown)


def _stem(filename: str) -> str:
    base = filename.rsplit("/", 1)[-1]
    return (base.rsplit(".", 1)[0] or base).replace("-", " ").replace("_", " ").strip().capitalize() or "Untitled"


def content_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


# ---------------------------------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Chunk:
    index: int
    text: str
    section: str | None = None
    page: int | None = None


def chunk(extracted: Extracted, *, size: int, overlap: int) -> list[Chunk]:
    splitter = RecursiveCharacterTextSplitter(chunk_size=size, chunk_overlap=min(overlap, size // 2))
    pieces: list[tuple[str, str | None, int | None]] = []
    if extracted.pages:
        for page, text in extracted.pages:
            pieces += [(t, None, page) for t in splitter.split_text(text) if t.strip()]
    elif extracted.is_markdown:
        headers = MarkdownHeaderTextSplitter([("#", "h1"), ("##", "h2"), ("###", "h3")], strip_headers=False)
        for section in headers.split_text(extracted.text):
            meta = section.metadata
            heading = " > ".join(str(meta[k]) for k in ("h1", "h2", "h3") if meta.get(k)) or None
            pieces += [(t, heading, None) for t in splitter.split_text(section.page_content) if t.strip()]
    else:
        pieces = [(t, None, None) for t in splitter.split_text(extracted.text) if t.strip()]
    return [Chunk(i, text.strip(), section, page) for i, (text, section, page) in enumerate(pieces)]


# ---------------------------------------------------------------------------------------------------
# Embeddings
# ---------------------------------------------------------------------------------------------------
class Embedder(Protocol):
    name: str
    dimensions: int

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


_TOKEN = re.compile(r"[a-z0-9_]+")
_STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "is",
        "are",
        "was",
        "be",
        "by",
        "at",
        "as",
        "it",
        "this",
        "that",
        "from",
    ]
)


class HashEmbedder:
    """Deterministic lexical embeddings (feature hashing of unigrams and bigrams, L2-normalized).

    No model download, no network: retrieval quality is keyword-level, which is enough for runbooks
    and incident history. Switch to an ``openai_compatible`` embedding model for semantic search.
    """

    name = "hash"

    def __init__(self, dimensions: int = 384) -> None:
        self.dimensions = dimensions

    def _vector(self, text: str) -> list[float]:
        tokens = [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]
        features = tokens + [f"{a}_{b}" for a, b in itertools.pairwise(tokens)]
        vector = [0.0] * self.dimensions
        for feature in features:
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "little") % self.dimensions
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[bucket] += sign * (1.0 + math.log(len(feature)))
        norm = math.sqrt(sum(v * v for v in vector))
        return [v / norm for v in vector] if norm else vector

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]


class OpenAICompatibleEmbedder:
    name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: SecretStr | None,
        dimensions: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.dimensions = dimensions
        self._model = model
        headers = {"Authorization": f"Bearer {api_key.get_secret_value()}"} if api_key else {}
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers=headers, timeout=60.0, transport=transport
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), 64):
            batch = texts[start : start + 64]
            try:
                response = await self._client.post("/embeddings", json={"model": self._model, "input": batch})
            except httpx.HTTPError as exc:
                raise DependencyUnavailableError(f"Embedding provider unreachable: {exc}") from exc
            if response.status_code != 200:
                raise DependencyUnavailableError(f"Embedding provider returned HTTP {response.status_code}")
            data = sorted(response.json()["data"], key=lambda d: d["index"])
            for item in data:
                if len(item["embedding"]) != self.dimensions:
                    raise DependencyUnavailableError(
                        f"Embedding dimension {len(item['embedding'])} != configured {self.dimensions}"
                    )
                vectors.append([float(v) for v in item["embedding"]])
        return vectors

    async def aclose(self) -> None:
        await self._client.aclose()

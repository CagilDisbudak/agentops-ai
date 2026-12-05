from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr

from agentops.llm.config import AIServiceSettings


class RagSettings(AIServiceSettings):
    service_name: str = "rag-service"

    qdrant_url: str = "http://qdrant:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection: str = "agentops_knowledge"

    #: ``hash`` is deterministic and offline (lexical feature hashing); ``openai_compatible`` calls
    #: ``{embedding_base_url}/embeddings`` (OpenAI, Ollama, LM Studio, vLLM, ...).
    embedding_provider: Literal["hash", "openai_compatible"] = "hash"
    embedding_base_url: str = "https://api.openai.com/v1"
    embedding_api_key: SecretStr | None = None
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = Field(default=384, ge=16, le=8192)

    chunk_size: int = Field(default=800, ge=100, le=8000)
    chunk_overlap: int = Field(default=120, ge=0, le=2000)
    max_upload_mb: int = Field(default=10, ge=1, le=100)
    default_top_k: int = Field(default=5, ge=1, le=50)
    min_score: float = Field(default=0.15, ge=0, le=1)

    seed_on_startup: bool = True
    github_api_url: str = "https://api.github.com"
    github_token: SecretStr | None = None
    github_max_files: int = Field(default=25, ge=1, le=200)
    #: Repositories (``owner/name``, comma-separated) that may be imported with GITHUB_TOKEN. Without a token any
    #: public repository can be imported; with one, only these, so the token cannot expose other private repos.
    github_repositories: str = ""

    @property
    def github_allowed_repositories(self) -> frozenset[str]:
        return frozenset(r.strip().lower() for r in self.github_repositories.split(",") if r.strip())

    incident_service_url: str = "http://incident-service:8004"
    incident_consumer_group: str = "rag-service.incidents"


@lru_cache
def get_settings() -> RagSettings:
    return RagSettings()

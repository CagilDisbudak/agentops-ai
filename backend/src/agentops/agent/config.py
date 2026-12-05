from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr

from agentops.contracts.events import Severity
from agentops.llm.config import AIServiceSettings


class AgentSettings(AIServiceSettings):
    service_name: str = "agent-service"

    incident_service_url: str = "http://incident-service:8004"
    #: Streamable HTTP endpoint of the MCP server; every tool the agent uses is discovered there at runtime.
    mcp_server_url: str = "http://mcp-server:8007/api/v1/mcp"

    auto_investigate: bool = True
    auto_investigate_min_severity: Severity = Severity.MEDIUM

    #: Hypothesize/evaluate cycles before accepting the best analysis.
    max_iterations: int = Field(default=3, ge=1, le=10)
    max_tool_calls_per_iteration: int = Field(default=4, ge=0, le=20)
    confidence_threshold: float = Field(default=0.6, ge=0, le=1)
    run_timeout_seconds: float = Field(default=300.0, gt=0)
    tool_timeout_seconds: float = Field(default=20.0, gt=0)
    llm_max_retries: int = Field(default=2, ge=0, le=10)
    max_context_tokens: int = Field(default=12_000, ge=1000, le=500_000)
    evidence_window_minutes: int = Field(default=30, ge=1, le=1440)
    max_concurrent_runs: int = Field(default=2, ge=1, le=50)
    checkpointer: Literal["postgres", "memory"] = "postgres"
    consumer_group: str = "agent-service"
    approvals_consumer_group: str = "agent-service.approvals"

    #: Ask humans to approve proposed actions, wait for the decision, then execute and verify (FR-AGT-7).
    #: When false the run ends after proposing actions and the incident is handed back to humans.
    request_approvals: bool = True
    #: Seconds an approval requested by the agent stays valid; ``None`` uses the incident service default.
    approval_ttl_seconds: int | None = Field(default=None, ge=60, le=24 * 3600)
    #: Verification after a restart / scale: poll the service status until a healthy snapshot taken after the
    #: action appears, or give up.
    verify_timeout_seconds: float = Field(default=180.0, gt=0, le=3600)
    verify_interval_seconds: float = Field(default=10.0, gt=0, le=300)
    #: Languages besides English the AI's analysis, plan and approval texts are translated into after an
    #: investigation (comma-separated; the dashboard shows the user's language when a translation exists).
    #: Empty disables translation.
    output_languages: str = "tr"
    #: Services remediation proposals may target (anything else is rejected).
    remediation_allowlist: str = "user-service,order-service,payment-service,inventory-service"

    #: Secret material (any string, at least 32 characters) from which the key that encrypts API keys stored
    #: from the dashboard is derived. Development falls back to JWT_SECRET; production requires it to store keys.
    settings_encryption_key: SecretStr | None = None
    #: Optional comma-separated host allowlist for provider URLs set from the dashboard (empty: any host except
    #: link-local and cloud metadata addresses).
    llm_allowed_hosts: str = ""

    @property
    def llm_allowed_host_set(self) -> frozenset[str]:
        return frozenset(h.strip().lower() for h in self.llm_allowed_hosts.split(",") if h.strip())

    @property
    def output_language_list(self) -> list[str]:
        """Configured translation languages that the platform knows how to name (unknown codes are ignored)."""
        from agentops.llm.languages import LANGUAGE_NAMES

        codes = [c.strip().lower() for c in self.output_languages.split(",") if c.strip()]
        return [c for c in dict.fromkeys(codes) if c in LANGUAGE_NAMES]

    @property
    def allowlist(self) -> frozenset[str]:
        return frozenset(s.strip() for s in self.remediation_allowlist.split(",") if s.strip())


@lru_cache
def get_settings() -> AgentSettings:
    return AgentSettings()

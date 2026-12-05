"""Production secret policy: refuse well-known development values and obvious placeholders.

Every default in docker-compose.yml, the Kubernetes local overlay and .env.example is public. A service started
with ``ENVIRONMENT=production`` must not accept any of them.
"""

from __future__ import annotations

from urllib.parse import unquote, urlsplit

#: Exact development defaults shipped with the repository (compose, local overlay, bootstrap docs).
KNOWN_DEVELOPMENT_VALUES = frozenset(
    {
        "insecure-development-secret-change-me-0123456789",
        "replace-with-a-long-random-value-of-at-least-32-characters",
        "dev-incident-service-secret",
        "dev-agent-service-secret",
        "dev-rag-service-secret",
        "dev-mcp-server-secret",
        "agentops-demo-dev",
        "Admin!Pass2026",
        "Engineer!Pass2026",
        "Viewer!Pass2026",
        "agentops",
        "change-me",
        "postgres",
        "password",
    }
)
_PLACEHOLDER_MARKERS = ("change-me", "changeme", "replace-with", "insecure-development", "example", "placeholder")


def weak_secret_reason(value: str | None, *, min_length: int = 16) -> str | None:
    """Why ``value`` is unacceptable as a production secret, or ``None`` if it is acceptable."""
    if not value:
        return "is empty"
    if value in KNOWN_DEVELOPMENT_VALUES:
        return "is a public development default"
    lowered = value.lower()
    if lowered.startswith("dev-") or any(marker in lowered for marker in _PLACEHOLDER_MARKERS):
        return "looks like a placeholder"
    if len(value) < min_length:
        return f"is shorter than {min_length} characters"
    return None


def database_password(url: str) -> str | None:
    """The password embedded in a database URL (``None`` for SQLite or URLs without one)."""
    parts = urlsplit(url)
    return unquote(parts.password) if parts.password is not None else None

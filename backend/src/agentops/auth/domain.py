"""Pure domain rules for authentication (no I/O)."""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from agentops.common.errors import DomainValidationError

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(email: str) -> str:
    value = email.strip().lower()
    if not _EMAIL.match(value) or len(value) > 320:
        raise DomainValidationError("Invalid email address")
    return value


def validate_password_strength(password: str, *, min_length: int) -> None:
    """Length plus at least three of four character classes."""
    if len(password) < min_length:
        raise DomainValidationError(f"Password must be at least {min_length} characters long")
    if len(password) > 256:
        raise DomainValidationError("Password is too long")
    classes = sum(bool(re.search(pattern, password)) for pattern in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    if classes < 3:
        raise DomainValidationError("Password must contain at least three of: lowercase, uppercase, digit, symbol")


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    """Refresh tokens are high-entropy random values, so a fast hash (SHA-256) is appropriate."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class LockoutPolicy:
    max_failed_attempts: int
    lockout_seconds: int

    def is_locked(self, locked_until: datetime | None, now: datetime) -> bool:
        return locked_until is not None and locked_until > now

    def register_failure(self, failed_attempts: int, now: datetime) -> tuple[int, datetime | None]:
        """Return the new failure counter and lock expiry (if the threshold is reached)."""
        attempts = failed_attempts + 1
        if attempts >= self.max_failed_attempts:
            return 0, now + timedelta(seconds=self.lockout_seconds)
        return attempts, None

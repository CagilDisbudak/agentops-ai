"""Exponential backoff with full jitter, shared by Kafka consumers and HTTP clients."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")


class NonRetryableError(Exception):
    """Raised by handlers when retrying cannot succeed (bad input, permission, schema errors)."""


def backoff_delay(attempt: int, *, base: float, maximum: float, jitter: bool = True) -> float:
    """Delay before retry ``attempt`` (0-based): ``min(maximum, base * 2**attempt)`` with full jitter."""
    ceiling = float(min(maximum, base * (2.0**attempt)))
    if not jitter:
        return ceiling
    return float(random.uniform(ceiling / 2, ceiling))  # noqa: S311 - not cryptographic


async def retry_async(
    operation: Callable[[], Awaitable[T]],
    *,
    attempts: int,
    base: float,
    maximum: float,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
) -> T:
    """Run ``operation`` up to ``attempts`` times. ``NonRetryableError`` is never retried."""
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    for attempt in range(attempts):
        try:
            return await operation()
        except NonRetryableError:
            raise
        except retry_on as exc:
            if attempt == attempts - 1:
                raise
            delay = backoff_delay(attempt, base=base, maximum=maximum)
            if on_retry:
                on_retry(attempt + 1, exc, delay)
            await sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover

"""Redis primitives: client factory, distributed lock, sliding-window rate limiter, idempotency store."""

from __future__ import annotations

import asyncio
import secrets
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Protocol

from redis.asyncio import Redis
from redis.exceptions import WatchError

from agentops.common.errors import ConflictError


def create_redis(url: str) -> Redis:
    return Redis.from_url(url, decode_responses=True, health_check_interval=30)


# --------------------------------------------------------------------------------------------------
# Distributed lock
# --------------------------------------------------------------------------------------------------
class LockNotAcquiredError(ConflictError):
    title = "Conflict"
    code = "lock_not_acquired"


class DistributedLock:
    """``SET NX PX`` lock with an owner token; release only deletes the key if we still own it."""

    def __init__(self, redis: Redis, name: str, *, ttl_ms: int = 10_000) -> None:
        self._redis = redis
        self.key = f"lock:{name}"
        self._ttl_ms = ttl_ms
        self._token = secrets.token_hex(16)

    async def acquire(self, *, timeout: float = 5.0, poll_interval: float = 0.05) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            if await self._redis.set(self.key, self._token, nx=True, px=self._ttl_ms):
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(poll_interval)

    async def release(self) -> bool:
        async with self._redis.pipeline(transaction=True) as pipe:
            try:
                await pipe.watch(self.key)
                current = await pipe.get(self.key)
                if current != self._token:
                    await pipe.unwatch()  # type: ignore[no-untyped-call]
                    return False
                pipe.multi()  # type: ignore[no-untyped-call]
                pipe.delete(self.key)
                await pipe.execute()
                return True
            except WatchError:
                return False

    @asynccontextmanager
    async def hold(self, *, timeout: float = 5.0) -> AsyncIterator[None]:
        if not await self.acquire(timeout=timeout):
            raise LockNotAcquiredError(f"Could not acquire lock {self.key}")
        try:
            yield
        finally:
            await self.release()


# --------------------------------------------------------------------------------------------------
# Rate limiting
# --------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int


class RateLimiter:
    """Sliding-window log limiter backed by a Redis sorted set (one atomic MULTI per check)."""

    def __init__(self, redis: Redis, *, prefix: str = "ratelimit") -> None:
        self._redis = redis
        self._prefix = prefix

    async def hit(self, key: str, *, limit: int, window_seconds: int) -> RateLimitResult:
        now_ms = int(time.time() * 1000)
        window_ms = window_seconds * 1000
        redis_key = f"{self._prefix}:{key}"
        member = f"{now_ms}-{uuid.uuid4().hex[:8]}"
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zremrangebyscore(redis_key, 0, now_ms - window_ms)
            pipe.zadd(redis_key, {member: now_ms})
            pipe.zcard(redis_key)
            pipe.pexpire(redis_key, window_ms)
            _, _, count, _ = await pipe.execute()
        count = int(count)
        if count <= limit:
            return RateLimitResult(True, limit, max(0, limit - count), 0)
        oldest = await self._redis.zrange(redis_key, 0, 0, withscores=True)
        oldest_ms = int(oldest[0][1]) if oldest else now_ms
        retry_after = max(1, int((oldest_ms + window_ms - now_ms) / 1000) + 1)
        return RateLimitResult(False, limit, 0, retry_after)

    async def reset(self, key: str) -> None:
        await self._redis.delete(f"{self._prefix}:{key}")


# --------------------------------------------------------------------------------------------------
# Idempotency
# --------------------------------------------------------------------------------------------------
class IdempotencyStore(Protocol):
    async def is_processed(self, key: str) -> bool: ...

    async def mark_processed(self, key: str, ttl_seconds: int) -> None: ...


class RedisIdempotencyStore:
    def __init__(self, redis: Redis, *, prefix: str = "processed") -> None:
        self._redis = redis
        self._prefix = prefix

    async def is_processed(self, key: str) -> bool:
        return bool(await self._redis.exists(f"{self._prefix}:{key}"))

    async def mark_processed(self, key: str, ttl_seconds: int) -> None:
        await self._redis.set(f"{self._prefix}:{key}", "1", nx=True, ex=ttl_seconds)


class InMemoryIdempotencyStore:
    """Process-local store for tests and single-instance tooling."""

    def __init__(self) -> None:
        self._keys: set[str] = set()

    async def is_processed(self, key: str) -> bool:
        return key in self._keys

    async def mark_processed(self, key: str, ttl_seconds: int) -> None:
        self._keys.add(key)

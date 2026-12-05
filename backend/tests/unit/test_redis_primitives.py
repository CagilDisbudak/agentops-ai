from __future__ import annotations

import asyncio

import pytest
from redis.asyncio import Redis

from agentops.common.redis import DistributedLock, LockNotAcquiredError, RateLimiter, RedisIdempotencyStore


async def test_rate_limiter_allows_up_to_limit_then_blocks(redis: Redis) -> None:
    limiter = RateLimiter(redis)
    results = [await limiter.hit("k", limit=3, window_seconds=60) for _ in range(4)]
    assert [r.allowed for r in results] == [True, True, True, False]
    assert results[0].remaining == 2
    assert results[3].retry_after >= 1


async def test_rate_limiter_keys_are_independent_and_resettable(redis: Redis) -> None:
    limiter = RateLimiter(redis)
    await limiter.hit("a", limit=1, window_seconds=60)
    assert not (await limiter.hit("a", limit=1, window_seconds=60)).allowed
    assert (await limiter.hit("b", limit=1, window_seconds=60)).allowed
    await limiter.reset("a")
    assert (await limiter.hit("a", limit=1, window_seconds=60)).allowed


async def test_lock_is_exclusive_and_released_only_by_owner(redis: Redis) -> None:
    first = DistributedLock(redis, "resource", ttl_ms=5_000)
    second = DistributedLock(redis, "resource", ttl_ms=5_000)
    assert await first.acquire(timeout=0.1)
    assert not await second.acquire(timeout=0.1)
    assert not await second.release()  # not the owner
    assert await first.release()
    assert await second.acquire(timeout=0.1)
    await second.release()


async def test_lock_context_manager_raises_when_unavailable(redis: Redis) -> None:
    holder = DistributedLock(redis, "busy")
    await holder.acquire()
    with pytest.raises(LockNotAcquiredError):
        async with DistributedLock(redis, "busy").hold(timeout=0.1):
            pass
    await holder.release()


async def test_lock_serializes_concurrent_critical_sections(redis: Redis) -> None:
    active = 0
    max_active = 0

    async def worker() -> None:
        nonlocal active, max_active
        async with DistributedLock(redis, "counter").hold(timeout=5):
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.01)
            active -= 1

    await asyncio.gather(*(worker() for _ in range(5)))
    assert max_active == 1


async def test_idempotency_store(redis: Redis) -> None:
    store = RedisIdempotencyStore(redis)
    assert not await store.is_processed("g:1")
    await store.mark_processed("g:1", ttl_seconds=60)
    assert await store.is_processed("g:1")
    assert 0 < await redis.ttl("processed:g:1") <= 60

"""Detection engine: turns metric snapshots and log records into signals.

Windowed state lives in Redis, so detection survives restarts and works with several replicas
(each snapshot/log is processed once per consumer group).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from typing import Any, Protocol

from redis.asyncio import Redis

from agentops.common.logging import get_logger
from agentops.contracts.events import LogIngested, MetricsSnapshot
from agentops.incidents.domain import (
    LOG_KINDS,
    METRIC_KINDS,
    EvidenceItem,
    Recovery,
    RuleDefinition,
    RuleKind,
    Signal,
    describe,
    exception_fingerprint,
    fingerprint_for,
    is_db_connection_error,
    metric_breach,
)

logger = get_logger(__name__)

MAX_LOG_EVIDENCE = 20


class RuleProvider(Protocol):
    async def enabled_rules(self) -> list[RuleDefinition]: ...


class DetectionState:
    """Redis primitives for windowed detection state."""

    def __init__(self, redis: Redis, *, prefix: str = "detect") -> None:
        self._redis = redis
        self._prefix = prefix

    def _key(self, *parts: str) -> str:
        return ":".join((self._prefix, *parts))

    async def bump(self, key: str, ttl_seconds: int) -> int:
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(self._key("consec", key))
            pipe.expire(self._key("consec", key), ttl_seconds)
            count, _ = await pipe.execute()
        return int(count)

    async def reset(self, key: str) -> bool:
        """Clear a consecutive counter; True if a breach streak was in progress."""
        removed = await self._redis.delete(self._key("consec", key), self._key("first", key))
        return bool(removed)

    async def first_seen(self, key: str, observed_at: datetime, ttl_seconds: int) -> datetime:
        redis_key = self._key("first", key)
        await self._redis.set(redis_key, observed_at.isoformat(), nx=True, ex=ttl_seconds)
        await self._redis.expire(redis_key, ttl_seconds)
        stored = await self._redis.get(redis_key)
        return datetime.fromisoformat(str(stored)) if stored else observed_at

    async def add_to_window(
        self, key: str, member: dict[str, Any], observed_at: datetime, window_seconds: int
    ) -> list[dict[str, Any]]:
        redis_key = self._key("window", key)
        score = observed_at.timestamp()
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zadd(redis_key, {json.dumps(member, sort_keys=True, default=str): score})
            pipe.zremrangebyscore(redis_key, "-inf", score - window_seconds)
            pipe.expire(redis_key, window_seconds * 2)
            pipe.zrangebyscore(redis_key, score - window_seconds, "+inf")
            *_, members = await pipe.execute()
        return [json.loads(m) for m in members]

    async def clear_window(self, key: str) -> None:
        await self._redis.delete(self._key("window", key))

    async def acquire_cooldown(self, key: str, seconds: int) -> bool:
        return bool(await self._redis.set(self._key("cooldown", key), "1", nx=True, ex=max(1, seconds)))

    async def release_cooldown(self, key: str) -> None:
        await self._redis.delete(self._key("cooldown", key))


class DetectionEngine:
    def __init__(self, state: DetectionState, rules: RuleProvider, *, snapshot_state_ttl_seconds: int = 180) -> None:
        self._state = state
        self._rules = rules
        self._ttl = snapshot_state_ttl_seconds

    async def _rules_of(self, kinds: Iterable[RuleKind]) -> list[RuleDefinition]:
        wanted = set(kinds)
        return [r for r in await self._rules.enabled_rules() if r.kind in wanted]

    async def rearm(self, fingerprint: str) -> None:
        """Let a rule fire again on its next breach (its signal was not turned into an incident)."""
        await self._state.release_cooldown(fingerprint)

    async def on_snapshot(self, snapshot: MetricsSnapshot) -> tuple[list[Signal], list[Recovery]]:
        signals: list[Signal] = []
        recoveries: list[Recovery] = []
        for rule in await self._rules_of(METRIC_KINDS):
            breached, value = metric_breach(rule, snapshot)
            if breached is None:
                continue  # no data: neither a breach nor a recovery
            fingerprint = fingerprint_for(rule, snapshot.service)
            if not breached:
                if await self._state.reset(fingerprint):
                    await self._state.release_cooldown(fingerprint)
                    recoveries.append(Recovery(rule.id, snapshot.service, fingerprint, snapshot.timestamp))
                continue
            first = await self._state.first_seen(fingerprint, snapshot.timestamp, self._ttl)
            streak = await self._state.bump(fingerprint, self._ttl)
            if streak < int(rule.params.get("consecutive", 1)):
                continue
            if not await self._state.acquire_cooldown(fingerprint, rule.cooldown_seconds):
                continue
            title, description = describe(rule, snapshot.service, value)
            evidence = EvidenceItem(
                kind="metric",
                service=snapshot.service,
                observed_at=snapshot.timestamp,
                summary=self._metric_summary(rule, value, streak),
                data={
                    "rule_id": rule.id,
                    "value": value,
                    "threshold": rule.params.get("threshold"),
                    "consecutive": streak,
                    "snapshot": snapshot.model_dump(mode="json"),
                },
            )
            signals.append(
                Signal(
                    rule=rule,
                    service=snapshot.service,
                    fingerprint=fingerprint,
                    title=title,
                    description=description,
                    observed_at=snapshot.timestamp,
                    first_observed_at=first,
                    evidence=(evidence,),
                )
            )
        return signals, recoveries

    @staticmethod
    def _metric_summary(rule: RuleDefinition, value: float | None, streak: int) -> str:
        if rule.kind == RuleKind.SERVICE_DOWN:
            return f"Service unreachable for {streak} consecutive checks"
        unit = {
            RuleKind.ERROR_RATE: "",
            RuleKind.CPU: "%",
            RuleKind.MEMORY: " MB",
            RuleKind.LATENCY: " ms",
            RuleKind.CONSUMER_LAG: " messages",
        }.get(rule.kind, "")
        threshold = rule.params.get("threshold")

        def show(number: object) -> str:
            # The error rate is a share of requests (0.05), shown as a percentage like the measurement itself.
            if not isinstance(number, int | float):
                return "?"
            return f"{number:.1%}" if rule.kind == RuleKind.ERROR_RATE else f"{number:.1f}{unit}"

        return f"{rule.name}: {show(value)} (threshold {show(threshold)}, {streak} consecutive checks)"

    async def on_log(self, log: LogIngested) -> list[Signal]:
        signals: list[Signal] = []
        for rule in await self._rules_of(LOG_KINDS):
            discriminator: str | None = None
            if rule.kind == RuleKind.DB_CONNECTION:
                if not is_db_connection_error(log):
                    continue
            else:
                discriminator = exception_fingerprint(log)
                if discriminator is None:
                    continue
            fingerprint = fingerprint_for(rule, log.service, discriminator)
            member = {
                "id": log.id,
                "timestamp": log.timestamp.isoformat(),
                "level": log.level.value,
                "message": log.message[:500],
                "exception_type": log.exception_type,
                "trace_id": log.trace_id,
            }
            window = int(rule.param("window_seconds"))
            members = await self._state.add_to_window(fingerprint, member, log.timestamp, window)
            if len(members) < int(rule.param("count")):
                continue
            if not await self._state.acquire_cooldown(fingerprint, rule.cooldown_seconds):
                continue
            ordered = sorted(members, key=lambda m: m["timestamp"])
            title, description = describe(
                rule,
                log.service,
                None,
                {"count": len(members), "exception_type": log.exception_type, "message": log.message},
            )
            evidence = tuple(
                EvidenceItem(
                    kind="log",
                    service=log.service,
                    observed_at=datetime.fromisoformat(m["timestamp"]),
                    summary=f"[{m['level']}] {m['message'][:240]}",
                    ref_id=str(m["id"]),
                    data={"rule_id": rule.id, **m},
                )
                for m in ordered[-MAX_LOG_EVIDENCE:]
            )
            signals.append(
                Signal(
                    rule=rule,
                    service=log.service,
                    fingerprint=fingerprint,
                    title=title,
                    description=description,
                    observed_at=log.timestamp,
                    first_observed_at=datetime.fromisoformat(ordered[0]["timestamp"]),
                    evidence=evidence,
                )
            )
        return signals

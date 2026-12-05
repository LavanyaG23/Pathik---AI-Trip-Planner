"""Sliding-window-counter rate limiters: in memory for one process, Redis for several.

Both keep a counter per fixed window and weigh the previous window by how much of it still
overlaps the sliding window. That is two counters per key, with no per-request log, and it stays
within a few percent of an exact sliding window.
"""

import math
import time
from collections.abc import Callable

from redis.asyncio import Redis

from pathik.application.ratelimit import Decision, Policy

Clock = Callable[[], float]


def _decide(policy: Policy, current: int, previous: int, elapsed: float) -> Decision:
    weight = 1.0 - elapsed / policy.window_seconds
    used = previous * weight + current
    remaining = max(0, math.floor(policy.limit - used))
    reset = max(1, math.ceil(policy.window_seconds - elapsed))
    return Decision(used <= policy.limit, policy.limit, remaining, reset)


class MemoryRateLimiter:
    def __init__(self, clock: Clock = time.time, max_keys: int = 50_000) -> None:
        self._clock = clock
        self._max_keys = max_keys
        # key -> (window index, count in that window, count in the one before)
        self._counts: dict[str, tuple[int, int, int]] = {}

    async def hit(self, policy: Policy, key: str) -> Decision:
        now = self._clock()
        index = int(now // policy.window_seconds)
        elapsed = now - index * policy.window_seconds
        stored_index, current, previous = self._counts.get(key, (index, 0, 0))
        if stored_index != index:
            previous = current if stored_index == index - 1 else 0
            current = 0
        current += 1
        decision = _decide(policy, current, previous, elapsed)
        if not decision.allowed:
            current -= 1  # refused requests do not count against the client
        self._counts[key] = (index, current, previous)
        if len(self._counts) > self._max_keys:
            self._evict(index)
        return decision

    def _evict(self, index: int) -> None:
        for key, (stored, _, _) in list(self._counts.items()):
            if stored < index - 1:
                del self._counts[key]

    async def aclose(self) -> None:
        self._counts.clear()


class RedisRateLimiter:
    def __init__(
        self, client: "Redis", prefix: str = "pathik:rl", clock: Clock = time.time
    ) -> None:
        self._redis = client
        self._prefix = prefix
        self._clock = clock

    @classmethod
    def from_url(cls, url: str) -> "RedisRateLimiter":
        return cls(Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5))

    async def hit(self, policy: Policy, key: str) -> Decision:
        now = self._clock()
        index = int(now // policy.window_seconds)
        elapsed = now - index * policy.window_seconds
        current_key = f"{self._prefix}:{key}:{index}"
        previous_key = f"{self._prefix}:{key}:{index - 1}"
        pipe = self._redis.pipeline(transaction=True)
        pipe.incr(current_key)
        pipe.expire(current_key, policy.window_seconds * 2)
        pipe.get(previous_key)
        current, _, previous_raw = await pipe.execute()
        decision = _decide(policy, int(current), int(previous_raw or 0), elapsed)
        if not decision.allowed:
            await self._redis.decr(current_key)
        return decision

    async def aclose(self) -> None:
        await self._redis.aclose()

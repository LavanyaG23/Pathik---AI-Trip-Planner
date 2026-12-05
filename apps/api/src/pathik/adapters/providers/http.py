"""A polite, resilient JSON-over-HTTP client for the public geo services.

It adds what every provider needs and the application should not care about: identification
headers, a minimum gap between requests, retries with backoff, a response cache that also merges
identical in-flight requests, and a circuit breaker so an outage fails fast instead of piling up.
"""

import asyncio
import functools
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import structlog

from pathik.application.ports import ProviderError
from pathik.core.tracing import get_tracer

log = structlog.get_logger()

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]


class TTLCache:
    """A small in-process cache that evicts the least recently used entry when full."""

    def __init__(self, max_entries: int = 2000, clock: Clock = time.monotonic) -> None:
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._max = max_entries
        self._clock = clock

    def get(self, key: str) -> Any | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        expires, value = entry
        if expires < self._clock():
            del self._data[key]
            return None
        self._data.move_to_end(key)
        return value

    def set(self, key: str, value: Any, ttl: float) -> None:
        self._data[key] = (self._clock() + ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self._max:
            self._data.popitem(last=False)


class CircuitBreaker:
    """Opens after consecutive failures; lets one trial request through after a cooldown."""

    def __init__(
        self, threshold: int = 5, cooldown: float = 30.0, clock: Clock = time.monotonic
    ) -> None:
        self._threshold = threshold
        self._cooldown = cooldown
        self._clock = clock
        self._failures = 0
        self._opened_at: float | None = None

    def allow(self) -> bool:
        if self._opened_at is None:
            return True
        if self._clock() - self._opened_at >= self._cooldown:
            # Half-open: one trial goes through; a failure re-opens the breaker immediately.
            self._opened_at = self._clock()
            return True
        return False

    def success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def failure(self) -> None:
        self._failures += 1
        if self._failures >= self._threshold:
            self._opened_at = self._clock()


class ProviderClient:
    def __init__(
        self,
        name: str,
        client: httpx.AsyncClient,
        *,
        min_interval: float = 0.0,
        attempts: int = 3,
        backoff: float = 0.8,
        breaker: CircuitBreaker | None = None,
        cache: TTLCache | None = None,
        sleep: Sleep = asyncio.sleep,
        clock: Clock = time.monotonic,
    ) -> None:
        self.name = name
        self._client = client
        self._min_interval = min_interval
        self._attempts = attempts
        self._backoff = backoff
        self._breaker = breaker or CircuitBreaker(clock=clock)
        self._cache = cache or TTLCache(clock=clock)
        self._sleep = sleep
        self._clock = clock
        self._gate = asyncio.Lock()
        self._last_call = -1e9
        self._inflight: dict[str, asyncio.Task[Any]] = {}

    async def get_json(
        self,
        url: str,
        params: dict[str, str] | None = None,
        *,
        ttl: float = 3600.0,
        headers: dict[str, str] | None = None,
    ) -> Any:
        key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        task = self._inflight.get(key)
        if task is None:
            # One shared fetch per key, so identical concurrent requests cost one call and
            # one caller being cancelled does not cancel the others.
            task = asyncio.ensure_future(self._fetch(url, params, headers))
            self._inflight[key] = task
            task.add_done_callback(functools.partial(self._forget, key))
        value = await asyncio.shield(task)
        self._cache.set(key, value, ttl)
        return value

    def _forget(self, key: str, _task: "asyncio.Task[Any]") -> None:
        self._inflight.pop(key, None)

    async def _wait_turn(self) -> None:
        async with self._gate:
            wait = self._last_call + self._min_interval - self._clock()
            if wait > 0:
                await self._sleep(wait)
            self._last_call = self._clock()

    async def _fetch(
        self, url: str, params: dict[str, str] | None, headers: dict[str, str] | None
    ) -> Any:
        with get_tracer().start_as_current_span(
            f"provider.{self.name}", attributes={"pathik.provider": self.name}
        ):
            return await self._fetch_with_retries(url, params, headers)

    async def _fetch_with_retries(
        self, url: str, params: dict[str, str] | None, headers: dict[str, str] | None
    ) -> Any:
        if not self._breaker.allow():
            raise ProviderError(f"{self.name} is temporarily unavailable")
        last = "unknown error"
        for attempt in range(self._attempts):
            await self._wait_turn()
            retry_after = 0.0
            try:
                response = await self._client.get(url, params=params, headers=headers)
            except httpx.HTTPError as error:
                last = type(error).__name__
            else:
                if response.status_code == 200:
                    try:
                        data = response.json()
                    except ValueError:
                        last = "invalid JSON"
                    else:
                        self._breaker.success()
                        return data
                else:
                    last = f"HTTP {response.status_code}"
                    if response.status_code == 429:
                        retry_after = _retry_after(response)
                    elif response.status_code < 500:
                        # A client error will not get better by retrying.
                        self._breaker.failure()
                        raise ProviderError(f"{self.name}: {last}")
            if attempt < self._attempts - 1:
                await self._sleep(max(retry_after, self._backoff * (attempt + 1)))
        self._breaker.failure()
        log.warning("provider_failed", provider=self.name, reason=last)
        raise ProviderError(f"{self.name}: {last}")


def _retry_after(response: httpx.Response) -> float:
    try:
        return min(float(response.headers.get("retry-after", "0")), 10.0)
    except ValueError:
        return 0.0

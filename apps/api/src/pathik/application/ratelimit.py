"""Rate limiting: the port, the policies and the service the API calls.

The limiter itself (memory or Redis) is an adapter. The service adds what is the same for both:
a switch to turn limiting off, and failing open when the shared store is down, so an outage of
Redis never takes the API down with it.
"""

import math
from dataclasses import dataclass
from typing import Protocol

from pathik.core.logging import get_logger

logger = get_logger("pathik.ratelimit")


@dataclass(frozen=True)
class Policy:
    """At most ``limit`` requests per ``window_seconds`` for one key."""

    name: str
    limit: int
    window_seconds: int


@dataclass(frozen=True)
class Decision:
    allowed: bool
    limit: int
    remaining: int
    # Seconds until the current window rolls over; also the advice given in ``Retry-After``.
    reset_seconds: int

    @property
    def retry_after(self) -> int:
        return max(1, math.ceil(self.reset_seconds))

    def headers(self) -> dict[str, str]:
        return {
            "RateLimit-Limit": str(self.limit),
            "RateLimit-Remaining": str(self.remaining),
            "RateLimit-Reset": str(self.retry_after),
        }


class RateLimiter(Protocol):
    async def hit(self, policy: Policy, key: str) -> Decision:
        """Count one request for ``key`` and say whether it is within the policy."""
        ...

    async def aclose(self) -> None: ...


class RateLimitService:
    def __init__(
        self,
        limiter: RateLimiter,
        *,
        fallback: RateLimiter,
        enabled: bool = True,
    ) -> None:
        self._limiter = limiter
        self._fallback = fallback
        self.enabled = enabled

    async def hit(self, policy: Policy, key: str) -> Decision | None:
        """``None`` when limiting is off. Otherwise the decision for this request."""
        if not self.enabled:
            return None
        try:
            return await self._limiter.hit(policy, f"{policy.name}:{key}")
        except Exception as error:  # the shared store failing must not fail the request
            logger.warning("rate_limiter_unavailable", error=repr(error), policy=policy.name)
            return await self._fallback.hit(policy, f"{policy.name}:{key}")

    async def aclose(self) -> None:
        await self._limiter.aclose()
        await self._fallback.aclose()


def tightest(current: Decision | None, new: Decision | None) -> Decision | None:
    """Of two decisions, the one with less headroom: the one worth telling the client about."""
    if current is None or new is None:
        return current or new
    return new if new.remaining * current.limit < current.remaining * new.limit else current

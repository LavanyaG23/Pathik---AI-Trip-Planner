"""HTTP side of rate limiting: who a request is, the 429 answer, and the coarse per-IP layer.

Two layers. This middleware counts every request by client address, with a stricter budget for
creating guest accounts. Per-user budgets are applied once the user is known (see ``deps``).
"""

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from pathik.api.errors import problem_response
from pathik.application.ratelimit import Decision, Policy, RateLimitService, tightest
from pathik.core.config import Settings
from pathik.core.errors import ApiError

EXEMPT_PATHS = {"/healthz", "/readyz"}


def client_ip(request: Request, trusted_hops: int) -> str:
    """The caller's address. Forwarded headers are believed only for as many proxies as are ours."""
    if trusted_hops > 0:
        hops = [
            h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()
        ]
        if len(hops) >= trusted_hops:
            return hops[-trusted_hops]
    return request.client.host if request.client else "unknown"


def limits_of(request: Request) -> RateLimitService:
    service: RateLimitService = request.app.state.limits
    return service


def too_many(decision: Decision, what: str) -> ApiError:
    return ApiError(
        429,
        "rate_limited",
        "Too Many Requests",
        f"Too many {what}. Try again in {decision.retry_after} seconds.",
        retry_after_seconds=decision.retry_after,
        headers=decision.headers(),
    )


async def enforce(request: Request, policy: Policy, key: str, what: str = "requests") -> None:
    """Count the request against ``policy``; raise 429 when it is over."""
    decision = await limits_of(request).hit(policy, key)
    if decision is None:
        return
    if not decision.allowed:
        raise too_many(decision, what)
    request.state.rate_limit = tightest(getattr(request.state, "rate_limit", None), decision)


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        settings: Settings = request.app.state.settings
        if request.method == "OPTIONS" or request.url.path in EXEMPT_PATHS:
            return await call_next(request)
        ip = client_ip(request, settings.trusted_proxy_hops)
        try:
            await enforce(
                request,
                Policy("ip", settings.rate_limit_ip_per_minute, 60),
                ip,
            )
            if request.method == "POST" and request.url.path == "/v1/auth/guest":
                await enforce(
                    request,
                    Policy("guest-signup", settings.rate_limit_guest_signups_per_hour, 3600),
                    ip,
                    "new guest accounts",
                )
        except ApiError as error:
            return problem_response(
                request,
                status=error.status,
                title=error.title,
                detail=error.detail,
                code=error.code,
                retry_after_seconds=error.retry_after_seconds,
                headers=error.headers,
            )
        response = await call_next(request)
        decision: Decision | None = getattr(request.state, "rate_limit", None)
        if decision is not None:
            for name, value in decision.headers().items():
                response.headers.setdefault(name, value)
        return response

import re
import time
from uuid import uuid4

import structlog
from opentelemetry import trace
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from pathik.core.logging import get_logger

REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,100}\Z")
logger = get_logger("pathik.access")


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Accept a safe ``x-request-id`` or make one, echo it, and bind it to every log line."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("x-request-id", "").strip()
        if not REQUEST_ID_PATTERN.fullmatch(request_id):
            request_id = str(uuid4())
        request.state.request_id = request_id
        trace.get_current_span().set_attribute("pathik.request_id", request_id)
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        started = time.perf_counter()
        response = await call_next(request)
        response.headers["x-request-id"] = request_id
        logger.info(
            "request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return response

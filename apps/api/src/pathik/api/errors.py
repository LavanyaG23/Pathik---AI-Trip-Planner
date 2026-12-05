from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from pathik.application.dto import Problem, ProblemError
from pathik.core.errors import ApiError, FieldError
from pathik.core.logging import get_logger

logger = get_logger("pathik.api")

PROBLEM_JSON = "application/problem+json"
VALIDATE_PATH = "/v1/itineraries/validate"

# Documented on every authenticated router so the OpenAPI schema shows the error shape.
PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": Problem, "description": "Missing or invalid token"},
    404: {"model": Problem, "description": "Not found (or owned by someone else)"},
    422: {"model": Problem, "description": "Validation failed"},
    429: {"model": Problem, "description": "Rate limit reached; see Retry-After"},
}

_STATUS_CODES = {
    404: ("not_found", "Not Found"),
    405: ("method_not_allowed", "Method Not Allowed"),
    413: ("payload_too_large", "Payload Too Large"),
}


def request_id_of(request: Request) -> str:
    return str(getattr(request.state, "request_id", None) or uuid4())


def problem_response(
    request: Request,
    *,
    status: int,
    title: str,
    detail: str,
    code: str,
    errors: list[FieldError] | None = None,
    retry_after_seconds: int | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    problem = Problem(
        title=title,
        status=status,
        detail=detail,
        request_id=request_id_of(request),
        code=code,
        errors=[ProblemError(field=e.field, message=e.message, rule=e.rule) for e in errors]
        if errors
        else None,
        retry_after_seconds=retry_after_seconds,
    )
    merged = dict(headers or {})
    if retry_after_seconds is not None:
        merged["Retry-After"] = str(retry_after_seconds)
    return JSONResponse(
        status_code=status,
        content=problem.model_dump(exclude_none=True),
        media_type=PROBLEM_JSON,
        headers=merged,
    )


def _field_path(location: tuple[Any, ...]) -> str:
    parts = [p for p in location if p not in ("body", "query", "path", "header")]
    path = ""
    for part in parts:
        path += f"[{part}]" if isinstance(part, int) else (f".{part}" if path else str(part))
    return path or "body"


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError) -> JSONResponse:
        return problem_response(
            request,
            status=exc.status,
            title=exc.title,
            detail=exc.detail,
            code=exc.code,
            errors=exc.errors,
            retry_after_seconds=exc.retry_after_seconds,
            headers=exc.headers,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, title = _STATUS_CODES.get(exc.status_code, ("http_error", "HTTP Error"))
        detail = exc.detail if isinstance(exc.detail, str) else title
        return problem_response(
            request, status=exc.status_code, title=title, detail=detail, code=code
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            FieldError(
                field=_field_path(tuple(error["loc"])),
                message=str(error["msg"]).removeprefix("Value error, "),
                rule=str(error["type"]),
            )
            for error in exc.errors()
        ]
        code = "itinerary_invalid" if request.url.path == VALIDATE_PATH else "invalid_request"
        return problem_response(
            request,
            status=422,
            title="Invalid Request",
            detail="The request does not match the required schema.",
            code=code,
            errors=errors,
        )

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.error("unhandled_error", path=request.url.path, error=repr(exc))
        return problem_response(
            request,
            status=500,
            title="Internal Server Error",
            detail="Something went wrong. Quote the request id if you contact support.",
            code="internal_error",
        )

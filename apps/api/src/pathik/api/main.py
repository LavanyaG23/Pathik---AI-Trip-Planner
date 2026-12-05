import re
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import RequestResponseEndpoint

from pathik.domain.itinerary import Itinerary

app = FastAPI(title="Pathik API", version="0.1.0")
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,100}\Z")


class Problem(BaseModel):
    type: str
    title: str
    status: int
    detail: str
    request_id: str


@app.middleware("http")
async def add_request_id(
    request: Request,
    call_next: RequestResponseEndpoint,
) -> Response:
    request_id = request.headers.get("x-request-id", "").strip()
    if not REQUEST_ID_PATTERN.fullmatch(request_id):
        request_id = str(uuid4())
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["x-request-id"] = request_id
    return response


def problem_response(
    request: Request,
    *,
    status: int,
    title: str,
    detail: str,
) -> JSONResponse:
    problem = Problem(
        type="about:blank",
        title=title,
        status=status,
        detail=detail,
        request_id=request.state.request_id,
    )
    return JSONResponse(
        status_code=status,
        content=problem.model_dump(),
        media_type="application/problem+json",
    )


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    title = "Not Found" if exc.status_code == 404 else "HTTP Error"
    detail = exc.detail if isinstance(exc.detail, str) else title
    return problem_response(request, status=exc.status_code, title=title, detail=detail)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, _exc: RequestValidationError) -> JSONResponse:
    return problem_response(
        request,
        status=422,
        title="Invalid Request",
        detail="The request does not match the required schema.",
    )


@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/itineraries/validate")
async def validate_itinerary(itinerary: Itinerary) -> dict[str, str | bool]:
    """Validate an assembled, tool-grounded itinerary before it can be presented."""
    return {"valid": True, "itinerary_id": itinerary.id}

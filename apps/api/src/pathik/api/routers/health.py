from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from pathik.adapters.db.session import Database
from pathik.application.dto import ReadyOut

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def health() -> dict[str, str]:
    """Liveness: the process is up."""
    return {"status": "ok"}


@router.get("/readyz", response_model=ReadyOut, responses={503: {"model": ReadyOut}})
async def ready(request: Request) -> JSONResponse:
    """Readiness: the database answers. Redis joins this check when the API starts using it."""
    database: Database = request.app.state.db
    database_ok = await database.ping()
    body = ReadyOut(
        status="ok" if database_ok else "unavailable",
        checks={"database": "ok" if database_ok else "error"},
    )
    return JSONResponse(status_code=200 if database_ok else 503, content=body.model_dump())

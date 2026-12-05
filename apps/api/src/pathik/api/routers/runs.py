import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse

from pathik.adapters.db.models import RunRow
from pathik.adapters.planning_repositories import RunsRepo
from pathik.api.deps import CurrentUser, MessageLimit, SessionDep
from pathik.api.errors import PROBLEM_RESPONSES
from pathik.application.dto import MessageCreateIn, ResumeIn, RunOut, StartedRunOut
from pathik.application.services.chats import ChatService
from pathik.application.services.idempotency import run_idempotent
from pathik.application.services.runs import TERMINAL, EventBus, RunManager
from pathik.core.errors import not_found

PAUSED_OR_DONE = TERMINAL | {"awaiting_input"}

router = APIRouter(prefix="/v1/chats", responses=PROBLEM_RESPONSES, tags=["runs"])

POLL_SECONDS = 1.0
KEEP_ALIVE_SECONDS = 15.0


def run_out(run: RunRow) -> RunOut:
    return RunOut(
        id=run.id,
        chat_id=run.chat_id,
        status=run.status,  # type: ignore[arg-type]
        started_at=run.started_at,
        finished_at=run.finished_at,
        last_seq=run.last_seq,
        pending_interrupt=run.pending_interrupt,
        error=run.error,
        usage=run.usage or {},
    )


def _manager(request: Request) -> RunManager:
    manager: RunManager = request.app.state.runs
    return manager


@router.post(
    "/{chat_id}/messages",
    response_model=StartedRunOut,
    status_code=202,
    dependencies=[MessageLimit],
)
async def send_message(
    chat_id: str,
    body: MessageCreateIn,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    """Send a user message. The reply is produced by a run; follow it on ``events_url``."""
    manager = _manager(request)

    async def produce() -> tuple[int, dict[str, Any]]:
        started = await manager.start(session, user.id, chat_id, body)
        return 202, started.model_dump(mode="json")

    _, payload, _replayed = await run_idempotent(
        session,
        user_id=user.id,
        route=f"POST /v1/chats/{chat_id}/messages",
        key=idempotency_key,
        payload=body.model_dump(mode="json"),
        produce=produce,
    )
    return payload


async def _require_run(session: SessionDep, user_id: str, chat_id: str, run_id: str) -> RunRow:
    await ChatService(session).require(user_id, chat_id)
    run = await RunsRepo(session).get(chat_id, run_id)
    if run is None:
        raise not_found("run_not_found")
    return run


@router.get("/{chat_id}/runs/{run_id}", response_model=RunOut)
async def get_run(chat_id: str, run_id: str, user: CurrentUser, session: SessionDep) -> RunOut:
    return run_out(await _require_run(session, user.id, chat_id, run_id))


@router.post("/{chat_id}/runs/{run_id}/cancel", response_model=RunOut, status_code=202)
async def cancel_run(
    chat_id: str, run_id: str, request: Request, user: CurrentUser, session: SessionDep
) -> RunOut:
    """Stop a run. Idempotent: cancelling a finished run just returns it."""
    await _require_run(session, user.id, chat_id, run_id)
    return run_out(await _manager(request).cancel(session, chat_id, run_id))


@router.post(
    "/{chat_id}/runs/{run_id}/resume",
    response_model=RunOut,
    status_code=202,
    dependencies=[MessageLimit],
)
async def resume_run(
    chat_id: str,
    run_id: str,
    body: ResumeIn,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
) -> RunOut:
    """Answer the question a paused run asked. Reopen the event stream with the last event id."""
    run = await _manager(request).resume(session, user.id, chat_id, run_id, body)
    return run_out(run)


def _frame(seq: int, event_type: str, data: dict[str, Any]) -> str:
    return f"id: {seq}\nevent: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _events(request: Request, run_id: str, after: int) -> AsyncIterator[str]:
    manager = _manager(request)
    bus: EventBus = manager.bus
    waiter = bus.subscribe(run_id)
    idle = 0.0
    last = after
    try:
        while True:
            # Clear before reading: anything published after the read sets the flag again.
            waiter.clear()
            async with manager.database.session_factory() as session:
                repo = RunsRepo(session)
                rows = await repo.events_after(run_id, last)
                run = await repo.by_id(run_id)
            for row in rows:
                yield _frame(row.seq, row.type, row.data)
                last = row.seq
                if row.type == "run.completed" and row.data.get("status") != "awaiting_input":
                    return
            # A paused run has nothing more to say until it is resumed; the client reconnects then.
            if run is None or (run.status in PAUSED_OR_DONE and not rows):
                return
            if await request.is_disconnected():
                return
            try:
                await asyncio.wait_for(waiter.wait(), timeout=POLL_SECONDS)
                idle = 0.0
            except TimeoutError:
                idle += POLL_SECONDS
                if idle >= KEEP_ALIVE_SECONDS:
                    yield ": keep-alive\n\n"
                    idle = 0.0
    finally:
        bus.unsubscribe(run_id, waiter)


@router.get("/{chat_id}/runs/{run_id}/events")
async def run_events(
    chat_id: str,
    run_id: str,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    """Server-Sent Events for a run. Send ``Last-Event-ID`` to resume after a disconnect."""
    await _require_run(session, user.id, chat_id, run_id)
    try:
        after = max(0, int(last_event_id)) if last_event_id else 0
    except ValueError:
        after = 0
    return StreamingResponse(
        _events(request, run_id, after),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


__all__ = ["router"]

"""Runs: executing the conversation graph for a user message, with a replayable event log.

A run is one background task. Everything it does is written to ``run_events`` (the SSE event ids
are the row sequence numbers) in addition to being announced on the in-process ``EventBus``, so a
client that reconnects, or opens the stream late, replays exactly what it missed.

A run can pause at an interrupt (a question for the user). It is then ``awaiting_input``, its state
is checkpointed by LangGraph under ``thread_id = chat_id``, and ``resume`` continues it.
"""

import asyncio
import contextlib
import functools
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import structlog
from langgraph.types import Command
from opentelemetry.trace import Span, Status, StatusCode
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from pathik.adapters.db.models import (
    ArtifactRow,
    ChatRow,
    MessageRow,
    RunEventRow,
    RunRow,
)
from pathik.adapters.db.session import Database
from pathik.adapters.planning_repositories import RunsRepo
from pathik.application.dto import (
    MessageCreateIn,
    ResumeIn,
    StartedRunOut,
)
from pathik.application.graph import GraphDeps, build_graph, fresh_input
from pathik.application.llm import Llm, LlmUsage, bind_usage, unbind_usage
from pathik.application.ports import Providers
from pathik.application.services.chats import ChatService, message_out
from pathik.core.config import Settings
from pathik.core.errors import ApiError, not_found
from pathik.core.ids import new_id, utcnow
from pathik.core.tracing import get_tracer

log = structlog.get_logger()

TERMINAL = frozenset({"completed", "failed", "cancelled"})
LIVE = frozenset({"running", "awaiting_input"})


class EventBus:
    """Wakes streams when a run has new events. The events themselves live in the database."""

    def __init__(self) -> None:
        self._waiters: dict[str, set[asyncio.Event]] = {}

    def subscribe(self, run_id: str) -> asyncio.Event:
        waiter = asyncio.Event()
        self._waiters.setdefault(run_id, set()).add(waiter)
        return waiter

    def unsubscribe(self, run_id: str, waiter: asyncio.Event) -> None:
        waiters = self._waiters.get(run_id)
        if waiters:
            waiters.discard(waiter)
            if not waiters:
                del self._waiters[run_id]

    def notify(self, run_id: str) -> None:
        for waiter in self._waiters.get(run_id, ()):
            waiter.set()


@dataclass(frozen=True)
class _Job:
    run_id: str
    chat_id: str
    user_id: str
    text: str
    action: dict[str, Any] | None
    assistant_message_id: str


@dataclass
class _Outcome:
    text: str = ""
    status: str = "completed"
    artifact_id: str | None = None
    expense_card: dict[str, Any] | None = None
    guide_card: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    pending: dict[str, Any] | None = None


@dataclass
class _Emitter:
    """Appends events to the run's log and keeps the assistant message's steps current."""

    database: Database
    bus: EventBus
    job: _Job
    seq: int
    steps: list[dict[str, str]] = field(default_factory=list)

    async def emit(
        self, event_type: str, data: dict[str, Any], *, steps: list[dict[str, str]] | None = None
    ) -> None:
        self.seq += 1
        now = utcnow()
        async with self.database.session_factory() as session:
            session.add(
                RunEventRow(
                    run_id=self.job.run_id,
                    seq=self.seq,
                    type=event_type,
                    data=data,
                    created_at=now,
                )
            )
            await session.execute(
                update(RunRow)
                .where(RunRow.id == self.job.run_id)
                .values(last_seq=self.seq, heartbeat_at=now)
            )
            if steps is not None:
                await session.execute(
                    update(MessageRow)
                    .where(MessageRow.id == self.job.assistant_message_id)
                    .values(steps=steps)
                )
            await session.commit()
        self.bus.notify(self.job.run_id)

    async def _set(self, step: dict[str, str], status: str) -> None:
        step["status"] = status
        await self.emit(
            "step",
            {"id": step["id"], "label": step["label"], "status": status},
            steps=[dict(s) for s in self.steps],
        )

    async def step(self, step_id: str, label: str) -> None:
        for existing in self.steps:
            if existing["status"] == "running":
                await self._set(existing, "done")
        step = {"id": step_id, "label": label, "status": "running"}
        self.steps.append(step)
        await self._set(step, "running")

    async def finish_steps(self, status: str) -> None:
        for existing in self.steps:
            if existing["status"] == "running":
                await self._set(existing, status)


class RunManager:
    def __init__(
        self,
        database: Database,
        providers: Providers,
        settings: Settings,
        *,
        llm: Llm | None = None,
        checkpointer: Any = None,
        bus: EventBus | None = None,
    ) -> None:
        self.database = database
        self.providers = providers
        self.settings = settings
        self.llm = llm or Llm(None)
        self.bus = bus or EventBus()
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._graph: Any = build_graph(
            GraphDeps(database, providers, self.llm, settings), checkpointer
        )

    # -- starting -----------------------------------------------------------------------------

    async def start(
        self, session: AsyncSession, user_id: str, chat_id: str, body: MessageCreateIn
    ) -> StartedRunOut:
        if len(body.text) > self.settings.max_message_chars:
            raise ApiError(
                413,
                "message_too_long",
                "Message too long",
                f"Messages are limited to {self.settings.max_message_chars} characters.",
            )
        chats = ChatService(session)
        chat = await chats.require(user_id, chat_id)
        runs = RunsRepo(session)

        active = await runs.active_for_chat(chat.id)
        if active is not None:
            if active.status == "awaiting_input":
                # The user moved on instead of answering the question.
                await self._mark_failed(active.id, "cancelled")
            elif active.id in self._tasks or not self._is_stale(active):
                raise ApiError(
                    409,
                    "run_in_progress",
                    "Run in progress",
                    "This chat is still working on your last message.",
                )
            else:
                await self._mark_failed(active.id, "interrupted")

        run_id = new_id("run")
        user_message = await chats.append_message(chat, role="user", text=body.text)
        assistant = await chats.append_message(
            chat, role="assistant", text="", status="streaming", run_id=run_id
        )
        # Messages are ordered by time; make sure the reply never ties with the question.
        assistant.created_at = max(
            assistant.created_at, user_message.created_at + timedelta(microseconds=1)
        )
        now = utcnow()
        runs.add(
            RunRow(
                id=run_id,
                chat_id=chat.id,
                status="running",
                user_message_id=user_message.id,
                assistant_message_id=assistant.id,
                started_at=now,
                finished_at=None,
                heartbeat_at=now,
                last_seq=1,
                error=None,
                pending_interrupt=None,
                usage={},
            )
        )
        # Flush the run first: without a relationship(), SQLAlchemy does not order the inserts.
        await session.flush()
        runs.add_event(
            RunEventRow(
                run_id=run_id,
                seq=1,
                type="run.started",
                data={"run_id": run_id, "assistant_message_id": assistant.id},
                created_at=now,
            )
        )
        await session.commit()

        action = body.action.model_dump(mode="json") if body.action else None
        job = _Job(run_id, chat.id, user_id, body.text, action, assistant.id)
        self._launch(job, resume=None, seq=1, steps=[])
        return StartedRunOut(
            run_id=run_id,
            user_message=message_out(user_message),
            assistant_message_id=assistant.id,
            events_url=f"/v1/chats/{chat.id}/runs/{run_id}/events",
        )

    async def resume(
        self, session: AsyncSession, user_id: str, chat_id: str, run_id: str, body: ResumeIn
    ) -> RunRow:
        """Answer the question a paused run is waiting on, and continue it."""
        await ChatService(session).require(user_id, chat_id)
        run = await RunsRepo(session).get(chat_id, run_id)
        if run is None:
            raise not_found("run_not_found")
        pending = run.pending_interrupt
        if run.status != "awaiting_input" or not pending:
            raise ApiError(
                409, "interrupt_expired", "Nothing to answer", "This run is not waiting for input."
            )
        if body.interrupt_id != pending.get("interrupt_id") or body.type != pending.get("type"):
            raise ApiError(
                409,
                "interrupt_mismatch",
                "Wrong answer",
                "That answer does not match the question this run asked.",
            )
        if pending["type"] == "clarify":
            missing = [
                q["label"]
                for q in pending.get("questions", [])
                if q.get("required") and not str(body.answers.get(q["id"], "")).strip()
            ]
            if missing:
                raise ApiError(
                    422,
                    "invalid_answers",
                    "Invalid answers",
                    f"Please answer: {', '.join(missing)}",
                )
        message = await session.get(MessageRow, run.assistant_message_id)
        steps = [dict(s) for s in (message.steps if message else [])]
        run.status = "running"
        run.pending_interrupt = None
        run.heartbeat_at = utcnow()
        await session.commit()
        job = _Job(run.id, chat_id, user_id, "", None, run.assistant_message_id)
        self._launch(job, resume=body.answers, seq=run.last_seq, steps=steps)
        return run

    def _launch(
        self, job: _Job, *, resume: dict[str, Any] | None, seq: int, steps: list[dict[str, str]]
    ) -> None:
        emitter = _Emitter(self.database, self.bus, job, seq, steps)
        task = asyncio.create_task(self._execute(job, emitter, resume), name=f"run-{job.run_id}")
        self._tasks[job.run_id] = task
        task.add_done_callback(functools.partial(self._forget, job.run_id))

    def _forget(self, run_id: str, _task: "asyncio.Task[None]") -> None:
        self._tasks.pop(run_id, None)

    def _is_stale(self, run: RunRow) -> bool:
        return utcnow() - run.heartbeat_at > timedelta(seconds=self.settings.run_stale_seconds)

    # -- cancelling and recovering --------------------------------------------------------------

    async def cancel(self, session: AsyncSession, chat_id: str, run_id: str) -> RunRow:
        run = await RunsRepo(session).get(chat_id, run_id)
        if run is None:
            raise not_found("run_not_found")
        if run.status not in LIVE:
            return run
        task = self._tasks.get(run_id)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        else:
            await self._mark_failed(run_id, "cancelled")
        await session.refresh(run)
        return run

    async def cancel_chat(self, chat_id: str) -> None:
        """Stop any active run of a chat that is being deleted."""
        async with self.database.session_factory() as session:
            run = await RunsRepo(session).active_for_chat(chat_id)
        if run is None:
            return
        task = self._tasks.get(run.id)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def recover(self) -> int:
        """Fail runs that stopped heartbeating, for example because the process was restarted."""
        count = 0
        async with self.database.session_factory() as session:
            stale = [
                r
                for r in await RunsRepo(session).running()
                if r.status == "running" and self._is_stale(r)
            ]
        for run in stale:
            if run.id not in self._tasks:
                await self._mark_failed(run.id, "interrupted")
                count += 1
        return count

    async def _mark_failed(self, run_id: str, reason: str) -> None:
        """Close a run no task is working on, appending the events a client needs to finish."""
        cancelled = reason == "cancelled"
        status = "cancelled" if cancelled else "failed"
        now = utcnow()
        async with self.database.session_factory() as session:
            run = await RunsRepo(session).by_id(run_id)
            if run is None or run.status not in LIVE:
                return
            seq = run.last_seq
            problem = {
                "title": "Planning interrupted",
                "status": 500,
                "code": "run_interrupted",
                "detail": "Planning stopped before it finished. Please send your request again.",
            }
            if not cancelled:
                seq += 1
                session.add(
                    RunEventRow(
                        run_id=run_id,
                        seq=seq,
                        type="error",
                        data={"problem": problem},
                        created_at=now,
                    )
                )
            seq += 1
            session.add(
                RunEventRow(
                    run_id=run_id,
                    seq=seq,
                    type="run.completed",
                    data={"status": status, "message_id": run.assistant_message_id},
                    created_at=now,
                )
            )
            run.status = status
            run.finished_at = now
            run.last_seq = seq
            run.pending_interrupt = None
            run.error = None if cancelled else problem
            message = await session.get(MessageRow, run.assistant_message_id)
            if message is not None and message.status == "streaming":
                message.status = status
                message.text = message.text or (
                    "Stopped." if cancelled else "Planning was interrupted. Please try again."
                )
            await session.commit()
        self.bus.notify(run_id)

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # -- executing ------------------------------------------------------------------------------

    async def _execute(self, job: _Job, emitter: _Emitter, resume: dict[str, Any] | None) -> None:
        with get_tracer().start_as_current_span(
            "pathik.run",
            attributes={
                "pathik.run_id": job.run_id,
                "pathik.chat_id": job.chat_id,
                "pathik.resumed": resume is not None,
            },
        ) as span:
            usage = LlmUsage()
            try:
                await self._execute_traced(job, emitter, resume, usage, span)
            finally:
                span.set_attribute("pathik.llm_calls", usage.calls)
                span.set_attribute("pathik.llm_input_tokens", usage.input_tokens)
                span.set_attribute("pathik.llm_output_tokens", usage.output_tokens)

    async def _execute_traced(
        self,
        job: _Job,
        emitter: _Emitter,
        resume: dict[str, Any] | None,
        usage: LlmUsage,
        span: Span,
    ) -> None:
        heartbeat = asyncio.create_task(self._heartbeat(job.run_id))
        token = bind_usage(usage)
        outcome = _Outcome()
        try:
            outcome = await self._run_graph(job, emitter, resume)
        except asyncio.CancelledError:
            span.set_attribute("pathik.run_status", "cancelled")
            await self._finish(job, emitter, _Outcome(text="Stopped.", status="cancelled"), usage)
            raise
        except Exception as error:
            log.exception("run_failed", run_id=job.run_id)
            span.record_exception(error)
            span.set_status(Status(StatusCode.ERROR, type(error).__name__))
            outcome = _Outcome(
                text="Something went wrong while planning. Please try again.",
                status="failed",
                error={
                    "title": "Planning failed",
                    "status": 500,
                    "code": "internal_error",
                    "detail": type(error).__name__,
                },
            )
        finally:
            heartbeat.cancel()
            unbind_usage(token)
        span.set_attribute("pathik.run_status", outcome.status)
        await self._finish(job, emitter, outcome, usage)

    async def _heartbeat(self, run_id: str) -> None:
        interval = max(1.0, self.settings.run_stale_seconds / 4)
        while True:
            await asyncio.sleep(interval)
            async with self.database.session_factory() as session:
                await session.execute(
                    update(RunRow).where(RunRow.id == run_id).values(heartbeat_at=utcnow())
                )
                await session.commit()

    async def _run_graph(
        self, job: _Job, emitter: _Emitter, resume: dict[str, Any] | None
    ) -> _Outcome:
        config = {"configurable": {"thread_id": job.chat_id}}
        graph_input: Any = (
            Command(resume=resume)
            if resume is not None
            else fresh_input(
                text=job.text,
                action=job.action,
                user_id=job.user_id,
                chat_id=job.chat_id,
                run_id=job.run_id,
            )
        )
        paused: Any = None
        async for mode, chunk in self._graph.astream(
            graph_input,
            config,
            stream_mode=["custom", "updates"],
        ):
            if mode == "custom":
                await self._forward(job, emitter, chunk)
            elif isinstance(chunk, dict) and "__interrupt__" in chunk:
                paused = chunk["__interrupt__"][0]
        if paused is not None:
            pending = {"interrupt_id": paused.id, **paused.value}
            return _Outcome(status="awaiting_input", pending=pending)
        snapshot = await self._graph.aget_state(config)
        state = snapshot.values
        return _Outcome(
            text=state.get("reply", ""),
            artifact_id=state.get("artifact_id"),
            expense_card=state.get("expense_card"),
            guide_card=state.get("guide_card"),
        )

    async def _forward(self, job: _Job, emitter: _Emitter, chunk: Any) -> None:
        """Turn what a graph node reported into a stored, streamed event."""
        kind, data = chunk["event"], chunk["data"]
        if kind == "step":
            await emitter.step(data["id"], data["label"])
        elif kind == "text":
            await emitter.emit(
                "text.delta", {"message_id": job.assistant_message_id, "delta": data["delta"]}
            )
            if self.settings.stream_delay_seconds:
                await asyncio.sleep(self.settings.stream_delay_seconds)
        else:  # artifact, warning, expense.logged, guide
            await emitter.emit(kind, data)

    async def _finish(
        self, job: _Job, emitter: _Emitter, outcome: _Outcome, usage: LlmUsage
    ) -> None:
        awaiting = outcome.status == "awaiting_input"
        await emitter.finish_steps(
            "failed" if outcome.status in ("failed", "cancelled") else "done"
        )
        now = utcnow()
        if awaiting and outcome.pending:
            kind = outcome.pending["type"]
            payload = {k: v for k, v in outcome.pending.items() if k != "type"}
            await emitter.emit(f"interrupt.{kind}", payload)
        message_status = {
            "completed": "complete",
            "failed": "failed",
            "cancelled": "cancelled",
            "awaiting_input": "streaming",
        }[outcome.status]
        async with self.database.session_factory() as session:
            values: dict[str, Any] = {
                "status": message_status,
                "steps": [dict(s) for s in emitter.steps],
            }
            if not awaiting:
                values.update(
                    text=outcome.text,
                    artifact_id=outcome.artifact_id,
                    expense_card=outcome.expense_card,
                    guide_card=outcome.guide_card,
                )
            await session.execute(
                update(MessageRow).where(MessageRow.id == job.assistant_message_id).values(**values)
            )
            await session.execute(
                update(ChatRow).where(ChatRow.id == job.chat_id).values(updated_at=now)
            )
            if outcome.artifact_id and usage.prompt_versions:
                artifact = await session.get(ArtifactRow, outcome.artifact_id)
                if artifact is not None:
                    artifact.provenance = {
                        **artifact.provenance,
                        "prompt_versions": dict(usage.prompt_versions),
                        "models": {
                            "fast": self.settings.model_fast,
                            "planner": self.settings.model_planner,
                        },
                    }
            await session.commit()
        if outcome.error:
            await emitter.emit("error", {"problem": outcome.error})
        emitter.seq += 1
        async with self.database.session_factory() as session:
            session.add(
                RunEventRow(
                    run_id=job.run_id,
                    seq=emitter.seq,
                    type="run.completed",
                    data={"status": outcome.status, "message_id": job.assistant_message_id},
                    created_at=now,
                )
            )
            await session.execute(
                update(RunRow)
                .where(RunRow.id == job.run_id)
                .values(
                    status=outcome.status,
                    finished_at=None if awaiting else now,
                    last_seq=emitter.seq,
                    error=outcome.error,
                    pending_interrupt=outcome.pending if awaiting else None,
                    usage=usage.as_dict(),
                )
            )
            await session.commit()
        self.bus.notify(job.run_id)

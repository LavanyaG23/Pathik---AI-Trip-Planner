"""Where LangGraph keeps its checkpoints, chosen to match the application database."""

from contextlib import AsyncExitStack
from typing import Any

from sqlalchemy.engine import make_url

from pathik.core.config import Settings


async def open_checkpointer(settings: Settings, stack: AsyncExitStack) -> Any:
    """A checkpoint saver, closed when ``stack`` closes.

    ``memory`` keeps checkpoints in the process (interrupts do not survive a restart), ``sqlite``
    uses a file beside the database, and ``postgres`` uses the same PostgreSQL as the application.
    """
    url = make_url(settings.database_url)
    kind = settings.checkpointer or (
        "postgres"
        if url.get_backend_name() == "postgresql"
        else "memory"
        if url.database in (None, "", ":memory:")
        else "sqlite"
    )
    if kind == "memory":
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver()
    if kind == "sqlite":
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        path = f"{url.database}.checkpoints" if url.database else "checkpoints.db"
        saver_sqlite: Any = await stack.enter_async_context(AsyncSqliteSaver.from_conn_string(path))
        await saver_sqlite.setup()
        return saver_sqlite
    if kind == "postgres":
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        conninfo = url.set(drivername="postgresql").render_as_string(hide_password=False)
        saver: Any = await stack.enter_async_context(AsyncPostgresSaver.from_conn_string(conninfo))
        await saver.setup()
        return saver
    raise ValueError(f"unknown CHECKPOINTER {kind!r}")

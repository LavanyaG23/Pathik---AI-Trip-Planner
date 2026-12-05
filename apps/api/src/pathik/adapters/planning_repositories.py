from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pathik.adapters.db.models import (
    ArtifactRow,
    ChatRow,
    PreferencesRow,
    RunEventRow,
    RunRow,
)
from pathik.adapters.repositories import decode_cursor, encode_cursor


class ArtifactsRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def add(self, row: ArtifactRow) -> None:
        self.session.add(row)

    async def get_for_user(self, user_id: str, artifact_id: str) -> ArtifactRow | None:
        result = await self.session.execute(
            select(ArtifactRow)
            .join(ChatRow, ChatRow.id == ArtifactRow.chat_id)
            .where(ArtifactRow.id == artifact_id, ChatRow.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def has_child(self, artifact_id: str) -> bool:
        result = await self.session.execute(
            select(ArtifactRow.id).where(ArtifactRow.parent_id == artifact_id).limit(1)
        )
        return result.first() is not None

    async def get_in_chat(self, chat_id: str, artifact_id: str) -> ArtifactRow | None:
        result = await self.session.execute(
            select(ArtifactRow).where(ArtifactRow.id == artifact_id, ArtifactRow.chat_id == chat_id)
        )
        return result.scalar_one_or_none()

    async def by_ids(self, artifact_ids: Sequence[str]) -> dict[str, ArtifactRow]:
        if not artifact_ids:
            return {}
        result = await self.session.execute(
            select(ArtifactRow).where(ArtifactRow.id.in_(artifact_ids))
        )
        return {row.id: row for row in result.scalars()}

    async def page(
        self, chat_id: str, *, limit: int, cursor: str | None
    ) -> tuple[list[ArtifactRow], str | None]:
        query = select(ArtifactRow).where(ArtifactRow.chat_id == chat_id)
        decoded = decode_cursor(cursor) if cursor else None
        if decoded:
            stamp, row_id = decoded
            query = query.where(
                (ArtifactRow.created_at < stamp)
                | ((ArtifactRow.created_at == stamp) & (ArtifactRow.id < row_id))
            )
        query = query.order_by(ArtifactRow.created_at.desc(), ArtifactRow.id.desc()).limit(
            limit + 1
        )
        rows = list((await self.session.execute(query)).scalars())
        if len(rows) > limit:
            rows = rows[:limit]
            return rows, encode_cursor(rows[-1].created_at, rows[-1].id)
        return rows, None


class RunsRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def add(self, row: RunRow) -> None:
        self.session.add(row)

    async def get(self, chat_id: str, run_id: str) -> RunRow | None:
        result = await self.session.execute(
            select(RunRow).where(RunRow.id == run_id, RunRow.chat_id == chat_id)
        )
        return result.scalar_one_or_none()

    async def by_id(self, run_id: str) -> RunRow | None:
        return await self.session.get(RunRow, run_id)

    async def active_for_chat(self, chat_id: str) -> RunRow | None:
        result = await self.session.execute(
            select(RunRow).where(
                RunRow.chat_id == chat_id, RunRow.status.in_(("running", "awaiting_input"))
            )
        )
        return result.scalars().first()

    async def running(self) -> list[RunRow]:
        result = await self.session.execute(
            select(RunRow).where(RunRow.status.in_(("running", "awaiting_input")))
        )
        return list(result.scalars())

    async def events_after(self, run_id: str, seq: int, limit: int = 500) -> list[RunEventRow]:
        result = await self.session.execute(
            select(RunEventRow)
            .where(RunEventRow.run_id == run_id, RunEventRow.seq > seq)
            .order_by(RunEventRow.seq)
            .limit(limit)
        )
        return list(result.scalars())

    def add_event(self, row: RunEventRow) -> None:
        self.session.add(row)


class PreferencesRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, user_id: str) -> PreferencesRow | None:
        return await self.session.get(PreferencesRow, user_id)

    def add(self, row: PreferencesRow) -> None:
        self.session.add(row)

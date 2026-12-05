import base64
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from pathik.adapters.db.models import (
    ChatRow,
    DeletionLogRow,
    ExpenseRow,
    IdempotencyRow,
    MessageRow,
    UserRow,
)
from pathik.core.ids import utcnow


@dataclass(frozen=True)
class ChatStats:
    message_count: int
    expense_total_paise: int
    expense_count: int


@dataclass(frozen=True)
class ChatWithStats:
    chat: ChatRow
    stats: ChatStats


def encode_cursor(timestamp: datetime, row_id: str) -> str:
    payload = json.dumps({"t": timestamp.isoformat(), "i": row_id}).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, str] | None:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded))
        return datetime.fromisoformat(data["t"]), str(data["i"])
    except (ValueError, KeyError, TypeError):
        return None


class UsersRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, user_id: str) -> UserRow | None:
        return await self.session.get(UserRow, user_id)

    async def get_by_subject(self, subject: str) -> UserRow | None:
        result = await self.session.execute(
            select(UserRow).where(UserRow.external_subject == subject)
        )
        return result.scalar_one_or_none()

    def add(self, user: UserRow) -> None:
        self.session.add(user)

    async def delete_with_log(self, user_id: str) -> None:
        """Delete the user (children cascade) and keep only an id-and-time deletion record."""
        await self.delete(user_id)
        self.session.add(DeletionLogRow(user_id=user_id, deleted_at=utcnow()))

    async def delete(self, user_id: str) -> None:
        await self.session.execute(delete(UserRow).where(UserRow.id == user_id))

    async def move_chats(self, from_user_id: str, to_user_id: str) -> tuple[int, int]:
        """Hand every chat to another user. Returns (chats moved, expenses moved)."""
        chat_ids = (
            (await self.session.execute(select(ChatRow.id).where(ChatRow.user_id == from_user_id)))
            .scalars()
            .all()
        )
        if not chat_ids:
            return 0, 0
        expense_count = (
            await self.session.execute(
                select(func.count(ExpenseRow.id)).where(ExpenseRow.chat_id.in_(chat_ids))
            )
        ).scalar_one()
        await self.session.execute(
            update(ChatRow).where(ChatRow.user_id == from_user_id).values(user_id=to_user_id)
        )
        return len(chat_ids), int(expense_count)


class ChatsRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def add(self, chat: ChatRow) -> None:
        self.session.add(chat)

    async def get(self, user_id: str, chat_id: str) -> ChatRow | None:
        result = await self.session.execute(
            select(ChatRow).where(ChatRow.id == chat_id, ChatRow.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def delete(self, chat: ChatRow) -> None:
        await self.session.execute(delete(ChatRow).where(ChatRow.id == chat.id))

    async def stats(self, chat_id: str) -> ChatStats:
        messages = (
            await self.session.execute(
                select(func.count(MessageRow.id)).where(MessageRow.chat_id == chat_id)
            )
        ).scalar_one()
        total, count = (
            await self.session.execute(
                select(
                    func.coalesce(func.sum(ExpenseRow.amount_paise), 0),
                    func.count(ExpenseRow.id),
                ).where(ExpenseRow.chat_id == chat_id)
            )
        ).one()
        return ChatStats(int(messages), int(total), int(count))

    async def list_page(
        self, user_id: str, *, query: str | None, limit: int, cursor: str | None
    ) -> tuple[list[ChatWithStats], str | None]:
        messages = (
            select(func.count(MessageRow.id))
            .where(MessageRow.chat_id == ChatRow.id)
            .correlate(ChatRow)
            .scalar_subquery()
        )
        expense_total = (
            select(func.coalesce(func.sum(ExpenseRow.amount_paise), 0))
            .where(ExpenseRow.chat_id == ChatRow.id)
            .correlate(ChatRow)
            .scalar_subquery()
        )
        expense_count = (
            select(func.count(ExpenseRow.id))
            .where(ExpenseRow.chat_id == ChatRow.id)
            .correlate(ChatRow)
            .scalar_subquery()
        )
        stmt = (
            select(ChatRow, messages, expense_total, expense_count)
            .where(ChatRow.user_id == user_id)
            # Chats with nothing in them are not worth listing.
            .where(or_(messages > 0, expense_count > 0))
        )
        if query:
            escaped = query.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            stmt = stmt.where(func.lower(ChatRow.title).like(f"%{escaped}%", escape="\\"))
        decoded = decode_cursor(cursor) if cursor else None
        if decoded:
            updated_at, row_id = decoded
            stmt = stmt.where(
                or_(
                    ChatRow.updated_at < updated_at,
                    and_(ChatRow.updated_at == updated_at, ChatRow.id < row_id),
                )
            )
        stmt = stmt.order_by(ChatRow.updated_at.desc(), ChatRow.id.desc()).limit(limit + 1)
        rows: Sequence[tuple[ChatRow, int, int, int]] = (await self.session.execute(stmt)).all()
        page = [
            ChatWithStats(chat, ChatStats(int(m), int(total), int(count)))
            for chat, m, total, count in rows[:limit]
        ]
        next_cursor = None
        if len(rows) > limit and page:
            last = page[-1].chat
            next_cursor = encode_cursor(last.updated_at, last.id)
        return page, next_cursor


class MessagesRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def add(self, message: MessageRow) -> None:
        self.session.add(message)

    async def count(self, chat_id: str) -> int:
        result = await self.session.execute(
            select(func.count(MessageRow.id)).where(MessageRow.chat_id == chat_id)
        )
        return int(result.scalar_one())

    async def page_before(
        self, chat_id: str, *, limit: int, before: str | None
    ) -> tuple[list[MessageRow], str | None]:
        """The newest ``limit`` messages older than ``before``, returned oldest first."""
        stmt = select(MessageRow).where(MessageRow.chat_id == chat_id)
        decoded = decode_cursor(before) if before else None
        if decoded:
            created_at, row_id = decoded
            stmt = stmt.where(
                or_(
                    MessageRow.created_at < created_at,
                    and_(MessageRow.created_at == created_at, MessageRow.id < row_id),
                )
            )
        stmt = stmt.order_by(MessageRow.created_at.desc(), MessageRow.id.desc()).limit(limit + 1)
        rows = list((await self.session.execute(stmt)).scalars().all())
        has_more = len(rows) > limit
        page = rows[:limit]
        prev_cursor = encode_cursor(page[-1].created_at, page[-1].id) if has_more and page else None
        page.reverse()
        return page, prev_cursor


class ExpensesRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def add_many(self, rows: Sequence[ExpenseRow]) -> None:
        self.session.add_all(rows)

    async def for_chat(self, chat_id: str) -> list[ExpenseRow]:
        result = await self.session.execute(
            select(ExpenseRow)
            .where(ExpenseRow.chat_id == chat_id)
            .order_by(ExpenseRow.created_at, ExpenseRow.id)
        )
        return list(result.scalars().all())

    async def count(self, chat_id: str) -> int:
        result = await self.session.execute(
            select(func.count(ExpenseRow.id)).where(ExpenseRow.chat_id == chat_id)
        )
        return int(result.scalar_one())

    async def get(self, chat_id: str, expense_id: str) -> ExpenseRow | None:
        result = await self.session.execute(
            select(ExpenseRow).where(ExpenseRow.chat_id == chat_id, ExpenseRow.id == expense_id)
        )
        return result.scalar_one_or_none()

    async def delete(self, expense: ExpenseRow) -> None:
        await self.session.execute(delete(ExpenseRow).where(ExpenseRow.id == expense.id))


class IdempotencyRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, user_id: str, route: str, key: str) -> IdempotencyRow | None:
        result = await self.session.execute(
            select(IdempotencyRow).where(
                IdempotencyRow.user_id == user_id,
                IdempotencyRow.route == route,
                IdempotencyRow.key == key,
            )
        )
        return result.scalar_one_or_none()

    def add(self, row: IdempotencyRow) -> None:
        self.session.add(row)

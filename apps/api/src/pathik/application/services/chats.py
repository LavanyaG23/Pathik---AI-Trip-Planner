from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from pathik.adapters.db.models import ArtifactRow, ChatRow, MessageRow
from pathik.adapters.planning_repositories import ArtifactsRepo
from pathik.adapters.repositories import ChatsRepo, ChatStats, ChatWithStats, MessagesRepo
from pathik.application.artifact_views import artifact_summary
from pathik.application.dto import (
    ChatListOut,
    ChatOut,
    ChatState,
    MessageListOut,
    MessageOut,
    StepOut,
)
from pathik.core.errors import not_found
from pathik.core.ids import new_id, utcnow
from pathik.domain.expenses import paise_to_rupees

DEFAULT_TITLE = "New chat"
MAX_AUTO_TITLE = 42


def title_from(text: str) -> str:
    """A chat title from its first message: whitespace collapsed, cut to 42 characters."""
    clean = " ".join(text.split())
    if not clean:
        return DEFAULT_TITLE
    return clean if len(clean) <= MAX_AUTO_TITLE else f"{clean[: MAX_AUTO_TITLE - 1]}…"


def chat_out(chat: ChatRow, stats: ChatStats) -> ChatOut:
    return ChatOut(
        id=chat.id,
        title=chat.title,
        created_at=chat.created_at,
        updated_at=chat.updated_at,
        message_count=stats.message_count,
        state=ChatState(
            active_artifact_id=chat.active_artifact_id,
            budget_inr=None if chat.budget_paise is None else paise_to_rupees(chat.budget_paise),
            expense_total_inr=paise_to_rupees(stats.expense_total_paise),
            expense_count=stats.expense_count,
        ),
    )


def message_out(message: MessageRow, artifacts: dict[str, ArtifactRow] | None = None) -> MessageOut:
    feedback = message.feedback if message.feedback in ("up", "down") else None
    artifact_row = (artifacts or {}).get(message.artifact_id or "")
    return MessageOut(
        id=message.id,
        chat_id=message.chat_id,
        role="assistant" if message.role == "assistant" else "user",
        text=message.text,
        status=message.status,  # type: ignore[arg-type]
        steps=[StepOut.model_validate(step) for step in message.steps or []],
        artifact=artifact_summary(artifact_row).model_dump(mode="json") if artifact_row else None,
        expense_card=message.expense_card,
        guide_card=message.guide_card,
        run_id=message.run_id,
        feedback=feedback,  # type: ignore[arg-type]
        created_at=message.created_at,
    )


class ChatService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.chats = ChatsRepo(session)
        self.messages = MessagesRepo(session)

    async def require(self, user_id: str, chat_id: str) -> ChatRow:
        """The chat, or a 404 whether it is missing or belongs to someone else."""
        chat = await self.chats.get(user_id, chat_id)
        if chat is None:
            raise not_found("chat_not_found")
        return chat

    async def create(self, user_id: str, title: str | None) -> ChatOut:
        now = utcnow()
        chat = ChatRow(
            id=new_id("chat"),
            user_id=user_id,
            title=title or DEFAULT_TITLE,
            active_artifact_id=None,
            budget_paise=None,
            created_at=now,
            updated_at=now,
        )
        self.chats.add(chat)
        await self.session.commit()
        return chat_out(chat, ChatStats(0, 0, 0))

    async def get(self, user_id: str, chat_id: str) -> ChatOut:
        chat = await self.require(user_id, chat_id)
        return chat_out(chat, await self.chats.stats(chat.id))

    async def list_chats(
        self, user_id: str, *, query: str | None, limit: int, cursor: str | None
    ) -> ChatListOut:
        page, next_cursor = await self.chats.list_page(
            user_id, query=query, limit=limit, cursor=cursor
        )
        return ChatListOut(items=[_with_stats(entry) for entry in page], next_cursor=next_cursor)

    async def rename(self, user_id: str, chat_id: str, title: str) -> ChatOut:
        chat = await self.require(user_id, chat_id)
        chat.title = title
        await self.session.commit()
        return chat_out(chat, await self.chats.stats(chat.id))

    async def delete(self, user_id: str, chat_id: str) -> None:
        chat = await self.require(user_id, chat_id)
        await self.chats.delete(chat)
        await self.session.commit()

    async def message_page(
        self, user_id: str, chat_id: str, *, limit: int, before: str | None
    ) -> MessageListOut:
        chat = await self.require(user_id, chat_id)
        rows, prev_cursor = await self.messages.page_before(chat.id, limit=limit, before=before)
        artifacts = await ArtifactsRepo(self.session).by_ids(
            [row.artifact_id for row in rows if row.artifact_id]
        )
        return MessageListOut(
            items=[message_out(row, artifacts) for row in rows], prev_cursor=prev_cursor
        )

    async def append_message(
        self,
        chat: ChatRow,
        *,
        role: str,
        text: str,
        status: str = "complete",
        steps: list[dict[str, Any]] | None = None,
        run_id: str | None = None,
    ) -> MessageRow:
        """Store a message. The first user message names an untitled chat."""
        now = utcnow()
        row = MessageRow(
            id=new_id("msg"),
            chat_id=chat.id,
            role=role,
            text=text,
            status=status,
            steps=steps or [],
            artifact_id=None,
            expense_card=None,
            guide_card=None,
            run_id=run_id,
            feedback=None,
            created_at=now,
        )
        self.messages.add(row)
        if role == "user" and chat.title == DEFAULT_TITLE:
            chat.title = title_from(text)
        chat.updated_at = now
        await self.session.commit()
        return row


def _with_stats(entry: ChatWithStats) -> ChatOut:
    return chat_out(entry.chat, entry.stats)

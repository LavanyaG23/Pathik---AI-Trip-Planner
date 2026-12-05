from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from pathik.api.deps import CurrentUser, SessionDep
from pathik.api.errors import PROBLEM_RESPONSES
from pathik.application.dto import (
    ChatCreateIn,
    ChatListOut,
    ChatOut,
    ChatPatchIn,
    MessageListOut,
)
from pathik.application.services.chats import ChatService

router = APIRouter(prefix="/v1/chats", responses=PROBLEM_RESPONSES, tags=["chats"])


@router.post("", response_model=ChatOut, status_code=201)
async def create_chat(
    user: CurrentUser, session: SessionDep, body: ChatCreateIn | None = None
) -> ChatOut:
    return await ChatService(session).create(user.id, body.title if body else None)


@router.get("", response_model=ChatListOut)
async def list_chats(
    user: CurrentUser,
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=80)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: Annotated[str | None, Query(max_length=300)] = None,
) -> ChatListOut:
    """Chats, newest first. Chats with no messages and no expenses are not listed."""
    return await ChatService(session).list_chats(
        user.id, query=q.strip() if q else None, limit=limit, cursor=cursor
    )


@router.get("/{chat_id}", response_model=ChatOut)
async def get_chat(chat_id: str, user: CurrentUser, session: SessionDep) -> ChatOut:
    return await ChatService(session).get(user.id, chat_id)


@router.patch("/{chat_id}", response_model=ChatOut)
async def rename_chat(
    chat_id: str, body: ChatPatchIn, user: CurrentUser, session: SessionDep
) -> ChatOut:
    return await ChatService(session).rename(user.id, chat_id, body.title)


@router.delete("/{chat_id}", status_code=204)
async def delete_chat(
    chat_id: str, request: Request, user: CurrentUser, session: SessionDep
) -> Response:
    chats = ChatService(session)
    await chats.require(user.id, chat_id)
    # A running plan would otherwise write into a chat that no longer exists.
    await request.app.state.runs.cancel_chat(chat_id)
    await chats.delete(user.id, chat_id)
    return Response(status_code=204)


@router.get("/{chat_id}/messages", response_model=MessageListOut)
async def list_messages(
    chat_id: str,
    user: CurrentUser,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before: Annotated[str | None, Query(max_length=300)] = None,
) -> MessageListOut:
    """The newest messages first page, oldest to newest. Use ``prev_cursor`` for older ones."""
    return await ChatService(session).message_page(user.id, chat_id, limit=limit, before=before)

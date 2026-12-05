from typing import Annotated

from fastapi import APIRouter, Header, Response

from pathik.api.deps import CurrentUser, SessionDep, SettingsDep
from pathik.api.errors import PROBLEM_RESPONSES
from pathik.application.dto import (
    ExpenseCreateIn,
    ExpenseDeleteOut,
    ExpenseListOut,
    ExpensePatchIn,
    ExpensePatchOut,
)
from pathik.application.services.expenses import ExpenseService
from pathik.application.services.idempotency import run_idempotent

router = APIRouter(prefix="/v1/chats", responses=PROBLEM_RESPONSES, tags=["expenses"])


@router.get("/{chat_id}/expenses", response_model=ExpenseListOut)
async def list_expenses(
    chat_id: str, user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> ExpenseListOut:
    return await ExpenseService(session, settings).list_with_summary(user.id, chat_id)


@router.post("/{chat_id}/expenses", response_model=ExpenseListOut, status_code=201)
async def add_expenses(
    chat_id: str,
    body: ExpenseCreateIn,
    response: Response,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, object]:
    """Add expenses. With an ``Idempotency-Key``, a retry returns the original response."""
    service = ExpenseService(session, settings)

    async def produce() -> tuple[int, dict[str, object]]:
        created = await service.add(user.id, chat_id, body.items)
        return 201, created.model_dump(mode="json")

    _, payload, replayed = await run_idempotent(
        session,
        user_id=user.id,
        route=f"POST /v1/chats/{chat_id}/expenses",
        key=idempotency_key,
        payload=body.model_dump(mode="json"),
        produce=produce,
    )
    if replayed:
        response.headers["Idempotent-Replay"] = "true"
    return payload


@router.patch("/{chat_id}/expenses/{expense_id}", response_model=ExpensePatchOut)
async def update_expense(
    chat_id: str,
    expense_id: str,
    body: ExpensePatchIn,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
) -> ExpensePatchOut:
    """Edit an expense. Only the fields you send change."""
    return await ExpenseService(session, settings).update(user.id, chat_id, expense_id, body)


@router.delete("/{chat_id}/expenses/{expense_id}", response_model=ExpenseDeleteOut)
async def delete_expense(
    chat_id: str, expense_id: str, user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> ExpenseDeleteOut:
    """Remove an expense and return the fresh summary."""
    summary = await ExpenseService(session, settings).delete(user.id, chat_id, expense_id)
    return ExpenseDeleteOut(summary=summary)

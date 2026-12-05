from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from pathik.adapters.db.models import ExpenseRow
from pathik.adapters.repositories import ExpensesRepo
from pathik.application.dto import (
    ExpenseDayOut,
    ExpenseItemIn,
    ExpenseListOut,
    ExpenseOut,
    ExpensePatchIn,
    ExpensePatchOut,
    ExpenseSummaryOut,
)
from pathik.application.services.chats import ChatService
from pathik.core.config import Settings
from pathik.core.errors import invalid_request, not_found
from pathik.core.ids import new_id, utcnow
from pathik.domain.expenses import (
    ExpenseCategory,
    ExpenseRecord,
    ExpenseSummary,
    classify_category,
    clean_note,
    paise_to_rupees,
    rupees_to_paise,
    summarize,
)


def expense_out(row: ExpenseRow) -> ExpenseOut:
    return ExpenseOut(
        id=row.id,
        chat_id=row.chat_id,
        amount_inr=paise_to_rupees(row.amount_paise),
        category=ExpenseCategory(row.category),
        note=row.note,
        day=row.day,
        source="chat" if row.source == "chat" else "manual",
        created_at=row.created_at,
    )


def summary_out(summary: ExpenseSummary) -> ExpenseSummaryOut:
    def rupees(paise: int | None) -> float | None:
        return None if paise is None else paise_to_rupees(paise)

    return ExpenseSummaryOut(
        total_inr=paise_to_rupees(summary.total_paise),
        count=summary.count,
        budget_inr=rupees(summary.budget_paise),
        remaining_inr=rupees(summary.remaining_paise),
        by_category={cat: paise_to_rupees(p) for cat, p in summary.by_category.items()},
        by_day=[
            ExpenseDayOut(
                day=d.day,
                actual_inr=paise_to_rupees(d.actual_paise),
                planned_inr=rupees(d.planned_paise),
            )
            for d in summary.by_day
        ],
    )


class ExpenseService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.chats = ChatService(session)
        self.expenses = ExpensesRepo(session)

    def _summary(self, rows: list[ExpenseRow], budget_paise: int | None) -> ExpenseSummaryOut:
        records = [ExpenseRecord(r.amount_paise, ExpenseCategory(r.category), r.day) for r in rows]
        return summary_out(summarize(records, budget_paise=budget_paise))

    async def list_with_summary(self, user_id: str, chat_id: str) -> ExpenseListOut:
        chat = await self.chats.require(user_id, chat_id)
        rows = await self.expenses.for_chat(chat.id)
        return ExpenseListOut(
            items=[expense_out(r) for r in rows],
            summary=self._summary(rows, chat.budget_paise),
        )

    async def add(
        self, user_id: str, chat_id: str, items: list[ExpenseItemIn], *, source: str = "manual"
    ) -> ExpenseListOut:
        chat = await self.chats.require(user_id, chat_id)
        existing = await self.expenses.count(chat.id)
        if existing + len(items) > self.settings.max_expenses_per_chat:
            raise invalid_request(
                f"A chat can hold at most {self.settings.max_expenses_per_chat} expenses."
            )
        now = utcnow()
        created = [
            ExpenseRow(
                id=new_id("exp"),
                chat_id=chat.id,
                amount_paise=rupees_to_paise(item.amount_inr),
                category=(item.category or classify_category(item.note)).value,
                note=clean_note(item.note),
                day=item.day,
                source=source,
                # A microsecond apart, so items added together keep the order they were sent in.
                created_at=now + timedelta(microseconds=index),
            )
            for index, item in enumerate(items)
        ]
        self.expenses.add_many(created)
        chat.updated_at = now
        await self.session.commit()
        rows = await self.expenses.for_chat(chat.id)
        return ExpenseListOut(
            items=[expense_out(r) for r in created],
            summary=self._summary(rows, chat.budget_paise),
        )

    async def update(
        self, user_id: str, chat_id: str, expense_id: str, patch: ExpensePatchIn
    ) -> ExpensePatchOut:
        chat = await self.chats.require(user_id, chat_id)
        row = await self.expenses.get(chat.id, expense_id)
        if row is None:
            raise not_found("expense_not_found")
        sent = patch.model_fields_set
        if "amount_inr" in sent and patch.amount_inr is not None:
            row.amount_paise = rupees_to_paise(patch.amount_inr)
        if "note" in sent and patch.note is not None:
            row.note = clean_note(patch.note)
            if "category" not in sent:
                row.category = classify_category(row.note).value
        if "category" in sent and patch.category is not None:
            row.category = patch.category.value
        if "day" in sent:
            row.day = patch.day
        chat.updated_at = utcnow()
        await self.session.commit()
        rows = await self.expenses.for_chat(chat.id)
        return ExpensePatchOut(
            item=expense_out(row), summary=self._summary(rows, chat.budget_paise)
        )

    async def delete(self, user_id: str, chat_id: str, expense_id: str) -> ExpenseSummaryOut:
        chat = await self.chats.require(user_id, chat_id)
        row = await self.expenses.get(chat.id, expense_id)
        if row is None:
            raise not_found("expense_not_found")
        await self.expenses.delete(row)
        chat.updated_at = utcnow()
        await self.session.commit()
        return self._summary(await self.expenses.for_chat(chat.id), chat.budget_paise)

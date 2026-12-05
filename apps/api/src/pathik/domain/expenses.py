"""Expense categories, classification and summaries. Pure Python, no I/O.

Amounts are integer paise (1 rupee = 100 paise) so totals never drift and every database stores them
the same way.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

MAX_AMOUNT_PAISE = 10_000_000 * 100
MAX_NOTE_CHARS = 60


class ExpenseCategory(StrEnum):
    FOOD = "food"
    TRANSPORT = "transport"
    STAY = "stay"
    TICKETS = "tickets"
    SHOPPING = "shopping"
    OTHER = "other"


# Checked in order; the first match wins.
_CATEGORY_RULES: tuple[tuple[ExpenseCategory, re.Pattern[str]], ...] = (
    (
        ExpenseCategory.FOOD,
        re.compile(
            r"\b(breakfast|lunch|dinner|snacks?|tea|chai|coffee|lassi|thali|kachori|meal|food|"
            r"juice|ice ?cream|restaurant|cafe|dhaba|biryani|sweets?|eat|ate)\b",
            re.IGNORECASE,
        ),
    ),
    (
        ExpenseCategory.TRANSPORT,
        re.compile(
            r"\b(auto|rickshaw|cab|taxi|uber|ola|rapido|bus|train|metro|fuel|petrol|diesel|"
            r"parking|toll|flight|ride|boat|ferry|transport)\b",
            re.IGNORECASE,
        ),
    ),
    (
        ExpenseCategory.STAY,
        re.compile(
            r"\b(hotel|room|stay|hostel|lodge|homestay|resort|airbnb|check-?in)\b", re.IGNORECASE
        ),
    ),
    (
        ExpenseCategory.TICKETS,
        re.compile(
            r"\b(tickets?|entry|entrance|fees?|admission|museum|pass|guide|show)\b", re.IGNORECASE
        ),
    ),
    (
        ExpenseCategory.SHOPPING,
        re.compile(
            r"\b(bought|shopping|saree|sarees|souvenirs?|gifts?|silk|shirt|bag|market|bazaar|"
            r"jutti|juttis)\b",
            re.IGNORECASE,
        ),
    ),
)


def classify_category(text: str) -> ExpenseCategory:
    """Guess a category from a note such as "lunch at LMB"."""
    for category, pattern in _CATEGORY_RULES:
        if pattern.search(text):
            return category
    return ExpenseCategory.OTHER


def clean_note(note: str) -> str:
    collapsed = " ".join(note.split())
    return collapsed[:MAX_NOTE_CHARS]


def rupees_to_paise(amount_inr: float | Decimal) -> int:
    """Convert rupees to paise, rounding half up. Raises ValueError for non-positive amounts."""
    paise = int((Decimal(str(amount_inr)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if paise <= 0:
        raise ValueError("amount must be greater than zero")
    if paise > MAX_AMOUNT_PAISE:
        raise ValueError("amount is too large")
    return paise


def paise_to_rupees(paise: int) -> float:
    return paise / 100


@dataclass(frozen=True)
class ExpenseRecord:
    amount_paise: int
    category: ExpenseCategory
    day: int | None


@dataclass(frozen=True)
class DaySummary:
    day: int | None
    actual_paise: int
    planned_paise: int | None


@dataclass(frozen=True)
class ExpenseSummary:
    total_paise: int
    count: int
    budget_paise: int | None
    remaining_paise: int | None
    by_category: Mapping[ExpenseCategory, int]
    by_day: tuple[DaySummary, ...]


def summarize(
    records: Iterable[ExpenseRecord],
    budget_paise: int | None = None,
    planned_by_day: Mapping[int, int] | None = None,
) -> ExpenseSummary:
    """Totals overall, per category and per trip day. Days without a day number sort last."""
    total = 0
    count = 0
    by_category: dict[ExpenseCategory, int] = {}
    by_day: dict[int | None, int] = {}
    for record in records:
        total += record.amount_paise
        count += 1
        by_category[record.category] = by_category.get(record.category, 0) + record.amount_paise
        by_day[record.day] = by_day.get(record.day, 0) + record.amount_paise

    planned = planned_by_day or {}
    days = tuple(
        DaySummary(
            day=day,
            actual_paise=by_day[day],
            planned_paise=planned.get(day) if day is not None else None,
        )
        for day in sorted(by_day, key=lambda d: (d is None, d or 0))
    )
    return ExpenseSummary(
        total_paise=total,
        count=count,
        budget_paise=budget_paise,
        remaining_paise=None if budget_paise is None else budget_paise - total,
        by_category=by_category,
        by_day=days,
    )

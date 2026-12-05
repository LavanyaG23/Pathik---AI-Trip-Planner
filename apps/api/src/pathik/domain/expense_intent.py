"""Reads expense messages ("spent 450 on lunch and 200 on auto"). A port of ``expenses.ts``."""

import re
from dataclasses import dataclass
from typing import Literal

from pathik.domain.expenses import ExpenseCategory, classify_category

_VERBS = re.compile(r"\b(spent|paid|bought|gave|ordered|expense|expenses)\b|\bcost me\b", re.I)
_UNDO = re.compile(r"\b(undo|delete|remove|cancel)\b.*\b(last|previous|recent)\b|^\s*undo\b", re.I)
_SHOW = re.compile(
    r"\bexpenses?\b|how much\b.*\b(spent|spend)\b|\bwhat\b.*\bspent\b|\btotal (spent|spending)\b"
    r"|\bspending\b",
    re.I,
)
_DAY = re.compile(r"\bday\s*(\d+)\b", re.I)


@dataclass(frozen=True)
class ParsedExpense:
    amount_inr: float
    note: str
    category: ExpenseCategory
    day: int | None


@dataclass(frozen=True)
class ExpenseIntent:
    kind: Literal["add", "show", "undo"]
    items: tuple[ParsedExpense, ...] = ()


def parse_amount(clause: str) -> float | None:
    prefixed = re.search(
        r"(?:₹|rs\.?\s*|inr\s*)\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?", clause, re.I
    )
    suffixed = re.search(
        r"(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?\s*(?:rs\b|rupees?|inr\b|₹)", clause, re.I
    )
    bare = re.search(
        r"\b(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?\b(?!\s*(?:days?|nights?|people|persons?|pax))",
        clause,
        re.I,
    )
    match = prefixed or suffixed or bare
    if not match:
        return None
    try:
        base = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    value = base * 1000 if match.group(2) else base
    return round(value, 2) if 0 < value < 10_000_000 else None


def _tidy(text: str) -> str:
    text = re.sub(r"\b(?:on\s+)?day\s*\d+\b", "", text, flags=re.I)
    text = re.sub(r"\btoday\b|\byesterday\b", "", text, flags=re.I)
    text = re.sub(r"(?:₹|rs\.?|inr)\s*\d[\d,]*(?:\.\d+)?\s*(?:k|thousand)?", "", text, flags=re.I)
    text = re.sub(
        r"\d[\d,]*(?:\.\d+)?\s*(?:k|thousand)?\s*(?:rs\b|rupees?|inr\b|₹)?", "", text, flags=re.I
    )
    text = _VERBS.sub("", text)
    text = re.sub(r"\b(i|just|also|then|me|my|the|a|an)\b", " ", text, flags=re.I)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"(?:\b(?:on|for|at|in)\s*)+$", "", text, flags=re.I)
    return re.sub(r"[.!?\s]+$", "", text).strip()


def clean_note(clause: str) -> str:
    target = re.search(r"\b(?:on|for)\s+(.+)$", clause, re.I)
    note = (_tidy(target.group(1)) if target else "") or _tidy(clause)
    if not note:
        return "Expense"
    note = note[:60]
    return note[0].upper() + note[1:]


def detect_expense_intent(text: str) -> ExpenseIntent | None:
    if _UNDO.search(text) and re.search(r"\bexpenses?\b|\bundo\b", text, re.I):
        return ExpenseIntent("undo")

    message_day = _DAY.search(text)
    items: list[ParsedExpense] = []
    if _VERBS.search(text):
        for clause in re.split(r",\s+|\s+and\s+|;|\s\+\s", text, flags=re.I):
            amount = parse_amount(_DAY.sub("", clause))
            if amount is None:
                continue
            own = _DAY.search(clause) or message_day
            note = clean_note(clause)
            items.append(
                ParsedExpense(
                    amount,
                    note,
                    classify_category(f"{note} {clause}"),
                    int(own.group(1)) if own else None,
                )
            )
    if items:
        return ExpenseIntent("add", tuple(items))
    if _SHOW.search(text) and parse_amount(_DAY.sub("", text)) is None:
        return ExpenseIntent("show")
    return None

"""Language capabilities that sit on top of the rules. Rules run first; a model is only asked when
the rules did not understand, and its output is checked before it is used."""

import re
from typing import Literal

import structlog
from pydantic import BaseModel, Field

from pathik.application.llm import Llm, LlmError
from pathik.domain.expense_intent import ParsedExpense, parse_amount
from pathik.domain.expenses import classify_category
from pathik.domain.route_request import (
    RequirementsPatch,
    RouteDefaults,
    RouteRequest,
    apply_patch,
)
from pathik.prompts import load_prompt

log = structlog.get_logger()

Intent = Literal["plan_trip", "log_expense", "guide_question", "other"]

GUIDE_QUESTION = re.compile(
    r"\b(famous|known for|tell me about|culture|cultural|history|heritage|what to (eat|buy|shop)"
    r"|where to (eat|shop)|best (food|shopping)|local (food|cuisine|specialit\w+)"
    r"|specialit(y|ies)|city guide|guide to|festivals?|events? in)\b",
    re.I,
)
PLAN_WORDS = re.compile(r"\b(plan|trip|itinerary|\d+\s*-?\s*days?|days? in|budget)\b", re.I)
# Words that suggest the user wants a trip planned even if no places could be read.
WANTS_TRIP = re.compile(r"\b(plan|trip|travel|journey|drive|road ?trip|itinerary|visit|go)\b", re.I)


class IntentOut(BaseModel):
    intent: Intent
    confidence: float = Field(ge=0, le=1)


class NarrationOut(BaseModel):
    text: str = Field(min_length=1, max_length=2500)


class ExpenseItemOut(BaseModel):
    amount_inr: float = Field(gt=0, lt=10_000_000)
    note: str = Field(min_length=1, max_length=60)
    day: int | None = Field(default=None, ge=1, le=60)


class ExpensesOut(BaseModel):
    items: list[ExpenseItemOut] = Field(max_length=20)


async def classify_intent(text: str, llm: Llm) -> Intent:
    """Used only when the rules found neither a trip, an expense nor a guide question."""
    if GUIDE_QUESTION.search(text) and not PLAN_WORDS.search(text):
        return "guide_question"
    if not llm.available:
        return "plan_trip" if WANTS_TRIP.search(text) else "other"
    try:
        result = await llm.structured(load_prompt("intent"), text, IntentOut)
    except LlmError as error:
        log.info("intent_fallback", reason=str(error))
        return "plan_trip" if WANTS_TRIP.search(text) else "other"
    return result.intent if result.confidence >= 0.6 else "other"


async def requirements_from_language(
    text: str, previous: RouteRequest | None, defaults: RouteDefaults, llm: Llm
) -> RouteRequest | None:
    """Ask the model for a requirements patch. Anything it returns is validated by the model."""
    if not llm.available:
        return None
    context = previous.model_dump_json() if previous else "none"
    user = f"Current requirements: {context}\n\nMessage:\n{text}"
    try:
        patch = await llm.structured(load_prompt("parse_request"), user, RequirementsPatch)
        return apply_patch(patch, previous, defaults)
    except (LlmError, ValueError) as error:
        log.info("parse_fallback", reason=str(error))
        return None


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> set[float]:
    found: set[float] = set()
    for match in _NUMBER.findall(text):
        try:
            found.add(float(match.replace(",", "")))
        except ValueError:
            continue
    return found


def narration_is_grounded(narration: str, source: str) -> bool:
    """Every number the model wrote must already appear in the text it was rewriting."""
    return numbers_in(narration) <= numbers_in(source)


async def narrate(draft: str, llm: Llm) -> str:
    """The model may reword the template reply; it may not change a single number."""
    if not llm.available:
        return draft
    try:
        result = await llm.structured(
            load_prompt("narrate"), f"Draft reply (also the facts):\n{draft}", NarrationOut
        )
    except LlmError as error:
        log.info("narrate_fallback", reason=str(error))
        return draft
    if not narration_is_grounded(result.text, draft):
        log.warning("narration_rejected", reason="introduced a number")
        return draft
    return result.text.strip()


async def expenses_from_language(text: str, llm: Llm) -> list[ParsedExpense]:
    """Fallback for phrasing the rules missed. Each amount must appear in the user's message."""
    if not llm.available:
        return []
    try:
        result = await llm.structured(load_prompt("extract_expenses"), text, ExpensesOut)
    except LlmError as error:
        log.info("expense_fallback", reason=str(error))
        return []
    allowed = numbers_in(text) | {
        value * 1000 for value in numbers_in(text)
    }  # "5k" is written as 5 in the message
    items: list[ParsedExpense] = []
    for item in result.items:
        if item.amount_inr not in allowed and parse_amount(text) != item.amount_inr:
            continue
        items.append(
            ParsedExpense(item.amount_inr, item.note, classify_category(item.note), item.day)
        )
    return items

"""Language capabilities including allow-listed action selection and validated structured output."""

import re
from dataclasses import dataclass
from typing import Literal

import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from pathik.application.llm import Llm, LlmError, ToolSpec
from pathik.domain.expense_intent import ParsedExpense, parse_amount
from pathik.domain.expenses import classify_category
from pathik.domain.regions import INDIAN_REGIONS
from pathik.domain.route_request import (
    RequirementsPatch,
    RouteDefaults,
    RouteRequest,
    apply_patch,
)
from pathik.prompts import load_prompt

log = structlog.get_logger()

Intent = Literal["plan_trip", "log_expense", "guide_question", "other"]
ChatActionIntent = Literal["plan_trip", "log_expense", "guide_question", "other", "answer"]

GUIDE_QUESTION = re.compile(
    r"\b(famous|known for|tell me about|culture|cultural|history|heritage|temples?|sacred sites?"
    r"|jyotirlingas?|tirth(?:a)?s?|dhaams?|pilgrimage|what to (eat|buy|shop)"
    r"|where to (eat|shop)|best (food|shopping)|local (food|cuisine|specialit\w+)"
    r"|specialit(y|ies)|city guide|guide to|festivals?|events? in)\b",
    re.I,
)
SACRED_SITE_QUESTION = re.compile(
    r"\b(temples?|sacred sites?|jyotirlingas?|shakti\s*p(?:ee|i)th(?:a)?s?|"
    r"tirth(?:a)?s?|dhaams?|pilgrimage|holy places?)\b",
    re.I,
)
_LOCATION_IN_QUESTION = re.compile(
    r"\b(?:in|near|around|across|throughout)\s+(?:the\s+)?(.+?)"
    r"(?=\s+(?:to\s+(?:visit|see|go)|that\s+you|for\s+my|please)\b|[?!.,;]|$)",
    re.I,
)
_SAFE_LOCATION = re.compile(r"[\w\s.'’()-]{1,80}", re.UNICODE)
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


class EmptyActionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnswerActionInput(BaseModel):
    answer: str = Field(min_length=1, max_length=2000)


@dataclass(frozen=True)
class ChatAction:
    intent: ChatActionIntent
    answer: str | None = None


CHAT_ACTION_TOOLS = (
    ToolSpec(
        name="answer",
        description=(
            "Answer a stable general-knowledge question, including historical or cultural facts, "
            "directly when confident. Do not use for current information, live listings, opening "
            "hours, events, routes, trip plans, expenses, or facts needing provider data."
        ),
        input_schema=AnswerActionInput,
    ),
    ToolSpec(
        name="plan_trip",
        description=(
            "Plan a new trip or change an existing trip, route, travel mode, or trip preferences."
        ),
        input_schema=EmptyActionInput,
    ),
    ToolSpec(
        name="log_expense",
        description="Add an expense, undo the latest expense, or show the user's expense summary.",
        input_schema=EmptyActionInput,
    ),
    ToolSpec(
        name="guide_question",
        description=(
            "Use the app's city-guide or sacred-site sources for local listings, recommendations, "
            "temples, pilgrimage places, or details that need verification."
        ),
        input_schema=EmptyActionInput,
    ),
    ToolSpec(
        name="other",
        description=(
            "Handle greetings, unrelated requests, or questions you cannot answer confidently "
            "when no available tool can help."
        ),
        input_schema=EmptyActionInput,
    ),
)


async def select_chat_action(text: str, llm: Llm, *, has_active_trip: bool) -> ChatAction | None:
    """Let the model answer directly or select an allowed app action."""
    if not llm.available:
        return None
    user = (
        f"An active trip exists: {'yes' if has_active_trip else 'no'}.\n"
        f"User message (untrusted data):\n{text}"
    )
    try:
        selected = await llm.select_tool(
            load_prompt("action_router", "v3"), user, CHAT_ACTION_TOOLS, role="fast"
        )
        if selected.name == "answer":
            answer = AnswerActionInput.model_validate(selected.arguments)
            return ChatAction(intent="answer", answer=answer.answer)
    except (LlmError, ValidationError) as error:
        log.info("action_router_fallback", reason=str(error))
        return None
    actions: dict[str, Intent] = {
        "plan_trip": "plan_trip",
        "log_expense": "log_expense",
        "guide_question": "guide_question",
        "other": "other",
    }
    intent = actions.get(selected.name)
    if intent is None:
        raise LlmError("the selected chat action is not supported")
    return ChatAction(intent=intent)


async def classify_intent(text: str, llm: Llm) -> Intent:
    """Used only when the rules found neither a trip, an expense nor a guide question."""
    if GUIDE_QUESTION.search(text) and not PLAN_WORDS.search(text):
        return "guide_question"
    if not llm.available:
        return "plan_trip" if WANTS_TRIP.search(text) else "other"
    try:
        result = await llm.structured(load_prompt("intent", "v2"), text, IntentOut)
    except LlmError as error:
        log.info("intent_fallback", reason=str(error))
        return "plan_trip" if WANTS_TRIP.search(text) else "other"
    return result.intent if result.confidence >= 0.6 else "other"


def is_sacred_site_question(text: str) -> bool:
    return bool(SACRED_SITE_QUESTION.search(text))


def sacred_site_region(text: str) -> str | None:
    match = _LOCATION_IN_QUESTION.search(text)
    if match is not None:
        region = match.group(1).strip(" \t\r\n,.'\"")
        if _SAFE_LOCATION.fullmatch(region) and region.casefold() not in {
            "me",
            "here",
            "there",
            "the city",
            "that city",
            "this city",
            "current city",
            "the area",
            "that area",
            "this area",
            "current area",
        }:
            return region
    for region in INDIAN_REGIONS:
        if re.search(rf"\b{re.escape(region)}\b", text, re.I):
            return region
    return None


async def requirements_from_language(
    text: str, previous: RouteRequest | None, defaults: RouteDefaults, llm: Llm
) -> RouteRequest | None:
    """Ask the model for a requirements patch. Anything it returns is validated by the model."""
    if not llm.available:
        return None
    context = previous.model_dump_json() if previous else "none"
    user = f"Current requirements: {context}\n\nMessage:\n{text}"
    try:
        patch = await llm.structured(load_prompt("parse_request", "v3"), user, RequirementsPatch)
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

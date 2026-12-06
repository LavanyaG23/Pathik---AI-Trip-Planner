"""The conversation graph (LangGraph). One run of a user message flows through it.

When enabled, the language model selects an allow-listed chat action; rules provide the routing
fallback, and deterministic planner, expense and guide code do the work. Nodes talk to the outside
world through ``emit`` (progress for the SSE stream) and return only JSON-serialisable state, so a
run can be checkpointed at an interrupt and resumed, even after a restart.
"""

from dataclasses import dataclass
from typing import Any, Literal, TypedDict

import structlog
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import ValidationError

from pathik.adapters.db.models import ArtifactRow, ChatRow
from pathik.adapters.db.session import Database
from pathik.adapters.planning_repositories import ArtifactsRepo, PreferencesRepo
from pathik.application.artifact_views import artifact_summary
from pathik.application.dto import (
    ExpenseItemIn,
    PreferencesModel,
    SelectModeAction,
    SetPreferencesAction,
)
from pathik.application.language import (
    classify_intent,
    expenses_from_language,
    is_sacred_site_question,
    narrate,
    requirements_from_language,
    sacred_site_region,
    select_chat_action,
)
from pathik.application.llm import Llm
from pathik.application.ports import ProviderError, Providers
from pathik.application.replies import HELP, options_text, plan_text
from pathik.application.route_planner import DoneEvent, PlanningError, StepEvent, plan_route
from pathik.application.services.artifacts import store_plan
from pathik.application.services.chats import ChatService
from pathik.application.services.expenses import ExpenseService
from pathik.core.config import Settings
from pathik.core.tracing import traced_node
from pathik.domain.expense_intent import ExpenseIntent, detect_expense_intent
from pathik.domain.expenses import ExpenseCategory, paise_to_rupees
from pathik.domain.formatting import budget_line, describe_expense
from pathik.domain.guides import find_guide, guide_summary_text, guides_in_text
from pathik.domain.route_request import (
    RouteDefaults,
    RouteRequest,
    is_city_correction,
    parse_route_request,
)

log = structlog.get_logger()

MAX_CLARIFY_ROUNDS = 2
CATEGORY_LABELS = {
    "food": "Food",
    "transport": "Transport",
    "stay": "Stay",
    "tickets": "Tickets",
    "shopping": "Shopping",
    "other": "Other",
}


class State(TypedDict, total=False):
    # Input, reset by every run.
    text: str
    action: dict[str, Any] | None
    user_id: str
    chat_id: str
    run_id: str
    # Working state.
    intent: str
    previous: dict[str, Any] | None
    defaults: dict[str, Any]
    request: dict[str, Any] | None
    edited: bool
    clarify_rounds: int
    draft: str
    # Output.
    reply: str
    artifact_id: str | None
    expense_card: dict[str, Any] | None
    guide_card: dict[str, Any] | None


@dataclass
class GraphDeps:
    database: Database
    providers: Providers
    llm: Llm
    settings: Settings


def emit(event: str, **data: Any) -> None:
    """Send progress to the run manager, which turns it into an SSE event."""
    get_stream_writer()({"event": event, "data": data})


def fresh_input(
    *, text: str, action: dict[str, Any] | None, user_id: str, chat_id: str, run_id: str
) -> State:
    """A new run's input. Every working field is reset so nothing leaks from an earlier run."""
    return State(
        text=text,
        action=action,
        user_id=user_id,
        chat_id=chat_id,
        run_id=run_id,
        intent="",
        previous=None,
        defaults={},
        request=None,
        edited=False,
        clarify_rounds=0,
        draft="",
        reply="",
        artifact_id=None,
        expense_card=None,
        guide_card=None,
    )


def clarify_form(round_number: int, known: dict[str, Any]) -> dict[str, Any]:
    questions: list[dict[str, Any]] = [
        {"id": "origin", "label": "Where are you starting from?", "kind": "text", "required": True},
        {
            "id": "destination",
            "label": "Where do you want to go?",
            "kind": "text",
            "required": True,
        },
        {
            "id": "days",
            "label": "How many days?",
            "kind": "number",
            "required": False,
            "default": 5,
        },
        {
            "id": "mode",
            "label": "How would you like to travel?",
            "kind": "choice",
            "required": False,
            "options": [
                {"value": "road", "label": "Road (own car)"},
                {"value": "train", "label": "Train"},
                {"value": "flight", "label": "Flight"},
            ],
        },
        {
            "id": "travellers",
            "label": "How many travellers?",
            "kind": "number",
            "required": False,
            "default": 2,
        },
    ]
    return {
        "round": round_number,
        "title": "A few details to plan this trip",
        "questions": [q for q in questions if q["id"] not in known],
    }


def request_from_answers(answers: dict[str, Any], defaults: RouteDefaults) -> RouteRequest | None:
    origin = str(answers.get("origin") or "").strip()
    destination = str(answers.get("destination") or "").strip()
    if not origin or not destination or origin.lower() == destination.lower():
        return None
    data: dict[str, Any] = {
        "waypoints": [origin.title(), destination.title()],
        **defaults.model_dump(),
    }
    for key in ("days", "mode", "travellers"):
        value = answers.get(key)
        if value not in (None, ""):
            data[key] = int(str(value)) if key in ("days", "travellers") else value
    try:
        return RouteRequest.model_validate(data)
    except (ValidationError, ValueError, TypeError):
        return None


def build_graph(
    deps: GraphDeps, checkpointer: Any
) -> CompiledStateGraph[State, None, State, State]:
    db, llm, settings = deps.database, deps.llm, deps.settings

    async def load_context(state: State) -> tuple[RouteRequest | None, RouteDefaults]:
        action = state.get("action") or {}
        async with db.session_factory() as session:
            chat = await session.get(ChatRow, state["chat_id"])
            source: ArtifactRow | None = None
            if action.get("options_artifact_id"):
                source = await ArtifactsRepo(session).get_in_chat(
                    state["chat_id"], action["options_artifact_id"]
                )
            if source is None and chat is not None and chat.active_artifact_id:
                source = await ArtifactsRepo(session).get_in_chat(
                    state["chat_id"], chat.active_artifact_id
                )
            prefs_row = await PreferencesRepo(session).get(state["user_id"])
        previous = RouteRequest.model_validate(source.requirements) if source else None
        prefs = PreferencesModel.model_validate(prefs_row.data) if prefs_row else PreferencesModel()
        return previous, RouteDefaults(
            travellers=prefs.travellers,
            mileage_kmpl=prefs.mileage_kmpl,
            fuel_price_inr=prefs.fuel_price_inr,
            drive_hours_per_day=prefs.drive_hours_per_day,
        )

    async def intake(state: State) -> State:
        text = state["text"]
        previous, defaults = await load_context(state)
        base: State = State(
            previous=previous.model_dump(mode="json") if previous else None,
            defaults=defaults.model_dump(),
        )
        action = state.get("action")
        if action:
            if action["type"] == "select_mode":
                action_model = SelectModeAction.model_validate(action)
                if previous is None:
                    return State(
                        **base,
                        intent="other",
                        reply=f"There's no trip to apply that to yet. {HELP}",
                    )
                request = previous.model_copy(update={"mode": action_model.mode})
                return State(**base, intent="plan_trip", request=request.model_dump(mode="json"))
            prefs_action = SetPreferencesAction.model_validate(action)
            changes = {
                k: v for k, v in prefs_action.model_dump(exclude={"type"}).items() if v is not None
            }
            if previous is None or not changes:
                reply = (
                    f"There's no trip to change yet. {HELP}"
                    if previous is None
                    else f"I couldn't tell what to change. {HELP}"
                )
                return State(**base, intent="other", reply=reply)
            request = RouteRequest.model_validate({**previous.model_dump(), **changes})
            return State(
                **base, intent="plan_trip", request=request.model_dump(mode="json"), edited=True
            )

        selected_action = await select_chat_action(text, llm, has_active_trip=previous is not None)
        if selected_action is not None:
            if previous is not None and is_city_correction(text):
                corrected = parse_route_request(text, previous, defaults)
                if corrected is not None and corrected.mode == "local":
                    return State(
                        **base,
                        intent="plan_trip",
                        request=corrected.model_dump(mode="json"),
                        edited=True,
                    )
            if selected_action.intent == "answer":
                if selected_action.answer is None:
                    raise ValueError("the answer action did not include answer text")
                return State(**base, intent="answer", reply=selected_action.answer)
            if selected_action.intent != "plan_trip":
                return State(**base, intent=selected_action.intent)
            parsed = parse_route_request(text, previous, defaults)
            if parsed is None:
                return State(**base, intent=selected_action.intent)
            edited = previous is not None and parsed.waypoints == previous.waypoints
            return State(
                **base,
                intent=selected_action.intent,
                request=parsed.model_dump(mode="json"),
                edited=edited,
            )

        scoped_request = parse_route_request(text, previous, defaults)
        if (
            previous is not None
            and scoped_request is not None
            and scoped_request.region_scope is not None
            and scoped_request.region_scope != previous.region_scope
        ):
            return State(
                **base,
                intent="plan_trip",
                request=scoped_request.model_dump(mode="json"),
                edited=True,
            )

        if scoped_request is not None and scoped_request.mode == "local":
            edited = previous is not None and scoped_request.waypoints == previous.waypoints
            return State(
                **base,
                intent="plan_trip",
                request=scoped_request.model_dump(mode="json"),
                edited=edited,
            )

        if detect_expense_intent(text) is not None:
            return State(**base, intent="log_expense")
        parsed = parse_route_request(text, previous, defaults)
        if parsed is not None:
            edited = previous is not None and parsed.waypoints == previous.waypoints
            return State(
                **base, intent="plan_trip", request=parsed.model_dump(mode="json"), edited=edited
            )
        intent = await classify_intent(text, llm)
        return State(**base, intent=intent)

    def after_intake(state: State) -> str:
        if state["intent"] == "plan_trip":
            return "plan_trip" if state.get("request") else "parse_request"
        if state["intent"] == "answer":
            return "answer"
        return {"log_expense": "expense", "guide_question": "guide"}.get(state["intent"], "other")

    async def parse_request(state: State) -> State:
        emit("step", id="parse_request", label="Reading your request")
        previous = RouteRequest.model_validate(state["previous"]) if state.get("previous") else None
        defaults = RouteDefaults.model_validate(state["defaults"])
        request = await requirements_from_language(state["text"], previous, defaults, llm)
        if request is None:
            return State()
        edited = previous is not None and request.waypoints == previous.waypoints
        return State(request=request.model_dump(mode="json"), edited=edited)

    def after_parse(state: State) -> str:
        if state.get("request"):
            return "plan_trip"
        return "clarify" if state.get("clarify_rounds", 0) < MAX_CLARIFY_ROUNDS else "give_up"

    async def clarify(state: State) -> State:
        rounds = state.get("clarify_rounds", 0) + 1
        # The interrupt comes first: on resume this node runs again from the top.
        answers = interrupt({"type": "clarify", **clarify_form(rounds, {})})
        defaults = RouteDefaults.model_validate(state["defaults"])
        request = request_from_answers(answers if isinstance(answers, dict) else {}, defaults)
        if request is None:
            return State(clarify_rounds=rounds)
        return State(clarify_rounds=rounds, request=request.model_dump(mode="json"))

    async def give_up(_: State) -> State:
        return State(
            reply=f"I still need a starting point and a destination to plan a trip. {HELP}"
        )

    async def plan_trip(state: State) -> State:
        request = RouteRequest.model_validate(state["request"])
        plan = None
        try:
            async for event in plan_route(request, deps.providers):
                if isinstance(event, StepEvent):
                    emit("step", id=event.id, label=event.label)
                elif isinstance(event, DoneEvent):
                    plan = event.plan
        except PlanningError as error:
            emit("warning", code="planning_failed", message=str(error))
            return State(reply=str(error))
        if plan is None:
            raise RuntimeError("the planner finished without a plan")
        emit("step", id="validate", label="Checking the itinerary against Pathik's rules")
        row = await store_plan(db, state["chat_id"], plan, request)
        emit("artifact", artifact=artifact_summary(row).model_dump(mode="json"))
        draft = (
            options_text(request, plan.extras)
            if request.mode is None
            else plan_text(request, plan, edited=state.get("edited", False))
        )
        return State(artifact_id=row.id, draft=draft, reply=draft)

    async def narrate_node(state: State) -> State:
        return State(reply=await narrate(state["draft"], llm))

    def after_plan(state: State) -> str:
        return "narrate" if state.get("artifact_id") else "respond"

    async def expense(state: State) -> State:
        text = state["text"]
        intent = detect_expense_intent(text)
        if intent is None:
            parsed = await expenses_from_language(text, llm)
            intent = ExpenseIntent("add", tuple(parsed)) if parsed else None
        if intent is None:
            return State(
                reply="I couldn't find an amount in that. Tell me what you spent, like “spent 450 "
                "on lunch” or “paid 200 for auto and 150 for chai on day 2”."
            )
        async with db.session_factory() as session:
            chat = await ChatService(session).require(state["user_id"], state["chat_id"])
            service = ExpenseService(session, settings)
            budget = None if chat.budget_paise is None else paise_to_rupees(chat.budget_paise)
            listing = await service.list_with_summary(state["user_id"], state["chat_id"])
            if intent.kind == "add":
                items = [
                    ExpenseItemIn(
                        amount_inr=i.amount_inr,
                        note=i.note,
                        category=ExpenseCategory(i.category),
                        day=i.day if i.day and 1 <= i.day <= 60 else None,
                    )
                    for i in intent.items
                ]
                created = await service.add(
                    state["user_id"], state["chat_id"], items, source="chat"
                )
                summary = created.summary
                logged = ", ".join(describe_expense(i.amount_inr, i.note) for i in created.items)
                categories = list(dict.fromkeys(CATEGORY_LABELS[i.category] for i in created.items))
                reply = (
                    f"Logged {logged} ({', '.join(categories)}). "
                    f"{budget_line(summary.total_inr, budget)}"
                )
                ids = [i.id for i in created.items]
            elif intent.kind == "undo":
                if not listing.items:
                    return State(reply="There are no expenses to remove yet.")
                last = listing.items[-1]
                summary = await service.delete(state["user_id"], state["chat_id"], last.id)
                rest = f" {budget_line(summary.total_inr, budget)}" if summary.count else ""
                reply = f"Removed {describe_expense(last.amount_inr, last.note)}.{rest}"
                ids = [last.id]
            else:
                summary = listing.summary
                if not listing.items:
                    return State(
                        reply="You haven't logged any expenses yet. Tell me what you spend, like "
                        "“spent 450 on lunch at LMB” or “paid 200 for auto and 150 for chai "
                        "on day 2”."
                    )
                reply = (
                    f"{budget_line(summary.total_inr, budget)} "
                    "I've opened the breakdown on the right."
                )
                ids = []
        emit(
            "expense.logged",
            expense_ids=ids,
            summary=summary.model_dump(mode="json"),
            show=intent.kind == "show",
        )
        card = {"total": summary.total_inr, "count": summary.count} if summary.count else None
        return State(reply=reply, expense_card=card)

    async def guide(state: State) -> State:
        found = guides_in_text(state["text"])
        guide_found = found[0] if found else None
        if is_sacred_site_question(state["text"]):
            region = sacred_site_region(state["text"])
            if region is None and guide_found is not None:
                region = guide_found.city
            if region is None and state.get("previous"):
                for place in reversed((state.get("previous") or {}).get("waypoints", [])):
                    guide_found = find_guide(place)
                    if guide_found:
                        region = guide_found.city
                        break
            if region is None:
                return State(
                    reply="Which city or region should I search for temples and pilgrimage sites?"
                )
            emit("step", id="sacred_sites", label=f"Searching sacred sites in {region}")
            try:
                sites = await deps.providers.sacred_sites.in_region(region)
            except ProviderError as error:
                log.warning("sacred_site_search_failed", region=region, reason=str(error))
                return State(
                    reply=f"I couldn't load sacred-site listings for {region} right now. "
                    "Please try again shortly."
                )
            if not sites:
                return State(
                    reply=f"I couldn't find sacred-site listings for {region} in OpenStreetMap "
                    "or Wikidata. Coverage varies, so try a city or district name."
                )
            lines = [
                f"• {site.title} — {site.description}. Source: {site.url}" for site in sites[:10]
            ]
            total = f"{len(sites)} matches"
            if len(sites) > 10:
                total += "; showing 10"
            return State(
                reply=f"Sacred-site listings I found in {region} ({total}):\n" + "\n".join(lines)
            )
        if (
            guide_found is None
            and state.get("previous")
            and sacred_site_region(state["text"]) is None
        ):
            for place in reversed((state.get("previous") or {}).get("waypoints", [])):
                guide_found = find_guide(place)
                if guide_found:
                    break
        if guide_found is None:
            return State(
                reply="I only have city guides for Varanasi and Jaipur right now. Ask me about one "
                "of those, or plan a trip and I'll show the guide for its cities."
            )
        emit("guide", city_id=guide_found.id, name=guide_found.city, status="ready")
        return State(
            reply=guide_summary_text(guide_found),
            guide_card={"id": guide_found.id, "name": guide_found.city},
        )

    async def other(state: State) -> State:
        if state.get("reply"):
            return State()
        lead = "I couldn't tell what to change." if state.get("previous") else "Happy to plan that."
        return State(reply=f"{lead} {HELP}")

    async def respond(state: State) -> State:
        for line in state["reply"].splitlines(keepends=True):
            emit("text", delta=line)
        return State()

    graph = StateGraph(State)
    for name, node in (
        ("intake", intake),
        ("parse_request", parse_request),
        ("clarify", clarify),
        ("give_up", give_up),
        ("plan_trip", plan_trip),
        ("narrate", narrate_node),
        ("expense", expense),
        ("guide", guide),
        ("other", other),
        ("respond", respond),
    ):
        graph.add_node(name, traced_node(name)(node))  # type: ignore[call-overload]
    graph.add_edge(START, "intake")
    graph.add_conditional_edges(
        "intake",
        after_intake,
        {
            "plan_trip": "plan_trip",
            "answer": "respond",
            "parse_request": "parse_request",
            "expense": "expense",
            "guide": "guide",
            "other": "other",
        },
    )
    graph.add_conditional_edges(
        "parse_request",
        after_parse,
        {"plan_trip": "plan_trip", "clarify": "clarify", "give_up": "give_up"},
    )
    graph.add_conditional_edges(
        "clarify",
        after_parse,
        {"plan_trip": "plan_trip", "clarify": "clarify", "give_up": "give_up"},
    )
    graph.add_conditional_edges(
        "plan_trip", after_plan, {"narrate": "narrate", "respond": "respond"}
    )
    for name in ("narrate", "expense", "guide", "other", "give_up"):
        graph.add_edge(name, "respond")
    graph.add_edge("respond", END)
    return graph.compile(checkpointer=checkpointer)


Status = Literal["completed", "awaiting_input"]

import pytest
from fake_llm import FakeLlm, ScriptedAction
from pathik.application.language import (
    ExpenseItemOut,
    ExpensesOut,
    IntentOut,
    NarrationOut,
    classify_intent,
    expenses_from_language,
    narrate,
    narration_is_grounded,
    requirements_from_language,
    select_chat_action,
)
from pathik.application.llm import Llm, LlmBudgetExhausted, LlmUsage, bind_usage
from pathik.domain.expense_intent import detect_expense_intent
from pathik.domain.guides import CityGuide, GuideItem, all_guides, find_guide, validate_guide
from pathik.domain.route_request import RequirementsPatch, RouteDefaults, parse_route_request

DRAFT = "Raipur → Varanasi by road, 7 days. Estimated cost: ₹27,759 (₹13,880 per person)."


def llm_with(handlers: dict) -> tuple[Llm, FakeLlm]:  # type: ignore[type-arg]
    fake = FakeLlm(handlers)
    return Llm(fake), fake


async def test_narration_may_reword_but_not_change_a_number() -> None:
    ok, _ = llm_with(
        {NarrationOut: lambda _: NarrationOut(text="A 7 day road trip, about ₹27,759 in all.")}
    )
    assert await narrate(DRAFT, ok) == "A 7 day road trip, about ₹27,759 in all."

    wrong, _ = llm_with(
        {NarrationOut: lambda _: NarrationOut(text="A 7 day road trip for only ₹19,999.")}
    )
    assert await narrate(DRAFT, wrong) == DRAFT  # the injected number is rejected


async def test_narration_falls_back_when_the_model_is_off_or_fails() -> None:
    assert await narrate(DRAFT, Llm(None)) == DRAFT
    broken, _ = llm_with({})
    assert await narrate(DRAFT, broken) == DRAFT


def test_number_grounding_normalises_formatting() -> None:
    assert narration_is_grounded("Total ₹27759 for 7 days", DRAFT)
    assert not narration_is_grounded("Total ₹27,760", DRAFT)


async def test_free_form_phrasing_becomes_the_same_request_as_the_rule_path() -> None:
    text = "Four of us want a car journey, Raipur then Banaras"
    assert parse_route_request(text, None) is None  # the rules do not read this

    llm, fake = llm_with(
        {
            RequirementsPatch: lambda _: RequirementsPatch(
                waypoints=["raipur", "Varanasi"], mode="road", travellers=4
            )
        }
    )
    request = await requirements_from_language(text, None, RouteDefaults(), llm)
    assert request is not None
    assert request.waypoints == ["Raipur", "Varanasi"]
    assert (request.mode, request.travellers, request.round_trip) == ("road", 4, False)
    assert fake.calls[0][0] == "parse_request"

    rule = parse_route_request("from Raipur to Varanasi by road, 4 people", None)
    assert rule is not None
    assert request.model_dump() == rule.model_dump() | {"days": None}


async def test_a_patch_edits_the_previous_request_and_bad_patches_are_ignored() -> None:
    previous = parse_route_request("from Raipur to Varanasi by road for 6 days", None)
    llm, _ = llm_with({RequirementsPatch: lambda _: RequirementsPatch(travellers=5, days=4)})
    edited = await requirements_from_language(
        "make it 5 of us for 4 days", previous, RouteDefaults(), llm
    )
    assert edited is not None and edited.waypoints == ["Raipur", "Varanasi"]
    assert (edited.travellers, edited.days) == (5, 4)

    empty, _ = llm_with({RequirementsPatch: lambda _: RequirementsPatch()})
    assert await requirements_from_language("hmm", None, RouteDefaults(), empty) is None
    assert await requirements_from_language("x", None, RouteDefaults(), Llm(None)) is None


async def test_intent_uses_rules_first_and_the_model_only_when_unsure() -> None:
    llm, fake = llm_with({IntentOut: lambda _: IntentOut(intent="log_expense", confidence=0.9)})
    assert await classify_intent("What is Varanasi famous for?", llm) == "guide_question"
    assert fake.calls == []  # the rules were enough
    assert await classify_intent("I shelled out a thousand on pottery", llm) == "log_expense"
    unsure, _ = llm_with({IntentOut: lambda _: IntentOut(intent="plan_trip", confidence=0.3)})
    assert await classify_intent("mumble", unsure) == "other"
    assert await classify_intent("hello there", Llm(None)) == "other"
    assert await classify_intent("plan a trip", Llm(None)) == "plan_trip"


async def test_chat_action_is_selected_as_an_allowlisted_tool() -> None:
    llm, fake = llm_with({IntentOut: lambda _: IntentOut(intent="log_expense", confidence=1)})
    selected = await select_chat_action("Please take me to Jaipur", llm, has_active_trip=False)
    assert selected is not None and selected.intent == "log_expense"
    assert fake.calls[0][0] == "action_router"
    assert "An active trip exists: no" in fake.calls[0][1]

    assert await select_chat_action("hello", Llm(None), has_active_trip=False) is None


async def test_chat_action_can_answer_a_stable_question_directly() -> None:
    llm, _ = llm_with(
        {
            ScriptedAction: lambda _: ScriptedAction(
                intent="answer", answer="Paris is the capital of France."
            )
        }
    )

    selected = await select_chat_action(
        "What is the capital of France?", llm, has_active_trip=False
    )

    assert selected is not None
    assert selected.intent == "answer"
    assert selected.answer == "Paris is the capital of France."


async def test_model_extracted_expenses_must_quote_the_users_amount() -> None:
    text = "shelled out 1,200 on pottery"
    llm, _ = llm_with(
        {
            ExpensesOut: lambda _: ExpensesOut(
                items=[
                    ExpenseItemOut(amount_inr=1200, note="Pottery"),
                    ExpenseItemOut(amount_inr=999, note="Invented"),
                ]
            )
        }
    )
    items = await expenses_from_language(text, llm)
    assert [(i.amount_inr, i.note) for i in items] == [(1200, "Pottery")]
    assert await expenses_from_language(text, Llm(None)) == []


async def test_model_calls_are_budgeted_per_run() -> None:
    llm, _ = llm_with({IntentOut: lambda _: IntentOut(intent="other", confidence=1)})
    llm = Llm(
        FakeLlm({IntentOut: lambda _: IntentOut(intent="other", confidence=1)}), max_calls_per_run=1
    )
    usage = LlmUsage()
    bind_usage(usage)
    await classify_intent("mumble", llm)
    assert (usage.calls, usage.input_tokens, usage.output_tokens) == (1, 100, 20)
    assert usage.prompt_versions == {"intent": "v2"}
    # The second call is refused, and the caller falls back instead of failing.
    assert await classify_intent("mumble again", llm) == "other"
    with pytest.raises(LlmBudgetExhausted):
        await llm.structured(  # type: ignore[arg-type]
            __import__("pathik.prompts", fromlist=["load_prompt"]).load_prompt("intent"),
            "x",
            IntentOut,
        )


@pytest.mark.parametrize(
    ("text", "kind", "amounts"),
    [
        ("Spent ₹450 on lunch and ₹200 on auto", "add", [450, 200]),
        ("paid 1.5k for the hotel on day 2", "add", [1500]),
        ("undo last expense", "undo", []),
        ("how much have I spent so far?", "show", []),
    ],
)
def test_expense_phrases(text: str, kind: str, amounts: list[float]) -> None:
    intent = detect_expense_intent(text)
    assert intent is not None and intent.kind == kind
    assert [i.amount_inr for i in intent.items] == amounts


def test_expense_phrases_keep_notes_categories_and_days() -> None:
    intent = detect_expense_intent("paid 200 for auto and 150 for chai on day 2")
    assert intent is not None
    assert [(i.note, i.category.value, i.day) for i in intent.items] == [
        ("Auto", "transport", 2),
        ("Chai", "food", 2),
    ]
    assert detect_expense_intent("I like trains") is None


def test_guides_have_citations_and_the_validator_drops_unsourced_items() -> None:
    guides = all_guides()
    assert {"varanasi", "jaipur"} <= set(guides)
    assert all(g.status == "draft" and not g.review.reviewed for g in guides.values())
    # The prototype text had unsourced items; none of them survive into what is served.
    assert any(g.dropped_items > 0 for g in guides.values())
    for g in guides.values():
        known = {c.id for c in g.citations}
        served = [*g.eat, *g.shop, *g.history_and_faith, *g.famous_for.food, *g.events]
        assert all(i.citations and set(i.citations) <= known for i in served)
    assert find_guide("Banaras") is guides["varanasi"]
    assert find_guide("Atlantis") is None

    base = guides["varanasi"]
    tampered = CityGuide.model_validate(
        base.model_dump()
        | {
            "eat": [
                GuideItem(name="Cited", why="x", citations=["c1"]),
                GuideItem(name="Uncited", why="x"),
                GuideItem(name="Bogus source", why="x", citations=["c999"]),
            ]
        }
    )
    cleaned = validate_guide(tampered)
    assert [i.name for i in cleaned.eat] == ["Cited"]
    assert cleaned.dropped_items >= 2

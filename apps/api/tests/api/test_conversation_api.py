"""The conversation graph through the HTTP API: interrupts, expenses, guides and the model."""

from pathlib import Path
from typing import Any

import pytest
from conftest import auth
from fake_llm import FakeLlm, ScriptedAction
from fake_providers import FakeGeocoder, FakePlaces, FakeProviders, FakeSacredSites
from fastapi.testclient import TestClient
from pathik.api.main import create_app
from pathik.application.language import IntentOut, NarrationOut
from pathik.domain.geo import LatLon
from pathik.domain.itinerary import StopType
from pathik.domain.route_request import RequirementsPatch
from pathik.domain.trip import GeoPlace, Place
from test_runs_api import make_settings, new_chat, read_events, send, wait_for


def app_with(
    tmp_path: Path,
    llm: FakeLlm | None = None,
    *,
    providers: FakeProviders | None = None,
    **settings: Any,
) -> TestClient:
    return TestClient(
        create_app(make_settings(tmp_path, **settings), providers or FakeProviders(), llm)
    )


def signed_in(api: TestClient) -> dict[str, str]:
    return auth(api.post("/v1/auth/guest").json()["access_token"])


def last_reply(api: TestClient, headers: dict[str, str], chat_id: str) -> dict[str, Any]:
    items = api.get(f"/v1/chats/{chat_id}/messages", headers=headers).json()["items"]
    reply: dict[str, Any] = next(m for m in reversed(items) if m["role"] == "assistant")
    return reply


def test_a_vague_request_pauses_with_a_form_and_resumes_into_a_plan(tmp_path: Path) -> None:
    with app_with(tmp_path) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "plan a trip")
        run = wait_for(api, headers, chat_id, started["run_id"], until="awaiting_input")
        assert run["status"] == "awaiting_input"
        pending = run["pending_interrupt"]
        assert pending["type"] == "clarify" and pending["round"] == 1
        assert [q["id"] for q in pending["questions"]][:2] == ["origin", "destination"]

        events = read_events(api, headers, chat_id, started["run_id"])
        assert [e[1] for e in events[-2:]] == ["interrupt.clarify", "run.completed"]
        assert events[-1][2]["status"] == "awaiting_input"
        assert events[-2][2]["interrupt_id"] == pending["interrupt_id"]
        # The assistant message stays open while the question is pending.
        assert last_reply(api, headers, chat_id)["status"] == "streaming"

        resume = f"/v1/chats/{chat_id}/runs/{started['run_id']}/resume"
        wrong_id = {"interrupt_id": "nope", "type": "clarify", "answers": {}}
        assert (
            api.post(resume, json=wrong_id, headers=headers).json()["code"] == "interrupt_mismatch"
        )
        wrong_type = {"interrupt_id": pending["interrupt_id"], "type": "approval", "answers": {}}
        assert api.post(resume, json=wrong_type, headers=headers).status_code == 409
        missing = {
            "interrupt_id": pending["interrupt_id"],
            "type": "clarify",
            "answers": {"origin": "Raipur"},
        }
        assert api.post(resume, json=missing, headers=headers).json()["code"] == "invalid_answers"

        answer = {
            "interrupt_id": pending["interrupt_id"],
            "type": "clarify",
            "answers": {"origin": "raipur", "destination": "varanasi", "days": 4, "mode": "train"},
        }
        accepted = api.post(resume, json=answer, headers=headers)
        assert accepted.status_code == 202 and accepted.json()["status"] == "running"
        done = wait_for(api, headers, chat_id, started["run_id"])
        assert done["status"] == "completed" and done["pending_interrupt"] is None

        events = read_events(api, headers, chat_id, started["run_id"])
        kinds = [e[1] for e in events]
        assert kinds.count("run.completed") == 2  # paused, then finished
        assert [e[0] for e in events] == list(range(1, len(events) + 1))
        assert kinds[-1] == "run.completed" and events[-1][2]["status"] == "completed"
        reply = last_reply(api, headers, chat_id)
        assert reply["status"] == "complete" and reply["artifact"]["mode"] == "train"
        assert reply["artifact"]["days"] == 4

        again = api.post(resume, json=answer, headers=headers)
        assert again.status_code == 409 and again.json()["code"] == "interrupt_expired"


def test_a_paused_run_survives_a_restart(tmp_path: Path) -> None:
    with app_with(tmp_path) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "plan a trip")
        pending = wait_for(api, headers, chat_id, started["run_id"], until="awaiting_input")[
            "pending_interrupt"
        ]
    # A brand new process: only the database and the checkpoint file remain.
    with app_with(tmp_path) as api:
        resume = f"/v1/chats/{chat_id}/runs/{started['run_id']}/resume"
        answer = {
            "interrupt_id": pending["interrupt_id"],
            "type": "clarify",
            "answers": {"origin": "Raipur", "destination": "Varanasi", "mode": "train", "days": 3},
        }
        assert api.post(resume, json=answer, headers=headers).status_code == 202
        assert wait_for(api, headers, chat_id, started["run_id"])["status"] == "completed"
        assert last_reply(api, headers, chat_id)["artifact"]["mode"] == "train"


def test_city_only_request_uses_llm_action_before_local_planning(tmp_path: Path) -> None:
    center = GeoPlace("nominatim:hyderabad", "Hyderabad", 17.385, 78.4867, "Telangana")
    providers = FakeProviders(
        geocoder=FakeGeocoder(named_places={"hyderabad": center}),
        places=FakePlaces(),
    )
    providers.places.items.extend(
        FakePlaces._place(
            9100 + index,
            f"Hyderabad Sight {index}",
            LatLon(center.lat + index * 0.005, center.lon + index * 0.005),
            "sight",
            10 - index,
        )
        for index in range(1, 7)
    )
    llm = FakeLlm({IntentOut: lambda _: IntentOut(intent="plan_trip", confidence=1.0)})
    with app_with(tmp_path, llm, providers=providers) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "plan 2 days trip to explore city Hyderabad")
        run = wait_for(api, headers, chat_id, started["run_id"])

        assert run["status"] == "completed"
        artifact = last_reply(api, headers, chat_id)["artifact"]
        assert artifact["mode"] == "local"
        assert artifact["days"] == 2
        assert artifact["stops"] > 2
        assert "starting point and a destination" not in last_reply(api, headers, chat_id)["text"]
        assert llm.calls[0][0] == "action_router"


def test_explicit_city_correction_replans_even_if_llm_selects_other(tmp_path: Path) -> None:
    cities = {
        "bengaluru": GeoPlace("nominatim:bengaluru", "Bengaluru", 12.9716, 77.5946, "Karnataka"),
        "hyderabad": GeoPlace("nominatim:hyderabad", "Hyderabad", 17.385, 78.4867, "Telangana"),
    }

    def select_action(user: str) -> IntentOut:
        intent = "other" if "asked about hyderabad" in user.casefold() else "plan_trip"
        return IntentOut(intent=intent, confidence=1.0)

    providers = FakeProviders(geocoder=FakeGeocoder(named_places=cities))
    llm = FakeLlm({IntentOut: select_action})
    with app_with(tmp_path, llm, providers=providers) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        initial = send(api, headers, chat_id, "Explore Bengaluru")
        wait_for(api, headers, chat_id, initial["run_id"])

        correction = send(
            api,
            headers,
            chat_id,
            "I asked about Hyderabad why are you planning for Bengaluru",
        )
        wait_for(api, headers, chat_id, correction["run_id"])
        reply = last_reply(api, headers, chat_id)
        artifact = api.get(f"/v1/artifacts/{reply['artifact']['id']}", headers=headers).json()

        assert artifact["requirements"]["waypoints"] == ["Hyderabad", "Hyderabad"]
        assert "couldn't tell what to change" not in reply["text"].casefold()


def test_sending_a_new_message_abandons_the_pending_question(tmp_path: Path) -> None:
    with app_with(tmp_path) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        first = send(api, headers, chat_id, "plan a trip")
        wait_for(api, headers, chat_id, first["run_id"], until="awaiting_input")
        second = send(api, headers, chat_id, "from Raipur to Varanasi by train for 3 days")
        assert wait_for(api, headers, chat_id, second["run_id"])["status"] == "completed"
        old = api.get(f"/v1/chats/{chat_id}/runs/{first['run_id']}", headers=headers).json()
        assert old["status"] == "cancelled" and old["pending_interrupt"] is None


def test_without_answers_after_two_rounds_it_stops_asking(tmp_path: Path) -> None:
    with app_with(tmp_path) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "plan a trip")
        for round_number in (1, 2):
            run = wait_for(api, headers, chat_id, started["run_id"], until="awaiting_input")
            assert run["pending_interrupt"]["round"] == round_number
            body = {
                "interrupt_id": run["pending_interrupt"]["interrupt_id"],
                "type": "clarify",
                "answers": {"origin": "Raipur", "destination": "Raipur"},  # not a trip
            }
            assert (
                api.post(
                    f"/v1/chats/{chat_id}/runs/{started['run_id']}/resume",
                    json=body,
                    headers=headers,
                ).status_code
                == 202
            )
        assert wait_for(api, headers, chat_id, started["run_id"])["status"] == "completed"
        assert "still need a starting point" in last_reply(api, headers, chat_id)["text"]


def test_free_form_language_uses_the_model_and_records_usage(tmp_path: Path) -> None:
    llm = FakeLlm(
        {
            IntentOut: lambda _: IntentOut(intent="plan_trip", confidence=0.9),
            RequirementsPatch: lambda _: RequirementsPatch(
                waypoints=["Raipur", "Varanasi"], mode="train", days=3, travellers=4
            ),
            NarrationOut: lambda _: NarrationOut(text="A 3 day train trip. Costs are estimates."),
        }
    )
    with app_with(tmp_path, llm) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "Four of us want a car journey, Raipur then Banaras")
        run = wait_for(api, headers, chat_id, started["run_id"])
        assert run["status"] == "completed"
        assert run["usage"] == {"llm_calls": 3, "input_tokens": 300, "output_tokens": 60}
        reply = last_reply(api, headers, chat_id)
        # The wrong number is not allowed, but this narration only used numbers from the draft.
        assert reply["artifact"]["mode"] == "train"
        artifact = api.get(f"/v1/artifacts/{reply['artifact']['id']}", headers=headers).json()
        assert artifact["requirements"]["travellers"] == 4
        assert artifact["provenance"]["prompt_versions"] == {
            "action_router": "v3",
            "parse_request": "v3",
            "narrate": "v1",
        }


def test_region_only_follow_up_replans_without_out_of_region_must_visit_stops(
    tmp_path: Path,
) -> None:
    providers = FakeProviders(
        geocoder=FakeGeocoder(
            named_places={
                "udaipur": GeoPlace("nominatim:udaipur", "Udaipur", 24.5854, 73.7125, "Rajasthan")
            }
        )
    )
    with app_with(tmp_path, providers=providers, llm_enabled=False) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        first = send(
            api,
            headers,
            chat_id,
            "from Jaipur to Udaipur by train for 3 days; include sacred sites like Khatu Shyam",
        )
        wait_for(api, headers, chat_id, first["run_id"])

        correction = send(
            api,
            headers,
            chat_id,
            "If I am saving only to include places in Rajasthan "
            "why are you including places in UP?",
        )
        wait_for(api, headers, chat_id, correction["run_id"])
        reply = last_reply(api, headers, chat_id)
        artifact = api.get(f"/v1/artifacts/{reply['artifact']['id']}", headers=headers).json()

        assert artifact["requirements"]["region_scope"] == "Rajasthan"
        stops = [stop for day in artifact["itinerary"]["days"] for stop in day["stops"]]
        assert any(stop["name"] == "Khatu Shyam Ji Temple" for stop in stops)
        assert not any(stop["coordinate"]["longitude"] > 80 for stop in stops)


def test_model_selected_chat_action_controls_graph_routing(tmp_path: Path) -> None:
    llm = FakeLlm({IntentOut: lambda _: IntentOut(intent="log_expense", confidence=1)})
    with app_with(tmp_path, llm) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "What is Jaipur famous for?")
        assert wait_for(api, headers, chat_id, started["run_id"])["status"] == "completed"
        reply = last_reply(api, headers, chat_id)
        assert reply["guide_card"] is None
        assert "couldn't find an amount" in reply["text"]
        assert api.get(f"/v1/chats/{chat_id}/expenses", headers=headers).json()["items"] == []


def test_model_answers_a_stable_question_without_running_a_tool_workflow(tmp_path: Path) -> None:
    llm = FakeLlm(
        {
            ScriptedAction: lambda _: ScriptedAction(
                intent="answer", answer="Paris is the capital of France."
            )
        }
    )
    with app_with(tmp_path, llm) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "What is the capital of France?")
        run = wait_for(api, headers, chat_id, started["run_id"])
        reply = last_reply(api, headers, chat_id)

        assert run["status"] == "completed"
        assert run["usage"]["llm_calls"] == 1
        assert reply["text"] == "Paris is the capital of France."
        assert reply["artifact"] is None


def test_a_narration_with_an_invented_number_is_replaced_by_the_template(tmp_path: Path) -> None:
    llm = FakeLlm({NarrationOut: lambda _: NarrationOut(text="A bargain at only ₹4,321!")})
    with app_with(tmp_path, llm) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "from Raipur to Varanasi by train for 3 days")
        wait_for(api, headers, chat_id, started["run_id"])
        text = last_reply(api, headers, chat_id)["text"]
        assert "bargain" not in text and "Estimated cost" in text


def test_the_product_works_with_the_model_switched_off(tmp_path: Path) -> None:
    with app_with(tmp_path, llm_enabled=False) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "from Raipur to Varanasi by train for 3 days")
        run = wait_for(api, headers, chat_id, started["run_id"])
        assert run["status"] == "completed" and run["usage"] == {
            "llm_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }


def test_chat_expenses_are_logged_on_the_server_with_cards_and_budget(tmp_path: Path) -> None:
    with app_with(tmp_path) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        plan = send(
            api, headers, chat_id, "from Raipur to Varanasi by train for 3 days, budget 30000"
        )
        wait_for(api, headers, chat_id, plan["run_id"])

        logged = send(api, headers, chat_id, "Spent ₹450 on lunch and ₹200 on auto")
        assert wait_for(api, headers, chat_id, logged["run_id"])["status"] == "completed"
        reply = last_reply(api, headers, chat_id)
        assert reply["expense_card"] == {"total": 650, "count": 2}
        assert reply["text"].startswith("Logged ₹450 for lunch, ₹200 for auto (Food, Transport).")
        assert "of ₹30,000" in reply["text"]
        kinds = [e[1] for e in read_events(api, headers, chat_id, logged["run_id"])]
        assert "expense.logged" in kinds

        expenses = api.get(f"/v1/chats/{chat_id}/expenses", headers=headers).json()
        assert [e["source"] for e in expenses["items"]] == ["chat", "chat"]
        assert expenses["summary"]["total_inr"] == 650

        undo = send(api, headers, chat_id, "undo last expense")
        wait_for(api, headers, chat_id, undo["run_id"])
        assert last_reply(api, headers, chat_id)["expense_card"] == {"total": 450, "count": 1}

        show = send(api, headers, chat_id, "how much have I spent?")
        wait_for(api, headers, chat_id, show["run_id"])
        assert "I've opened the breakdown" in last_reply(api, headers, chat_id)["text"]


def test_expense_messages_without_data_get_a_helpful_answer(tmp_path: Path) -> None:
    with app_with(tmp_path) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        for text, expected in (
            ("undo last expense", "no expenses to remove"),
            ("show my expenses", "haven't logged any expenses"),
        ):
            started = send(api, headers, chat_id, text)
            wait_for(api, headers, chat_id, started["run_id"])
            assert expected in last_reply(api, headers, chat_id)["text"]


def test_guide_questions_return_the_guide_card_and_an_event(tmp_path: Path) -> None:
    with app_with(tmp_path) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "What is Varanasi famous for?")
        wait_for(api, headers, chat_id, started["run_id"])
        reply = last_reply(api, headers, chat_id)
        assert reply["guide_card"] == {"id": "varanasi", "name": "Varanasi"}
        assert "draft" in reply["text"] and "Banarasi" in reply["text"]
        guide = [
            e for e in read_events(api, headers, chat_id, started["run_id"]) if e[1] == "guide"
        ]
        assert guide[0][2] == {"city_id": "varanasi", "name": "Varanasi", "status": "ready"}

        other = send(api, headers, chat_id, "What is Delhi famous for?")
        wait_for(api, headers, chat_id, other["run_id"])
        assert (
            "only have city guides for Varanasi and Jaipur"
            in last_reply(api, headers, chat_id)["text"]
        )


@pytest.mark.parametrize("prompt", ["Best food and shopping in Jaipur"])
def test_guide_questions_name_their_city(tmp_path: Path, prompt: str) -> None:
    with app_with(tmp_path) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, prompt)
        wait_for(api, headers, chat_id, started["run_id"])
        assert last_reply(api, headers, chat_id)["guide_card"]["id"] == "jaipur"


def test_sacred_site_question_searches_the_named_region_not_the_active_trip(
    tmp_path: Path,
) -> None:
    site = Place(
        page_id=123456,
        title="Example Rajasthan Temple",
        description="Hindu temple (OpenStreetMap)",
        lat=26.0,
        lon=75.0,
        kind=StopType.TEMPLE,
        score=11,
        url="https://www.openstreetmap.org/node/123456",
        source_id="osm:node/123456",
    )
    providers = FakeProviders(sacred_sites=FakeSacredSites(regions={"Rajasthan": [site]}))

    def select_action(user: str) -> IntentOut:
        selected = "plan_trip" if "plan a trip" in user.lower() else "guide_question"
        return IntentOut(intent=selected, confidence=1)

    llm = FakeLlm({IntentOut: select_action})
    with app_with(tmp_path, llm, providers=providers) as api:
        headers = signed_in(api)
        chat_id = new_chat(api, headers)
        started = send(
            api, headers, chat_id, "Plan a trip from Raipur to Jaipur by train for 3 days"
        )
        wait_for(api, headers, chat_id, started["run_id"])

        started = send(
            api,
            headers,
            chat_id,
            "What are famous temples, Jyotirlinga, tirth or dham nhi Rajasthan to visit?",
        )
        wait_for(api, headers, chat_id, started["run_id"])
        reply = last_reply(api, headers, chat_id)

        assert "Example Rajasthan Temple" in reply["text"]
        assert "Rajasthan" in reply["text"]
        assert "Pink City" not in reply["text"]
        assert "https://www.openstreetmap.org/node/123456" in reply["text"]

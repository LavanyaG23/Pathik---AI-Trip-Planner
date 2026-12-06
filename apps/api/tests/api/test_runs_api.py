import threading
import time
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from conftest import auth, run_in_app
from fake_providers import FakeProviders, FakeRouter
from fastapi.testclient import TestClient
from pathik.adapters.db.models import RunEventRow, RunRow
from pathik.api.main import create_app
from pathik.core.config import Settings
from pathik.core.ids import utcnow
from pathik.domain.geo import LatLon
from pathik.domain.trip import RoutedLeg
from pydantic import SecretStr
from sqlalchemy import delete, func, select, update

ROAD_PROMPT = "Plan a trip from Raipur to Varanasi by road for 7 days and include must visit stops"


class GatedRouter(FakeRouter):
    """A router that blocks until the test opens the gate, to catch a run mid-flight."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = threading.Event()
        self.entered = threading.Event()

    async def overview(self, start: LatLon, end: LatLon) -> RoutedLeg:
        import asyncio

        self.entered.set()
        await asyncio.to_thread(self.gate.wait, 10)
        return await super().overview(start, end)


def make_settings(tmp_path: Any, **overrides: Any) -> Settings:
    return Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'runs.db'}",
        log_level="WARNING",
        guest_jwt_secret=SecretStr("test-guest-secret-0123456789-0123456789"),
        stream_delay_seconds=0,
        llm_enabled=overrides.pop("llm_enabled", False),
        **overrides,
    )


@pytest.fixture
def providers() -> FakeProviders:
    return FakeProviders()


@pytest.fixture
def api(tmp_path: Any, providers: FakeProviders) -> Iterator[TestClient]:
    with TestClient(create_app(make_settings(tmp_path), providers)) as client:
        yield client


@pytest.fixture
def user(api: TestClient) -> dict[str, Any]:
    body = api.post("/v1/auth/guest").json()
    return {"id": body["user"]["id"], "headers": auth(body["access_token"])}


def new_chat(api: TestClient, headers: dict[str, str]) -> str:
    chat_id: str = api.post("/v1/chats", headers=headers).json()["id"]
    return chat_id


def send(
    api: TestClient, headers: dict[str, str], chat_id: str, text: str, **extra: Any
) -> dict[str, Any]:
    response = api.post(
        f"/v1/chats/{chat_id}/messages", json={"text": text, **extra}, headers=headers
    )
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def wait_for(
    api: TestClient,
    headers: dict[str, str],
    chat_id: str,
    run_id: str,
    until: str | None = None,
) -> dict[str, Any]:
    """Poll until the run leaves ``running`` (or reaches the named status)."""
    for _ in range(200):
        run: dict[str, Any] = api.get(f"/v1/chats/{chat_id}/runs/{run_id}", headers=headers).json()
        if run["status"] == until or (until is None and run["status"] != "running"):
            return run
        time.sleep(0.05)
    raise AssertionError("the run did not finish")


def read_events(
    api: TestClient, headers: dict[str, str], chat_id: str, run_id: str, **extra: str
) -> list[tuple[int, str, dict[str, Any]]]:
    import json

    events: list[tuple[int, str, dict[str, Any]]] = []
    with api.stream(
        "GET", f"/v1/chats/{chat_id}/runs/{run_id}/events", headers={**headers, **extra}
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        seq, kind = 0, ""
        for line in response.iter_lines():
            if line.startswith("id: "):
                seq = int(line[4:])
            elif line.startswith("event: "):
                kind = line[7:]
            elif line.startswith("data: "):
                events.append((seq, kind, json.loads(line[6:])))
    return events


def test_a_road_trip_is_planned_stored_and_streamed(api: TestClient, user: dict[str, Any]) -> None:
    headers = user["headers"]
    chat_id = new_chat(api, headers)
    started = send(api, headers, chat_id, ROAD_PROMPT)

    assert started["events_url"] == f"/v1/chats/{chat_id}/runs/{started['run_id']}/events"
    assert started["user_message"]["role"] == "user"
    assert started["user_message"]["text"] == ROAD_PROMPT

    run = wait_for(api, headers, chat_id, started["run_id"])
    assert run["status"] == "completed"
    assert run["error"] is None

    events = read_events(api, headers, chat_id, started["run_id"])
    assert [e[0] for e in events] == list(range(1, len(events) + 1))
    kinds = [e[1] for e in events]
    assert kinds[0] == "run.started"
    assert kinds[-1] == "run.completed"
    assert events[-1][2] == {
        "status": "completed",
        "message_id": started["assistant_message_id"],
    }
    step_ids = [e[2]["id"] for e in events if e[1] == "step" and e[2]["status"] == "running"]
    assert step_ids == [
        "geocode", "route", "compare", "nights", "hotels", "places", "legs", "validate",
    ]  # fmt: skip
    assert kinds.index("artifact") < kinds.index("text.delta")
    streamed = "".join(e[2]["delta"] for e in events if e[1] == "text.delta")
    assert "Raipur → Varanasi by road, 7 days for 2 travellers." in streamed
    assert "Estimated cost" in streamed

    artifact_id = next(e[2]["artifact"]["id"] for e in events if e[1] == "artifact")
    full = api.get(f"/v1/artifacts/{artifact_id}", headers=headers)
    assert full.status_code == 200
    assert full.headers["etag"]
    artifact = full.json()
    assert artifact["kind"] == "trip" and artifact["version"] == 1
    assert artifact["chat_id"] == chat_id
    assert len(artifact["itinerary"]["days"]) == 7
    assert artifact["requirements"]["mode"] == "road"
    assert artifact["validation"]["status"] == "valid"
    assert artifact["extras"]["total_inr"] == sum(
        c["amount_inr"] for c in artifact["extras"]["costs"]
    )
    assert "options" in artifact["extras"] and "city_hotels" in artifact["extras"]
    assert all("from" in leg for opt in artifact["extras"]["options"] for leg in opt["legs"])

    messages = api.get(f"/v1/chats/{chat_id}/messages", headers=headers).json()["items"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    reply = messages[1]
    assert reply["status"] == "complete" and reply["run_id"] == started["run_id"]
    assert reply["text"] == streamed
    assert [s["status"] for s in reply["steps"]] == ["done"] * 8
    assert reply["artifact"]["id"] == artifact_id and reply["artifact"]["days"] == 7

    chat = api.get(f"/v1/chats/{chat_id}", headers=headers).json()
    assert chat["state"]["active_artifact_id"] == artifact_id
    assert chat["state"]["budget_inr"] == artifact["itinerary"]["budget_inr"]
    assert chat["message_count"] == 2
    assert chat["title"].startswith("Plan a trip from Raipur")

    listed = api.get(f"/v1/chats/{chat_id}/artifacts", headers=headers).json()
    assert [a["id"] for a in listed["items"]] == [artifact_id]
    assert listed["next_cursor"] is None


def test_chats_with_plans_appear_in_history_without_expenses(
    api: TestClient, user: dict[str, Any]
) -> None:
    headers = user["headers"]
    chat_id = new_chat(api, headers)
    started = send(api, headers, chat_id, "from Raipur to Varanasi by train for 3 days")
    wait_for(api, headers, chat_id, started["run_id"])
    ids = [c["id"] for c in api.get("/v1/chats", headers=headers).json()["items"]]
    assert ids == [chat_id]


def test_event_stream_resumes_after_last_event_id(api: TestClient, user: dict[str, Any]) -> None:
    headers = user["headers"]
    chat_id = new_chat(api, headers)
    started = send(api, headers, chat_id, "from Raipur to Varanasi by train for 3 days")
    wait_for(api, headers, chat_id, started["run_id"])

    everything = read_events(api, headers, chat_id, started["run_id"])
    cut = everything[4][0]
    resumed = read_events(api, headers, chat_id, started["run_id"], **{"Last-Event-ID": str(cut)})
    assert [e[0] for e in resumed] == [e[0] for e in everything if e[0] > cut]
    assert resumed[-1][1] == "run.completed"


def test_the_stream_can_be_opened_while_the_run_is_in_flight(
    tmp_path: Any, providers: FakeProviders
) -> None:
    router = GatedRouter()
    providers.router = router
    with TestClient(create_app(make_settings(tmp_path), providers)) as api:
        body = api.post("/v1/auth/guest").json()
        headers = auth(body["access_token"])
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "from Raipur to Varanasi by train for 3 days")
        assert router.entered.wait(5)
        threading.Timer(0.3, router.gate.set).start()
        events = read_events(api, headers, chat_id, started["run_id"])
        assert events[0][1] == "run.started"
        assert events[-1][1] == "run.completed"


def test_one_run_per_chat_and_cancelling_frees_the_chat(
    tmp_path: Any, providers: FakeProviders
) -> None:
    router = GatedRouter()
    providers.router = router
    with TestClient(create_app(make_settings(tmp_path), providers)) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "from Raipur to Varanasi by train for 3 days")
        assert router.entered.wait(5)

        busy = api.post(f"/v1/chats/{chat_id}/messages", json={"text": "hello"}, headers=headers)
        assert busy.status_code == 409
        assert busy.json()["code"] == "run_in_progress"

        cancelled = api.post(
            f"/v1/chats/{chat_id}/runs/{started['run_id']}/cancel", headers=headers
        )
        assert cancelled.status_code == 202
        assert cancelled.json()["status"] == "cancelled"
        again = api.post(f"/v1/chats/{chat_id}/runs/{started['run_id']}/cancel", headers=headers)
        assert again.status_code == 202 and again.json()["status"] == "cancelled"

        events = read_events(api, headers, chat_id, started["run_id"])
        assert events[-1][1:] == (
            "run.completed",
            {"status": "cancelled", "message_id": started["assistant_message_id"]},
        )
        messages = api.get(f"/v1/chats/{chat_id}/messages", headers=headers).json()["items"]
        assert messages[-1]["status"] == "cancelled"
        assert messages[-1]["artifact"] is None

        router.gate.set()
        ok = send(api, headers, chat_id, "from Raipur to Varanasi by train for 3 days")
        assert wait_for(api, headers, chat_id, ok["run_id"])["status"] == "completed"


def test_choosing_a_mode_turns_the_comparison_into_a_plan(
    api: TestClient, user: dict[str, Any]
) -> None:
    headers = user["headers"]
    chat_id = new_chat(api, headers)
    first = send(api, headers, chat_id, "Plan my trip from raipur to jaipur and back to delhi")
    wait_for(api, headers, chat_id, first["run_id"])
    options = api.get(f"/v1/chats/{chat_id}/artifacts", headers=headers).json()["items"][0]
    assert options["kind"] == "options" and options["mode"] is None
    text = api.get(f"/v1/chats/{chat_id}/messages", headers=headers).json()["items"][1]["text"]
    assert "Cheapest:" in text and "Hotels to consider:" in text

    second = send(
        api,
        headers,
        chat_id,
        "go by train",
        action={"type": "select_mode", "mode": "train", "options_artifact_id": options["id"]},
    )
    wait_for(api, headers, chat_id, second["run_id"])
    items = api.get(f"/v1/chats/{chat_id}/artifacts", headers=headers).json()["items"]
    assert [a["kind"] for a in items] == ["trip", "options"]  # newest first
    plan = api.get(f"/v1/artifacts/{items[0]['id']}", headers=headers).json()
    assert plan["requirements"]["waypoints"] == ["Raipur", "Jaipur", "Delhi"]
    assert plan["requirements"]["mode"] == "train"
    assert plan["extras"]["mode"] == "train"


def test_text_edits_apply_to_the_latest_plan(api: TestClient, user: dict[str, Any]) -> None:
    headers = user["headers"]
    chat_id = new_chat(api, headers)
    first = send(api, headers, chat_id, "from Raipur to Varanasi by road for 6 days")
    wait_for(api, headers, chat_id, first["run_id"])
    second = send(api, headers, chat_id, "mileage 20 and 4 people")
    wait_for(api, headers, chat_id, second["run_id"])

    newest = api.get(f"/v1/chats/{chat_id}/artifacts", headers=headers).json()["items"][0]
    plan = api.get(f"/v1/artifacts/{newest['id']}", headers=headers).json()
    assert plan["requirements"]["mileage_kmpl"] == 20
    assert plan["requirements"]["travellers"] == 4
    assert plan["requirements"]["waypoints"] == ["Raipur", "Varanasi"]
    reply = api.get(f"/v1/chats/{chat_id}/messages", headers=headers).json()["items"][-1]
    assert reply["text"].startswith("Updated: Raipur → Varanasi by road")


def test_preference_actions_change_the_current_plan(api: TestClient, user: dict[str, Any]) -> None:
    headers = user["headers"]
    chat_id = new_chat(api, headers)
    first = send(api, headers, chat_id, "from Raipur to Varanasi by road for 6 days")
    wait_for(api, headers, chat_id, first["run_id"])
    second = send(
        api,
        headers,
        chat_id,
        "petrol 110",
        action={"type": "set_preferences", "fuel_price_inr": 110},
    )
    wait_for(api, headers, chat_id, second["run_id"])
    newest = api.get(f"/v1/chats/{chat_id}/artifacts", headers=headers).json()["items"][0]
    plan = api.get(f"/v1/artifacts/{newest['id']}", headers=headers).json()
    assert plan["requirements"]["fuel_price_inr"] == 110


def test_actions_without_a_trip_are_answered_politely(
    api: TestClient, user: dict[str, Any]
) -> None:
    headers = user["headers"]
    chat_id = new_chat(api, headers)
    started = send(
        api, headers, chat_id, "by train", action={"type": "select_mode", "mode": "train"}
    )
    assert wait_for(api, headers, chat_id, started["run_id"])["status"] == "completed"
    reply = api.get(f"/v1/chats/{chat_id}/messages", headers=headers).json()["items"][-1]
    assert "no trip to apply that to yet" in reply["text"]
    assert reply["artifact"] is None


def test_unknown_places_and_other_text_get_helpful_replies(
    api: TestClient, user: dict[str, Any]
) -> None:
    headers = user["headers"]
    chat_id = new_chat(api, headers)
    lost = send(api, headers, chat_id, "from Atlantis to Varanasi by road")
    assert wait_for(api, headers, chat_id, lost["run_id"])["status"] == "completed"
    chatter = send(api, headers, chat_id, "hello there")
    wait_for(api, headers, chat_id, chatter["run_id"])

    replies = [
        m for m in api.get(f"/v1/chats/{chat_id}/messages", headers=headers).json()["items"]
        if m["role"] == "assistant"
    ]  # fmt: skip
    assert "couldn't find “Atlantis”" in replies[0]["text"]
    assert replies[0]["artifact"] is None
    assert "Happy to plan that." in replies[1]["text"]
    warning = [e for e in read_events(api, headers, chat_id, lost["run_id"]) if e[1] == "warning"]
    assert warning and warning[0][2]["code"] == "planning_failed"


def test_a_crashing_planner_fails_the_run_cleanly(tmp_path: Any, providers: FakeProviders) -> None:
    class Exploding(FakeRouter):
        async def overview(self, start: LatLon, end: LatLon) -> RoutedLeg:
            raise RuntimeError("boom")

    providers.router = Exploding()
    with TestClient(create_app(make_settings(tmp_path), providers)) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "from Raipur to Varanasi by road")
        run = wait_for(api, headers, chat_id, started["run_id"])
        assert run["status"] == "failed"
        assert run["error"]["code"] == "internal_error"
        events = read_events(api, headers, chat_id, started["run_id"])
        assert [e[1] for e in events[-2:]] == ["error", "run.completed"]
        reply = api.get(f"/v1/chats/{chat_id}/messages", headers=headers).json()["items"][-1]
        assert reply["status"] == "failed"
        # The chat is usable again afterwards.
        providers.router = FakeRouter()
        again = send(api, headers, chat_id, "from Raipur to Varanasi by train")
        assert wait_for(api, headers, chat_id, again["run_id"])["status"] == "completed"


def test_idempotent_sends_start_one_run(api: TestClient, user: dict[str, Any]) -> None:
    headers = {**user["headers"], "Idempotency-Key": "abc-123"}
    chat_id = new_chat(api, headers)
    body = {"text": "from Raipur to Varanasi by train for 3 days"}
    first = api.post(f"/v1/chats/{chat_id}/messages", json=body, headers=headers)
    second = api.post(f"/v1/chats/{chat_id}/messages", json=body, headers=headers)
    assert first.status_code == second.status_code == 202
    assert first.json()["run_id"] == second.json()["run_id"]
    wait_for(api, user["headers"], chat_id, first.json()["run_id"])
    messages = api.get(f"/v1/chats/{chat_id}/messages", headers=user["headers"]).json()["items"]
    assert len(messages) == 2


def test_validation_and_limits(api: TestClient, user: dict[str, Any]) -> None:
    headers = user["headers"]
    chat_id = new_chat(api, headers)
    url = f"/v1/chats/{chat_id}/messages"
    assert api.post(url, json={"text": ""}, headers=headers).status_code == 422
    assert api.post(url, json={"text": "x" * 4001}, headers=headers).json()["code"] == (
        "message_too_long"
    )
    bad_action = {"type": "select_mode", "mode": "teleport"}
    assert (
        api.post(url, json={"text": "go", "action": bad_action}, headers=headers).status_code == 422
    )
    assert api.post(url, json={"text": "hi"}).status_code == 401


def test_other_users_cannot_see_runs_artifacts_or_chats(
    api: TestClient, user: dict[str, Any]
) -> None:
    headers = user["headers"]
    chat_id = new_chat(api, headers)
    started = send(api, headers, chat_id, "from Raipur to Varanasi by train for 3 days")
    wait_for(api, headers, chat_id, started["run_id"])
    artifact_id = api.get(f"/v1/chats/{chat_id}/artifacts", headers=headers).json()["items"][0][
        "id"
    ]

    intruder = auth(api.post("/v1/auth/guest").json()["access_token"])
    run_url = f"/v1/chats/{chat_id}/runs/{started['run_id']}"
    for method, url in (
        ("GET", run_url),
        ("POST", f"{run_url}/cancel"),
        ("GET", f"{run_url}/events"),
        ("GET", f"/v1/chats/{chat_id}/artifacts"),
        ("GET", f"/v1/artifacts/{artifact_id}"),
    ):
        assert api.request(method, url, headers=intruder).status_code == 404, url
    assert (
        api.post(f"/v1/chats/{chat_id}/messages", json={"text": "hi"}, headers=intruder).status_code
        == 404
    )
    missing = api.get(f"/v1/chats/{chat_id}/runs/run_nope", headers=headers)
    assert missing.status_code == 404 and missing.json()["code"] == "run_not_found"


def test_preferences_round_trip_and_seed_new_plans(api: TestClient, user: dict[str, Any]) -> None:
    headers = user["headers"]
    assert api.get("/v1/me/preferences", headers=headers).json() == {
        "travellers": 2,
        "mileage_kmpl": 15,
        "fuel_price_inr": 100,
        "drive_hours_per_day": 6,
        "hotel_budget_inr": None,
        "home_city": None,
    }
    saved = {
        "travellers": 5,
        "mileage_kmpl": 12,
        "fuel_price_inr": 105,
        "drive_hours_per_day": 8,
        "hotel_budget_inr": 3000,
        "home_city": "Raipur",
    }
    assert api.put("/v1/me/preferences", json=saved, headers=headers).json() == saved
    assert api.get("/v1/me/preferences", headers=headers).json() == saved
    assert (
        api.put("/v1/me/preferences", json={"travellers": 99}, headers=headers).status_code == 422
    )

    chat_id = new_chat(api, headers)
    started = send(api, headers, chat_id, "from Raipur to Varanasi by road for 6 days")
    wait_for(api, headers, chat_id, started["run_id"])
    item = api.get(f"/v1/chats/{chat_id}/artifacts", headers=headers).json()["items"][0]
    requirements = api.get(f"/v1/artifacts/{item['id']}", headers=headers).json()["requirements"]
    assert (requirements["travellers"], requirements["mileage_kmpl"]) == (5, 12)
    assert (requirements["fuel_price_inr"], requirements["drive_hours_per_day"]) == (105, 8)


def test_deleting_a_chat_stops_its_run(tmp_path: Any, providers: FakeProviders) -> None:
    router = GatedRouter()
    providers.router = router
    with TestClient(create_app(make_settings(tmp_path), providers)) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        chat_id = new_chat(api, headers)
        send(api, headers, chat_id, "from Raipur to Varanasi by train for 3 days")
        assert router.entered.wait(5)
        assert api.delete(f"/v1/chats/{chat_id}", headers=headers).status_code == 204
        assert api.get(f"/v1/chats/{chat_id}", headers=headers).status_code == 404
        router.gate.set()


def test_restart_recovery_fails_runs_that_stopped_heartbeating(
    tmp_path: Any, providers: FakeProviders
) -> None:
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings, providers)) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        chat_id = new_chat(api, headers)
        started = send(api, headers, chat_id, "from Raipur to Varanasi by train for 3 days")
        wait_for(api, headers, chat_id, started["run_id"])

        # Pretend the process died mid-run: no closing event, status running, an old heartbeat.
        async def orphan() -> None:
            async with api.app.state.db.session_factory() as session:  # type: ignore[attr-defined]
                await session.execute(
                    delete(RunEventRow).where(
                        RunEventRow.run_id == started["run_id"],
                        RunEventRow.type == "run.completed",
                    )
                )
                last = (
                    await session.execute(
                        select(func.max(RunEventRow.seq)).where(
                            RunEventRow.run_id == started["run_id"]
                        )
                    )
                ).scalar_one()
                await session.execute(
                    update(RunRow)
                    .where(RunRow.id == started["run_id"])
                    .values(
                        status="running",
                        last_seq=last,
                        heartbeat_at=utcnow() - timedelta(minutes=5),
                    )
                )
                await session.commit()

        run_in_app(api, orphan)
        recovered = run_in_app(api, api.app.state.runs.recover)  # type: ignore[attr-defined]
        assert recovered == 1
        run = api.get(f"/v1/chats/{chat_id}/runs/{started['run_id']}", headers=headers).json()
        assert run["status"] == "failed" and run["error"]["code"] == "run_interrupted"
        events = read_events(api, headers, chat_id, started["run_id"])
        assert [e[1] for e in events[-2:]] == ["error", "run.completed"]
        assert [e[0] for e in events] == list(range(1, len(events) + 1))

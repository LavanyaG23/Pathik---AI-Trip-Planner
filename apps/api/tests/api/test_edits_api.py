from pathlib import Path
from typing import Any

from conftest import auth
from fake_providers import FakeProviders, FakeSacredSites
from fastapi.testclient import TestClient
from pathik.api.main import create_app
from pathik.domain.itinerary import StopType
from pathik.domain.trip import Place
from test_runs_api import make_settings, new_chat, send, wait_for


def plan(api: TestClient, headers: dict[str, str], text: str) -> tuple[str, dict[str, Any]]:
    chat_id = new_chat(api, headers)
    started = send(api, headers, chat_id, text)
    wait_for(api, headers, chat_id, started["run_id"])
    chat = api.get(f"/v1/chats/{chat_id}", headers=headers).json()
    artifact = api.get(
        f"/v1/artifacts/{chat['state']['active_artifact_id']}", headers=headers
    ).json()
    return chat_id, artifact  # type: ignore[no-any-return]


def stops(artifact: dict[str, Any], prefix: str = "wiki-") -> list[tuple[int, str]]:
    return [
        (day["day_number"], s["id"])
        for day in artifact["itinerary"]["days"]
        for s in day["stops"]
        if s["id"].startswith(prefix)
    ]


def client(tmp_path: Path, providers: FakeProviders | None = None) -> TestClient:
    return TestClient(create_app(make_settings(tmp_path), providers or FakeProviders()))


def patch(
    api: TestClient, headers: dict[str, str], artifact: dict[str, Any], *operations: dict[str, Any]
) -> Any:
    return api.patch(
        f"/v1/artifacts/{artifact['id']}",
        json={"base_version": artifact["version"], "operations": list(operations)},
        headers=headers,
    )


def test_removing_a_stop_makes_a_new_version_and_keeps_the_original(tmp_path: Path) -> None:
    with client(tmp_path) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        chat_id, original = plan(api, headers, "from Raipur to Varanasi by road for 6 days")
        victim = stops(original)[3][1]

        response = patch(api, headers, original, {"op": "remove_stop", "stop_id": victim})
        assert response.status_code == 200, response.text
        body = response.json()
        new = body["artifact"]
        assert new["version"] == 2 and new["parent_id"] == original["id"]
        assert body["changes"] == [{"op": "remove_stop", "applied": True}]
        assert victim not in [sid for _, sid in stops(new)]
        assert victim not in new["extras"]["places"]
        # Legs still connect each adjacent pair (the strict model enforces it).
        for day in new["itinerary"]["days"]:
            assert [(leg["from_stop_id"], leg["to_stop_id"]) for leg in day["legs"]] == [
                (a["id"], b["id"]) for a, b in zip(day["stops"], day["stops"][1:], strict=False)
            ]
        # The original is untouched and still readable.
        again = api.get(f"/v1/artifacts/{original['id']}", headers=headers).json()
        assert victim in [sid for _, sid in stops(again)]
        chat = api.get(f"/v1/chats/{chat_id}", headers=headers).json()
        assert chat["state"]["active_artifact_id"] == new["id"]
        # The chat's message now shows the edited version.
        messages = api.get(f"/v1/chats/{chat_id}/messages", headers=headers).json()["items"]
        assert messages[-1]["artifact"]["id"] == new["id"]
        assert messages[-1]["artifact"]["version"] == 2

        # Editing the old version now is stale.
        stale = patch(
            api, headers, original, {"op": "remove_stop", "stop_id": stops(original)[0][1]}
        )
        assert stale.status_code == 409 and stale.json()["code"] == "stale_version"
        wrong_base = api.patch(
            f"/v1/artifacts/{new['id']}",
            json={"base_version": 1, "operations": [{"op": "remove_stop", "stop_id": victim}]},
            headers=headers,
        )
        assert wrong_base.json()["code"] == "stale_version"


def test_only_changed_legs_are_rerouted_and_costs_follow(tmp_path: Path) -> None:
    with client(tmp_path) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        _, original = plan(api, headers, "from Raipur to Varanasi by road for 6 days")
        day, victim = next((d, s) for d, s in stops(original) if d == 4)
        before = {
            (leg["from_stop_id"], leg["to_stop_id"]): leg
            for d in original["itinerary"]["days"]
            for leg in d["legs"]
        }
        new = patch(api, headers, original, {"op": "remove_stop", "stop_id": victim}).json()[
            "artifact"
        ]
        after = {
            (leg["from_stop_id"], leg["to_stop_id"]): leg
            for d in new["itinerary"]["days"]
            for leg in d["legs"]
        }
        kept = set(before) & set(after)
        assert kept and all(before[k] == after[k] for k in kept)  # untouched legs are reused as is
        assert len(set(after) - set(before)) == 1  # one new leg bridges the gap
        assert new["extras"]["total_inr"] == sum(c["amount_inr"] for c in new["extras"]["costs"])


def test_moving_a_stop_to_another_day(tmp_path: Path) -> None:
    with client(tmp_path) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        _, original = plan(api, headers, "from Raipur to Varanasi by road for 6 days")
        mover = next(sid for d, sid in stops(original) if d == 4)
        new = patch(
            api,
            headers,
            original,
            {"op": "move_stop", "stop_id": mover, "to_day": 5, "position": 1},
        ).json()["artifact"]
        assert (5, mover) in stops(new) and (4, mover) not in stops(new)
        day5 = new["itinerary"]["days"][4]["stops"]
        assert day5[1]["id"] == mover  # right after the day's start
        assert day5[-1]["id"].startswith("stay-")  # the overnight stay stays last


def test_swapping_a_hotel_updates_the_stay_and_the_next_morning(tmp_path: Path) -> None:
    with client(tmp_path) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        _, original = plan(api, headers, "from Raipur to Varanasi by road for 6 days")
        stay_id = "stay-1"
        alternatives = original["extras"]["hotels"][stay_id]
        assert len(alternatives) >= 2
        choice = alternatives[1]
        body = patch(
            api,
            headers,
            original,
            {"op": "swap_hotel", "stop_id": stay_id, "hotel_id": choice["id"]},
        )
        assert body.status_code == 200, body.text
        new = body.json()["artifact"]
        by_id = {s["id"]: s for d in new["itinerary"]["days"] for s in d["stops"]}
        assert by_id[stay_id]["name"] == choice["name"]
        assert by_id[stay_id]["source_id"] == choice["id"]
        assert by_id[f"depart-{stay_id}"]["name"] == f"Leave {choice['name']}"
        assert new["extras"]["hotels"][stay_id][0]["id"] == choice["id"]
        assert choice["id"] in new["itinerary"]["tool_result_ids"]

        bad = patch(
            api,
            headers,
            new,
            {"op": "swap_hotel", "stop_id": stay_id, "hotel_id": "nominatim:nope"},
        )
        assert bad.status_code == 422 and bad.json()["code"] == "invalid_operation"
        assert bad.json()["errors"][0]["field"] == "operations[0]"


def test_adding_a_place_found_near_the_day(tmp_path: Path) -> None:
    with client(tmp_path) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        _, original = plan(api, headers, "from Raipur to Varanasi by road for 6 days")
        # Day 4 is in Varanasi. Take one of its temples out, then add the same place back.
        victim = next(sid for d, sid in stops(original) if d == 4 and sid.startswith("wiki-20"))
        v2 = patch(api, headers, original, {"op": "remove_stop", "stop_id": victim}).json()[
            "artifact"
        ]
        free = victim.replace("wiki-", "wikipedia:")
        response = patch(api, headers, v2, {"op": "add_place", "day": 4, "source_id": free})
        assert response.status_code == 200, response.text
        new = response.json()["artifact"]
        added = free.replace("wikipedia:", "wiki-")
        assert (4, added) in stops(new)
        assert new["extras"]["places"][added]["url"].endswith(free.split(":")[1])
        assert free in new["itinerary"]["tool_result_ids"]

        again = patch(api, headers, new, {"op": "add_place", "day": 4, "source_id": free})
        assert again.status_code == 422
        far = patch(api, headers, new, {"op": "add_place", "day": 4, "source_id": "wikipedia:2003"})
        assert far.status_code == 422 and "not near" in far.json()["detail"]


def test_sacred_sites_can_be_removed_and_added_back(tmp_path: Path) -> None:
    site = Place(
        page_id=123456,
        title="Kashi Vishwanath Jyotirlinga",
        description="Jyotirlinga; Hindu temple",
        lat=25.3109,
        lon=83.0109,
        kind=StopType.TEMPLE,
        score=13,
        url="https://www.wikidata.org/wiki/Q123456",
        source_id="wikidata:Q123456",
        wikidata_id="Q123456",
    )
    providers = FakeProviders(sacred_sites=FakeSacredSites([site]))
    with client(tmp_path, providers) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        _, original = plan(api, headers, "from Raipur to Varanasi by train for 4 days")
        sacred_stop = next(
            (day["day_number"], stop["id"])
            for day in original["itinerary"]["days"]
            for stop in day["stops"]
            if stop["source_id"] == site.source_key
        )
        day, stop_id = sacred_stop

        removed = patch(api, headers, original, {"op": "remove_stop", "stop_id": stop_id})
        assert removed.status_code == 200, removed.text
        response = patch(
            api,
            headers,
            removed.json()["artifact"],
            {"op": "add_place", "day": day, "source_id": site.source_key},
        )

        assert response.status_code == 200, response.text
        artifact = response.json()["artifact"]
        assert (day, site.stop_id) in stops(artifact, prefix="place-")
        assert site.source_key in artifact["itinerary"]["tool_result_ids"]


def test_invalid_operations_are_rejected_without_saving(tmp_path: Path) -> None:
    with client(tmp_path) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        chat_id, original = plan(api, headers, "from Raipur to Varanasi by road for 6 days")
        for op, expected in (
            ({"op": "remove_stop", "stop_id": "origin"}, "Only places to visit"),
            ({"op": "remove_stop", "stop_id": "wiki-0"}, "There is no stop"),
            ({"op": "move_stop", "stop_id": stops(original)[0][1], "to_day": 99}, "no day 99"),
        ):
            response = patch(api, headers, original, op)
            assert response.status_code == 422, response.text
            assert expected in response.json()["detail"]
        assert (
            api.patch(
                f"/v1/artifacts/{original['id']}",
                json={"base_version": 1, "operations": []},
                headers=headers,
            ).status_code
            == 422
        )
        assert (
            api.patch(
                f"/v1/artifacts/{original['id']}",
                json={"base_version": 1, "operations": [{"op": "explode"}]},
                headers=headers,
            ).status_code
            == 422
        )
        listed = api.get(f"/v1/chats/{chat_id}/artifacts", headers=headers).json()["items"]
        assert len(listed) == 1  # nothing was stored


def test_changing_the_days_replans_as_a_new_version(tmp_path: Path) -> None:
    with client(tmp_path) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        _, original = plan(api, headers, "from Raipur to Varanasi by train for 3 days")
        response = patch(api, headers, original, {"op": "set_days", "days": 5})
        assert response.status_code == 200, response.text
        new = response.json()["artifact"]
        assert new["version"] == 2 and len(new["itinerary"]["days"]) == 5
        assert new["requirements"]["days"] == 5 and new["parent_id"] == original["id"]
        mixed = patch(
            api, headers, new, {"op": "set_days", "days": 4}, {"op": "remove_stop", "stop_id": "x"}
        )
        assert mixed.status_code == 422


def test_comparisons_and_other_peoples_plans_cannot_be_edited(tmp_path: Path) -> None:
    with client(tmp_path) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        _, options = plan(api, headers, "Plan my trip from raipur to jaipur and back to delhi")
        assert options["kind"] == "options"
        assert patch(api, headers, options, {"op": "set_days", "days": 4}).status_code == 422
        _, trip = plan(api, headers, "from Raipur to Varanasi by train for 3 days")
        intruder = auth(api.post("/v1/auth/guest").json()["access_token"])
        assert patch(api, intruder, trip, {"op": "set_days", "days": 4}).status_code == 404


def test_expenses_can_be_edited_in_place(tmp_path: Path) -> None:
    with client(tmp_path) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        chat_id = new_chat(api, headers)
        created = api.post(
            f"/v1/chats/{chat_id}/expenses",
            json={"items": [{"amount_inr": 450, "note": "Lunch", "day": 2}]},
            headers=headers,
        ).json()
        item = created["items"][0]
        url = f"/v1/chats/{chat_id}/expenses/{item['id']}"

        edited = api.patch(
            url, json={"amount_inr": 500, "note": "Thali at LMB"}, headers=headers
        ).json()
        assert edited["item"]["amount_inr"] == 500 and edited["item"]["category"] == "food"
        assert edited["item"]["day"] == 2  # not sent, so unchanged
        assert edited["summary"]["total_inr"] == 500

        recategorised = api.patch(
            url, json={"category": "shopping", "day": None}, headers=headers
        ).json()
        assert (
            recategorised["item"]["category"] == "shopping" and recategorised["item"]["day"] is None
        )
        assert recategorised["summary"]["by_category"]["shopping"] == 500

        assert api.patch(url, json={"amount_inr": -1}, headers=headers).status_code == 422
        assert api.patch(url, json={"colour": "red"}, headers=headers).status_code == 422
        assert (
            api.patch(
                f"/v1/chats/{chat_id}/expenses/exp_nope", json={"note": "x"}, headers=headers
            ).status_code
            == 404
        )


def test_guide_endpoints(tmp_path: Path) -> None:
    with client(tmp_path) as api:
        headers = auth(api.post("/v1/auth/guest").json()["access_token"])
        cities = api.get("/v1/cities", headers=headers).json()["items"]
        assert {c["id"] for c in cities} >= {"varanasi", "jaipur"}
        assert all(c["status"] == "draft" and c["reviewed"] is False for c in cities)

        guide = api.get("/v1/cities/varanasi/guide", headers=headers).json()
        assert guide["city"] == "Varanasi" and guide["review"]["reviewed"] is False
        cited = {c["id"] for c in guide["citations"]}
        food = guide["famous_for"]["food"]
        assert food and all(set(i["citations"]) <= cited and i["citations"] for i in food)
        assert (
            guide["eat"] == [] and guide["dropped_items"] > 0
        )  # unsourced eateries are not served
        assert (
            api.get("/v1/cities/atlantis/guide", headers=headers).json()["code"] == "city_not_found"
        )
        assert api.get("/v1/cities").status_code == 401

        chat_id, _ = plan(api, headers, "Plan my trip from raipur to jaipur and back to delhi")
        items = api.get(f"/v1/chats/{chat_id}/guides", headers=headers).json()["items"]
        assert [i["city_id"] for i in items] == ["jaipur"]
        empty = new_chat(api, headers)
        assert api.get(f"/v1/chats/{empty}/guides", headers=headers).json()["items"] == []

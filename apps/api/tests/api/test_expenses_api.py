from typing import Any

from conftest import auth
from fastapi.testclient import TestClient


def make_chat(client: TestClient, headers: dict[str, str]) -> str:
    chat_id: str = client.post("/v1/chats", headers=headers).json()["id"]
    return chat_id


def add(
    client: TestClient,
    headers: dict[str, str],
    chat_id: str,
    items: list[dict[str, Any]],
    **extra_headers: str,
) -> Any:
    return client.post(
        f"/v1/chats/{chat_id}/expenses",
        json={"items": items},
        headers={**headers, **extra_headers},
    )


def test_adding_expenses_classifies_and_summarises(
    client: TestClient, guest: dict[str, Any]
) -> None:
    headers = guest["headers"]
    chat_id = make_chat(client, headers)

    response = add(
        client,
        headers,
        chat_id,
        [
            {"amount_inr": 450, "note": "Lunch at LMB", "day": 1},
            {"amount_inr": 200, "note": "Auto", "day": 2},
            {"amount_inr": 150, "note": "Chai", "day": 2},
            {"amount_inr": 2000, "note": "Gift", "category": "shopping"},
        ],
    )

    assert response.status_code == 201
    body = response.json()
    assert [(e["note"], e["category"], e["source"]) for e in body["items"]] == [
        ("Lunch at LMB", "food", "manual"),
        ("Auto", "transport", "manual"),
        ("Chai", "food", "manual"),
        ("Gift", "shopping", "manual"),
    ]
    assert all(e["id"].startswith("exp_") for e in body["items"])
    summary = body["summary"]
    assert summary["total_inr"] == 2800.0
    assert summary["count"] == 4
    assert summary["budget_inr"] is None
    assert summary["remaining_inr"] is None
    assert summary["by_category"] == {"food": 600.0, "transport": 200.0, "shopping": 2000.0}
    assert summary["by_day"] == [
        {"day": 1, "actual_inr": 450.0, "planned_inr": None},
        {"day": 2, "actual_inr": 350.0, "planned_inr": None},
        {"day": None, "actual_inr": 2000.0, "planned_inr": None},
    ]


def test_list_returns_items_in_order_with_the_summary(
    client: TestClient, guest: dict[str, Any]
) -> None:
    headers = guest["headers"]
    chat_id = make_chat(client, headers)
    add(
        client,
        headers,
        chat_id,
        [{"amount_inr": 100, "note": "a"}, {"amount_inr": 50, "note": "b"}],
    )

    listed = client.get(f"/v1/chats/{chat_id}/expenses", headers=headers).json()

    assert [e["note"] for e in listed["items"]] == ["a", "b"]
    assert listed["summary"]["total_inr"] == 150.0
    state = client.get(f"/v1/chats/{chat_id}", headers=headers).json()["state"]
    assert state["expense_total_inr"] == 150.0


def test_amounts_are_exact_to_the_paisa(client: TestClient, guest: dict[str, Any]) -> None:
    headers = guest["headers"]
    chat_id = make_chat(client, headers)
    add(
        client,
        headers,
        chat_id,
        [
            {"amount_inr": 0.1, "note": "a"},
            {"amount_inr": 0.2, "note": "b"},
            {"amount_inr": 10.005, "note": "c"},
        ],
    )
    summary = client.get(f"/v1/chats/{chat_id}/expenses", headers=headers).json()["summary"]
    assert summary["total_inr"] == 10.31


def test_delete_returns_the_new_summary(client: TestClient, guest: dict[str, Any]) -> None:
    headers = guest["headers"]
    chat_id = make_chat(client, headers)
    created = add(
        client,
        headers,
        chat_id,
        [{"amount_inr": 100, "note": "a"}, {"amount_inr": 50, "note": "b"}],
    ).json()

    response = client.delete(
        f"/v1/chats/{chat_id}/expenses/{created['items'][0]['id']}", headers=headers
    )

    assert response.status_code == 200
    assert response.json()["summary"]["total_inr"] == 50.0
    again = client.delete(
        f"/v1/chats/{chat_id}/expenses/{created['items'][0]['id']}", headers=headers
    )
    assert again.status_code == 404
    assert again.json()["code"] == "expense_not_found"


def test_invalid_expenses_report_each_field(client: TestClient, guest: dict[str, Any]) -> None:
    headers = guest["headers"]
    chat_id = make_chat(client, headers)

    response = add(
        client,
        headers,
        chat_id,
        [
            {"amount_inr": 0, "note": "free"},
            {"amount_inr": 5, "note": "  "},
            {"amount_inr": 5, "note": "ok", "day": 0},
            {"amount_inr": 5, "note": "ok", "category": "party"},
            {"amount_inr": 20_000_000, "note": "huge"},
        ],
    )

    assert response.status_code == 422
    body = response.json()
    assert response.headers["content-type"] == "application/problem+json"
    assert body["code"] == "invalid_request"
    fields = {e["field"] for e in body["errors"]}
    assert fields == {
        "items[0].amount_inr",
        "items[1].note",
        "items[2].day",
        "items[3].category",
        "items[4].amount_inr",
    }


def test_empty_and_oversized_batches_are_rejected(
    client: TestClient, guest: dict[str, Any]
) -> None:
    headers = guest["headers"]
    chat_id = make_chat(client, headers)
    assert add(client, headers, chat_id, []).status_code == 422
    too_many = [{"amount_inr": 1, "note": "x"}] * 21
    assert add(client, headers, chat_id, too_many).status_code == 422


def test_unknown_fields_are_rejected(client: TestClient, guest: dict[str, Any]) -> None:
    headers = guest["headers"]
    chat_id = make_chat(client, headers)
    response = add(client, headers, chat_id, [{"amount_inr": 5, "note": "x", "id": "exp_forged"}])
    assert response.status_code == 422


def test_a_chat_has_an_expense_limit(client: TestClient, guest: dict[str, Any]) -> None:
    headers = guest["headers"]
    chat_id = make_chat(client, headers)
    assert add(client, headers, chat_id, [{"amount_inr": 1, "note": "x"}] * 5).status_code == 201

    over = add(client, headers, chat_id, [{"amount_inr": 1, "note": "x"}] * 2)

    assert over.status_code == 422
    assert "at most 6" in over.json()["detail"]
    assert len(client.get(f"/v1/chats/{chat_id}/expenses", headers=headers).json()["items"]) == 5


def test_idempotency_key_replays_the_original_response(
    client: TestClient, guest: dict[str, Any]
) -> None:
    headers = guest["headers"]
    chat_id = make_chat(client, headers)
    items = [{"amount_inr": 450, "note": "Lunch"}]

    first = add(client, headers, chat_id, items, **{"Idempotency-Key": "abc-1"})
    retry = add(client, headers, chat_id, items, **{"Idempotency-Key": "abc-1"})

    assert first.status_code == retry.status_code == 201
    assert retry.json() == first.json()
    assert retry.headers["idempotent-replay"] == "true"
    assert "idempotent-replay" not in first.headers
    listed = client.get(f"/v1/chats/{chat_id}/expenses", headers=headers).json()
    assert len(listed["items"]) == 1


def test_reusing_a_key_with_a_different_body_conflicts(
    client: TestClient, guest: dict[str, Any]
) -> None:
    headers = guest["headers"]
    chat_id = make_chat(client, headers)
    add(client, headers, chat_id, [{"amount_inr": 1, "note": "a"}], **{"Idempotency-Key": "k"})

    other = add(
        client, headers, chat_id, [{"amount_inr": 2, "note": "b"}], **{"Idempotency-Key": "k"}
    )

    assert other.status_code == 409
    assert other.json()["code"] == "idempotency_conflict"


def test_idempotency_keys_are_scoped_to_the_user(client: TestClient, guest: dict[str, Any]) -> None:
    other_headers = auth(client.post("/v1/auth/guest").json()["access_token"])
    mine = make_chat(client, guest["headers"])
    theirs = make_chat(client, other_headers)
    items = [{"amount_inr": 1, "note": "a"}]

    a = add(client, guest["headers"], mine, items, **{"Idempotency-Key": "same"})
    b = add(client, other_headers, theirs, items, **{"Idempotency-Key": "same"})

    assert a.status_code == b.status_code == 201
    assert a.json()["items"][0]["id"] != b.json()["items"][0]["id"]

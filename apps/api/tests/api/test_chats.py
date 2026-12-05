from datetime import timedelta
from typing import Any

from conftest import auth, run_in_app
from fastapi.testclient import TestClient
from pathik.adapters.repositories import ChatsRepo
from pathik.application.services.chats import ChatService
from pathik.core.ids import utcnow


def seed_message(
    client: TestClient,
    user_id: str,
    chat_id: str,
    text: str,
    *,
    role: str = "user",
    minutes_ago: int = 0,
) -> None:
    """Insert a message the way the planner will, then backdate it for ordering tests."""

    async def work() -> None:
        async with client.app.state.db.session_factory() as session:  # type: ignore[attr-defined]
            chat = await ChatsRepo(session).get(user_id, chat_id)
            assert chat is not None
            row = await ChatService(session).append_message(chat, role=role, text=text)
            row.created_at = utcnow() - timedelta(minutes=minutes_ago)
            chat.updated_at = row.created_at
            await session.commit()

    run_in_app(client, work)


def new_chat(client: TestClient, headers: dict[str, str], title: str | None = None) -> str:
    body = {"title": title} if title else None
    response = client.post("/v1/chats", json=body, headers=headers)
    assert response.status_code == 201
    chat_id: str = response.json()["id"]
    return chat_id


def test_create_get_rename_delete(client: TestClient, guest: dict[str, Any]) -> None:
    headers = guest["headers"]
    created = client.post("/v1/chats", headers=headers)
    chat = created.json()
    assert created.status_code == 201
    assert chat["title"] == "New chat"
    assert chat["message_count"] == 0
    assert chat["state"] == {
        "active_artifact_id": None,
        "budget_inr": None,
        "expense_total_inr": 0.0,
        "expense_count": 0,
    }

    renamed = client.patch(
        f"/v1/chats/{chat['id']}", json={"title": " Varanasi week "}, headers=headers
    )
    assert renamed.json()["title"] == "Varanasi week"

    assert client.delete(f"/v1/chats/{chat['id']}", headers=headers).status_code == 204
    gone = client.get(f"/v1/chats/{chat['id']}", headers=headers)
    assert gone.status_code == 404
    assert gone.json()["code"] == "chat_not_found"


def test_create_with_a_title_and_title_limits(client: TestClient, guest: dict[str, Any]) -> None:
    headers = guest["headers"]
    assert client.post("/v1/chats", json={"title": "Goa"}, headers=headers).json()["title"] == "Goa"
    assert client.post("/v1/chats", json={"title": "x" * 81}, headers=headers).status_code == 422
    assert (
        client.patch(
            f"/v1/chats/{new_chat(client, headers)}", json={"title": ""}, headers=headers
        ).status_code
        == 422
    )


def test_first_user_message_names_the_chat(client: TestClient, guest: dict[str, Any]) -> None:
    headers = guest["headers"]
    chat_id = new_chat(client, headers)
    long_text = (
        "Plan a trip from Raipur to Varanasi by road for 7 days and include must-visit stops"
    )
    seed_message(client, guest["id"], chat_id, long_text)

    title = client.get(f"/v1/chats/{chat_id}", headers=headers).json()["title"]

    assert title == long_text[:41] + "…"
    assert len(title) == 42


def test_a_renamed_chat_keeps_its_title(client: TestClient, guest: dict[str, Any]) -> None:
    headers = guest["headers"]
    chat_id = new_chat(client, headers, "My trip")
    seed_message(client, guest["id"], chat_id, "hello there")
    assert client.get(f"/v1/chats/{chat_id}", headers=headers).json()["title"] == "My trip"


def test_list_hides_empty_chats_and_orders_newest_first(
    client: TestClient, guest: dict[str, Any]
) -> None:
    headers = guest["headers"]
    empty = new_chat(client, headers)
    older = new_chat(client, headers)
    newer = new_chat(client, headers)
    seed_message(client, guest["id"], older, "older chat", minutes_ago=30)
    seed_message(client, guest["id"], newer, "newer chat", minutes_ago=5)

    listed = client.get("/v1/chats", headers=headers).json()

    assert [c["id"] for c in listed["items"]] == [newer, older]
    assert empty not in [c["id"] for c in listed["items"]]
    assert listed["next_cursor"] is None
    assert listed["items"][0]["message_count"] == 1


def test_a_chat_with_only_expenses_is_listed(client: TestClient, guest: dict[str, Any]) -> None:
    headers = guest["headers"]
    chat_id = new_chat(client, headers)
    client.post(
        f"/v1/chats/{chat_id}/expenses",
        json={"items": [{"amount_inr": 300, "note": "tea"}]},
        headers=headers,
    )
    items = client.get("/v1/chats", headers=headers).json()["items"]
    assert [c["id"] for c in items] == [chat_id]
    assert items[0]["state"]["expense_total_inr"] == 300.0
    assert items[0]["state"]["expense_count"] == 1


def test_list_paginates_with_a_cursor(client: TestClient, guest: dict[str, Any]) -> None:
    headers = guest["headers"]
    ids = []
    for index in range(5):
        chat_id = new_chat(client, headers)
        seed_message(client, guest["id"], chat_id, f"chat {index}", minutes_ago=50 - index * 10)
        ids.append(chat_id)

    seen: list[str] = []
    cursor: str | None = None
    for _ in range(5):
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = client.get("/v1/chats", params=params, headers=headers).json()
        seen += [c["id"] for c in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert seen == list(reversed(ids))
    assert len(seen) == len(set(seen))


def test_list_search_matches_titles_and_treats_wildcards_literally(
    client: TestClient, guest: dict[str, Any]
) -> None:
    headers = guest["headers"]
    jaipur = new_chat(client, headers, "Jaipur forts")
    percent = new_chat(client, headers, "100% budget")
    for chat_id in (jaipur, percent):
        seed_message(client, guest["id"], chat_id, "hi")

    def search(q: str) -> list[str]:
        items = client.get("/v1/chats", params={"q": q}, headers=headers).json()["items"]
        return [c["id"] for c in items]

    assert search("JAIPUR") == [jaipur]
    assert search("%") == [percent]
    assert search("_") == []
    assert search("nothing") == []


def test_invalid_paging_parameters_are_rejected(client: TestClient, guest: dict[str, Any]) -> None:
    assert client.get("/v1/chats?limit=0", headers=guest["headers"]).status_code == 422
    assert client.get("/v1/chats?limit=101", headers=guest["headers"]).status_code == 422


def test_a_garbage_cursor_is_treated_as_the_first_page(
    client: TestClient, guest: dict[str, Any]
) -> None:
    chat_id = new_chat(client, guest["headers"])
    seed_message(client, guest["id"], chat_id, "hi")
    response = client.get("/v1/chats?cursor=%25%25%25", headers=guest["headers"])
    assert response.status_code == 200
    assert len(response.json()["items"]) == 1


def test_messages_come_back_oldest_first_and_page_backwards(
    client: TestClient, guest: dict[str, Any]
) -> None:
    headers = guest["headers"]
    chat_id = new_chat(client, headers)
    for index in range(5):
        seed_message(
            client,
            guest["id"],
            chat_id,
            f"m{index}",
            role="user" if index % 2 == 0 else "assistant",
            minutes_ago=50 - index * 10,
        )

    newest = client.get(f"/v1/chats/{chat_id}/messages?limit=2", headers=headers).json()
    assert [m["text"] for m in newest["items"]] == ["m3", "m4"]
    assert newest["prev_cursor"] is not None

    middle = client.get(
        f"/v1/chats/{chat_id}/messages",
        params={"limit": 2, "before": newest["prev_cursor"]},
        headers=headers,
    ).json()
    assert [m["text"] for m in middle["items"]] == ["m1", "m2"]

    oldest = client.get(
        f"/v1/chats/{chat_id}/messages",
        params={"limit": 2, "before": middle["prev_cursor"]},
        headers=headers,
    ).json()
    assert [m["text"] for m in oldest["items"]] == ["m0"]
    assert oldest["prev_cursor"] is None


def test_message_shape_matches_the_contract(client: TestClient, guest: dict[str, Any]) -> None:
    chat_id = new_chat(client, guest["headers"])
    seed_message(client, guest["id"], chat_id, "hello")

    message = client.get(f"/v1/chats/{chat_id}/messages", headers=guest["headers"]).json()["items"][
        0
    ]

    assert set(message) == {
        "id",
        "chat_id",
        "role",
        "text",
        "status",
        "steps",
        "artifact",
        "expense_card",
        "guide_card",
        "run_id",
        "feedback",
        "created_at",
    }
    assert message["role"] == "user"
    assert message["status"] == "complete"
    assert message["steps"] == []
    assert message["id"].startswith("msg_")


def test_deleting_a_chat_removes_its_messages_and_expenses(
    client: TestClient, guest: dict[str, Any]
) -> None:
    headers = guest["headers"]
    chat_id = new_chat(client, headers)
    seed_message(client, guest["id"], chat_id, "hello")
    client.post(
        f"/v1/chats/{chat_id}/expenses",
        json={"items": [{"amount_inr": 10, "note": "tea"}]},
        headers=headers,
    )

    assert client.delete(f"/v1/chats/{chat_id}", headers=headers).status_code == 204

    assert client.get(f"/v1/chats/{chat_id}/messages", headers=headers).status_code == 404
    assert client.get(f"/v1/chats/{chat_id}/expenses", headers=headers).status_code == 404
    assert client.get("/v1/chats", headers=headers).json()["items"] == []


def test_users_cannot_see_each_others_chats(client: TestClient, guest: dict[str, Any]) -> None:
    chat_id = new_chat(client, guest["headers"])
    seed_message(client, guest["id"], chat_id, "private")
    client.post(
        f"/v1/chats/{chat_id}/expenses",
        json={"items": [{"amount_inr": 10, "note": "tea"}]},
        headers=guest["headers"],
    )
    other = auth(client.post("/v1/auth/guest").json()["access_token"])

    assert client.get("/v1/chats", headers=other).json()["items"] == []
    for method, path, kwargs in [
        ("get", f"/v1/chats/{chat_id}", {}),
        ("patch", f"/v1/chats/{chat_id}", {"json": {"title": "mine now"}}),
        ("delete", f"/v1/chats/{chat_id}", {}),
        ("get", f"/v1/chats/{chat_id}/messages", {}),
        ("get", f"/v1/chats/{chat_id}/expenses", {}),
        (
            "post",
            f"/v1/chats/{chat_id}/expenses",
            {"json": {"items": [{"amount_inr": 1, "note": "x"}]}},
        ),
    ]:
        response = getattr(client, method)(path, headers=other, **kwargs)
        assert response.status_code == 404, (method, path)
        assert response.json()["code"] == "chat_not_found"

    # Still intact for the owner.
    assert client.get(f"/v1/chats/{chat_id}", headers=guest["headers"]).status_code == 200

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from conftest import auth
from fastapi.testclient import TestClient


def test_guest_is_created_then_refreshed_as_the_same_guest(client: TestClient) -> None:
    first = client.post("/v1/auth/guest")
    assert first.status_code == 201
    body = first.json()
    assert body["token_type"] == "Bearer"
    assert body["user"]["kind"] == "guest"
    assert body["expires_in"] == 30 * 24 * 3600

    again = client.post("/v1/auth/guest", headers=auth(body["access_token"]))
    assert again.status_code == 200
    assert again.json()["user"]["id"] == body["user"]["id"]


def test_a_bad_guest_token_just_starts_a_new_guest(client: TestClient) -> None:
    response = client.post("/v1/auth/guest", headers=auth("not-a-token"))
    assert response.status_code == 201


def test_me_returns_the_guest(client: TestClient, guest: dict[str, Any]) -> None:
    response = client.get("/v1/me", headers=guest["headers"])
    assert response.status_code == 200
    assert response.json()["id"] == guest["id"]
    assert response.json()["kind"] == "guest"


def test_missing_token_is_a_problem_with_a_code(client: TestClient) -> None:
    response = client.get("/v1/me")
    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["www-authenticate"] == "Bearer"
    body = response.json()
    assert body["code"] == "unauthenticated"
    assert body["request_id"] == response.headers["x-request-id"]


def test_garbage_and_wrong_scheme_are_rejected(client: TestClient) -> None:
    assert client.get("/v1/me", headers=auth("garbage")).status_code == 401
    assert client.get("/v1/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_member_is_created_from_token_claims(
    client: TestClient, make_member_token: Callable[..., str]
) -> None:
    token = make_member_token("idp|asha", name="Asha Rao", email="asha@example.com")

    first = client.get("/v1/me", headers=auth(token))
    second = client.get("/v1/me", headers=auth(token))

    assert first.status_code == 200
    body = first.json()
    assert body["kind"] == "member"
    assert body["name"] == "Asha Rao"
    assert body["email"] == "asha@example.com"
    assert second.json()["id"] == body["id"]


def test_member_name_falls_back_to_the_email_prefix(
    client: TestClient, make_member_token: Callable[..., str]
) -> None:
    token = make_member_token("idp|x", name=None, email="ravi.k@example.com")
    assert client.get("/v1/me", headers=auth(token)).json()["name"] == "ravi.k"


def test_member_tokens_are_checked_for_audience_issuer_and_expiry(
    client: TestClient, make_member_token: Callable[..., str]
) -> None:
    wrong_audience = make_member_token(audience="someone-else")
    wrong_issuer = make_member_token(issuer="https://evil.test")
    expired = make_member_token(expires_in=timedelta(seconds=-60))

    for token in (wrong_audience, wrong_issuer, expired):
        response = client.get("/v1/me", headers=auth(token))
        assert response.status_code == 401
        assert response.json()["code"] == "unauthenticated"


def test_a_tampered_member_token_is_rejected(
    client: TestClient, make_member_token: Callable[..., str]
) -> None:
    token = make_member_token()
    head, payload, signature = token.split(".")
    flipped = signature[:-2] + ("AA" if not signature.endswith("AA") else "BB")
    assert client.get("/v1/me", headers=auth(f"{head}.{payload}.{flipped}")).status_code == 401


def test_rename_validates_the_name(client: TestClient, guest: dict[str, Any]) -> None:
    renamed = client.patch("/v1/me", json={"name": "  Asha R.  "}, headers=guest["headers"])
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Asha R."

    empty = client.patch("/v1/me", json={"name": "   "}, headers=guest["headers"])
    assert empty.status_code == 422
    assert empty.json()["errors"][0]["field"] == "name"


def test_deleting_the_account_removes_everything(client: TestClient, guest: dict[str, Any]) -> None:
    chat = client.post("/v1/chats", headers=guest["headers"]).json()
    client.post(
        f"/v1/chats/{chat['id']}/expenses",
        json={"items": [{"amount_inr": 100, "note": "tea"}]},
        headers=guest["headers"],
    )

    assert client.delete("/v1/me", headers=guest["headers"]).status_code == 204

    # The guest no longer exists, so the same token is useless.
    assert client.get("/v1/me", headers=guest["headers"]).status_code == 401


def test_guest_data_is_claimed_by_a_member(
    client: TestClient, guest: dict[str, Any], make_member_token: Callable[..., str]
) -> None:
    chat = client.post("/v1/chats", headers=guest["headers"]).json()
    client.post(
        f"/v1/chats/{chat['id']}/expenses",
        json={"items": [{"amount_inr": 450, "note": "lunch"}, {"amount_inr": 200, "note": "auto"}]},
        headers=guest["headers"],
    )
    member = auth(make_member_token())

    claimed = client.post(
        "/v1/me/claim-guest", json={"guest_token": guest["token"]}, headers=member
    )

    assert claimed.status_code == 200
    assert claimed.json() == {"moved_chats": 1, "moved_expenses": 2}
    assert client.get(f"/v1/chats/{chat['id']}", headers=member).status_code == 200
    # The guest is gone, so claiming again is a conflict and the guest token stops working.
    again = client.post("/v1/me/claim-guest", json={"guest_token": guest["token"]}, headers=member)
    assert again.status_code == 409
    assert again.json()["code"] == "already_claimed"
    assert client.get("/v1/me", headers=guest["headers"]).status_code == 401


def test_claiming_needs_a_member_and_a_real_guest_token(
    client: TestClient, guest: dict[str, Any], make_member_token: Callable[..., str]
) -> None:
    as_guest = client.post(
        "/v1/me/claim-guest", json={"guest_token": guest["token"]}, headers=guest["headers"]
    )
    assert as_guest.status_code == 403

    bogus = client.post(
        "/v1/me/claim-guest",
        json={"guest_token": "definitely-not-a-token"},
        headers=auth(make_member_token()),
    )
    assert bogus.status_code == 401
    assert bogus.json()["code"] == "invalid_guest_token"

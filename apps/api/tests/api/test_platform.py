import pytest
from fastapi.testclient import TestClient
from pathik.adapters.db.session import Database
from pathik.core.config import DEV_GUEST_SECRET, Settings
from pydantic import SecretStr, ValidationError


def test_readyz_reports_the_database(client: TestClient) -> None:
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok"}}


def test_readyz_is_503_when_the_database_is_down(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down(self: Database) -> bool:
        return False

    monkeypatch.setattr(Database, "ping", down)

    response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "checks": {"database": "error"}}


def test_unknown_route_has_a_code(client: TestClient) -> None:
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_wrong_method_has_a_code(client: TestClient) -> None:
    response = client.put("/healthz")
    assert response.status_code == 405
    assert response.json()["code"] == "method_not_allowed"


def test_invalid_itinerary_reports_the_failed_rule(client: TestClient) -> None:
    payload = {
        "id": "trip",
        "title": "Banaras",
        "days": [
            {
                "day_number": 1,
                "stops": [
                    {
                        "id": "sarnath",
                        "name": "Sarnath",
                        "kind": "sight",
                        "coordinate": {"latitude": 25.37, "longitude": 83.02},
                        "source_id": "missing",
                    }
                ],
                "legs": [],
            }
        ],
        "tool_result_ids": ["places-1"],
    }

    response = client.post("/v1/itineraries/validate", json=payload)

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "itinerary_invalid"
    assert body["title"] == "Invalid Request"
    assert any("no matching tool result" in e["message"] for e in body["errors"])


def test_field_errors_use_dotted_paths(client: TestClient) -> None:
    response = client.post("/v1/itineraries/validate", json={"id": "", "title": "x", "days": []})
    assert response.status_code == 422
    fields = {e["field"] for e in response.json()["errors"]}
    assert {"id", "days", "tool_result_ids"} <= fields


def test_cors_allows_the_ui_origin_and_exposes_the_request_id(client: TestClient) -> None:
    preflight = client.options(
        "/v1/chats",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,idempotency-key",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "http://localhost:5173"

    actual = client.get("/healthz", headers={"Origin": "http://localhost:5173"})
    assert "x-request-id" in actual.headers["access-control-expose-headers"]


def test_cors_rejects_other_origins(client: TestClient) -> None:
    response = client.get("/healthz", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers


def test_production_refuses_the_development_guest_secret() -> None:
    with pytest.raises(ValidationError, match="GUEST_JWT_SECRET"):
        Settings(environment="production", guest_jwt_secret=SecretStr(DEV_GUEST_SECRET))
    Settings(environment="production", guest_jwt_secret=SecretStr("a-real-secret-0123456789abcdef"))


def test_openapi_documents_the_contract_endpoints(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]
    expected = {
        ("get", "/healthz"),
        ("get", "/readyz"),
        ("post", "/v1/auth/guest"),
        ("get", "/v1/me"),
        ("patch", "/v1/me"),
        ("delete", "/v1/me"),
        ("post", "/v1/me/claim-guest"),
        ("post", "/v1/chats"),
        ("get", "/v1/chats"),
        ("get", "/v1/chats/{chat_id}"),
        ("patch", "/v1/chats/{chat_id}"),
        ("delete", "/v1/chats/{chat_id}"),
        ("get", "/v1/chats/{chat_id}/messages"),
        ("get", "/v1/chats/{chat_id}/expenses"),
        ("post", "/v1/chats/{chat_id}/expenses"),
        ("delete", "/v1/chats/{chat_id}/expenses/{expense_id}"),
        ("post", "/v1/itineraries/validate"),
    }
    actual = {(method, path) for path, ops in paths.items() for method in ops}
    assert expected <= actual

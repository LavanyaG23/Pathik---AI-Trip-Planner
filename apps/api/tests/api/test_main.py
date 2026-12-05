from fastapi.testclient import TestClient
from pathik.api.main import app

client = TestClient(app)


def test_health_returns_ok_and_echoes_request_id() -> None:
    response = client.get("/healthz", headers={"x-request-id": "plan-123"})

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["x-request-id"] == "plan-123"


def test_health_replaces_oversized_request_id() -> None:
    response = client.get("/healthz", headers={"x-request-id": "x" * 101})

    assert response.status_code == 200
    assert len(response.headers["x-request-id"]) == 36


def test_health_replaces_request_id_with_unsafe_characters() -> None:
    response = client.get("/healthz", headers={"x-request-id": "bad id"})

    assert response.status_code == 200
    assert response.headers["x-request-id"] != "bad id"


def test_unknown_route_returns_problem_details() -> None:
    response = client.get("/not-a-route")

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["title"] == "Not Found"
    assert response.json()["request_id"] == response.headers["x-request-id"]


def test_validation_endpoint_rejects_unprovenanced_stop() -> None:
    response = client.post(
        "/v1/itineraries/validate",
        json={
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
        },
    )

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["title"] == "Invalid Request"


def test_validation_endpoint_accepts_tool_grounded_itinerary() -> None:
    response = client.post(
        "/v1/itineraries/validate",
        json={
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
                            "source_id": "places-1",
                        }
                    ],
                    "legs": [],
                }
            ],
            "tool_result_ids": ["places-1"],
        },
    )

    assert response.status_code == 200
    assert response.json() == {"valid": True, "itinerary_id": "trip"}

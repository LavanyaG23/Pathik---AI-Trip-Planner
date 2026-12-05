from collections.abc import Callable, Iterator
from typing import Any

import pytest
from conftest import auth
from fake_providers import FakeProviders
from fakeredis import FakeAsyncRedis
from fastapi.testclient import TestClient
from pathik.adapters.ratelimit import MemoryRateLimiter, RedisRateLimiter
from pathik.api.main import create_app
from pathik.application.ratelimit import Decision, Policy, RateLimiter
from pathik.core.config import Settings
from pydantic import SecretStr

PER_MINUTE = Policy("test", 3, 60)


class Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture(params=["memory", "redis"])
def limiter_for(request: pytest.FixtureRequest) -> Callable[[Clock], RateLimiter]:
    def build(clock: Clock) -> RateLimiter:
        if request.param == "memory":
            return MemoryRateLimiter(clock)
        return RedisRateLimiter(FakeAsyncRedis(), clock=clock)

    return build


async def test_allows_up_to_the_limit_then_refuses(
    limiter_for: Callable[[Clock], RateLimiter],
) -> None:
    limiter = limiter_for(Clock())
    results = [await limiter.hit(PER_MINUTE, "a") for _ in range(5)]
    assert [r.allowed for r in results] == [True, True, True, False, False]
    assert [r.remaining for r in results[:3]] == [2, 1, 0]
    assert results[3].retry_after >= 1


async def test_keys_do_not_share_a_budget(limiter_for: Callable[[Clock], RateLimiter]) -> None:
    limiter = limiter_for(Clock())
    for _ in range(3):
        await limiter.hit(PER_MINUTE, "a")
    assert not (await limiter.hit(PER_MINUTE, "a")).allowed
    assert (await limiter.hit(PER_MINUTE, "b")).allowed


async def test_the_window_slides(limiter_for: Callable[[Clock], RateLimiter]) -> None:
    clock = Clock(1_000_020.0)  # 20 s into a 60 s window
    limiter = limiter_for(clock)
    for _ in range(3):
        await limiter.hit(PER_MINUTE, "a")
    assert not (await limiter.hit(PER_MINUTE, "a")).allowed
    clock.now += 60  # the next window: the old three still weigh two thirds
    assert not (await limiter.hit(PER_MINUTE, "a")).allowed
    clock.now += 40  # their weight is almost gone
    assert (await limiter.hit(PER_MINUTE, "a")).allowed
    clock.now += 600  # long idle: a clean slate
    assert (await limiter.hit(PER_MINUTE, "a")).remaining == 2


async def test_refused_requests_do_not_extend_the_wait(
    limiter_for: Callable[[Clock], RateLimiter],
) -> None:
    clock = Clock(1_000_000.0)
    limiter = limiter_for(clock)
    for _ in range(50):  # a client that keeps hammering
        await limiter.hit(PER_MINUTE, "a")
    clock.now += 61
    # Only the three accepted requests carry over; the 47 refused ones were not counted.
    assert (await limiter.hit(PER_MINUTE, "a")).allowed


def api_settings(tmp_path: Any, **overrides: Any) -> Settings:
    return Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'limits.db'}",
        log_level="WARNING",
        guest_jwt_secret=SecretStr("test-guest-secret-0123456789-0123456789"),
        stream_delay_seconds=0,
        **overrides,
    )


@pytest.fixture
def make_api(tmp_path: Any) -> Iterator[Callable[..., TestClient]]:
    clients: list[TestClient] = []

    def build(limiter: RateLimiter | None = None, **overrides: Any) -> TestClient:
        client = TestClient(
            create_app(api_settings(tmp_path, **overrides), FakeProviders(), limiter=limiter)
        )
        client.__enter__()
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.__exit__(None, None, None)


def guest(client: TestClient) -> dict[str, str]:
    return auth(client.post("/v1/auth/guest").json()["access_token"])


def test_too_many_requests_from_one_address_get_a_429_problem(
    make_api: Callable[..., TestClient],
) -> None:
    client = make_api(rate_limit_ip_per_minute=4)
    statuses = [client.get("/v1/cities").status_code for _ in range(5)]
    assert statuses[:3] == [401, 401, 401]
    response = client.get("/v1/cities")
    assert response.status_code == 429
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "rate_limited"
    assert body["retry_after_seconds"] == int(response.headers["retry-after"]) >= 1
    assert body["request_id"] == response.headers["x-request-id"]
    assert response.headers["ratelimit-remaining"] == "0"


def test_successful_responses_say_how_much_budget_is_left(
    make_api: Callable[..., TestClient],
) -> None:
    client = make_api(rate_limit_ip_per_minute=100, rate_limit_user_per_minute=10)
    headers = guest(client)
    response = client.get("/v1/chats", headers=headers)
    assert response.status_code == 200
    # The user budget (10) is tighter than the address budget (100), so it is the one reported.
    assert response.headers["ratelimit-limit"] == "10"
    assert int(response.headers["ratelimit-remaining"]) == 9


def test_health_checks_are_never_limited(make_api: Callable[..., TestClient]) -> None:
    client = make_api(rate_limit_ip_per_minute=2)
    assert {client.get("/healthz").status_code for _ in range(10)} == {200}


def test_guest_accounts_are_limited_per_address(make_api: Callable[..., TestClient]) -> None:
    client = make_api(rate_limit_guest_signups_per_hour=2)
    assert [client.post("/v1/auth/guest").status_code for _ in range(3)] == [201, 201, 429]


def test_each_user_has_their_own_budget(make_api: Callable[..., TestClient]) -> None:
    client = make_api(rate_limit_user_per_minute=2)
    first, second = guest(client), guest(client)
    assert [client.get("/v1/chats", headers=first).status_code for _ in range(3)] == [200, 200, 429]
    assert client.get("/v1/chats", headers=second).status_code == 200


def test_messages_have_a_stricter_budget(make_api: Callable[..., TestClient]) -> None:
    client = make_api(rate_limit_messages_per_minute=2)
    headers = guest(client)
    chat_id = client.post("/v1/chats", headers=headers).json()["id"]
    codes = [
        client.post(
            f"/v1/chats/{chat_id}/messages",
            json={"text": "What is Varanasi famous for?"},
            headers=headers,
        ).status_code
        for _ in range(3)
    ]
    assert codes[2] == 429
    assert 429 not in codes[:2]
    # Reading is not a message, so the chat can still be listed.
    assert client.get("/v1/chats", headers=headers).status_code == 200


def test_forwarded_addresses_are_only_trusted_behind_a_known_proxy(
    make_api: Callable[..., TestClient],
) -> None:
    trusting = make_api(rate_limit_ip_per_minute=2, trusted_proxy_hops=1)
    one = {"X-Forwarded-For": "203.0.113.1"}
    other = {"X-Forwarded-For": "203.0.113.2"}
    assert [trusting.get("/v1/cities", headers=one).status_code for _ in range(3)] == [
        401,
        401,
        429,
    ]
    assert trusting.get("/v1/cities", headers=other).status_code == 401
    # A caller cannot dodge the limit by sending a header the proxy did not add.
    spoof = {"X-Forwarded-For": "198.51.100.9, 203.0.113.1"}
    assert trusting.get("/v1/cities", headers=spoof).status_code == 429

    ignoring = make_api(rate_limit_ip_per_minute=2)
    codes = [
        ignoring.get("/v1/cities", headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code
        for i in range(3)
    ]
    assert codes == [401, 401, 429]


class BrokenLimiter:
    async def hit(self, policy: Policy, key: str) -> Decision:
        raise ConnectionError("redis is down")

    async def aclose(self) -> None:
        return None


def test_a_redis_outage_does_not_take_the_api_down(make_api: Callable[..., TestClient]) -> None:
    client = make_api(BrokenLimiter(), rate_limit_user_per_minute=2)
    headers = guest(client)
    # The limits still apply, from the in-process fallback.
    assert [client.get("/v1/chats", headers=headers).status_code for _ in range(3)] == [
        200,
        200,
        429,
    ]


def test_limiting_can_be_switched_off(make_api: Callable[..., TestClient]) -> None:
    client = make_api(rate_limit_enabled=False, rate_limit_ip_per_minute=1)
    assert {client.get("/v1/cities").status_code for _ in range(5)} == {401}

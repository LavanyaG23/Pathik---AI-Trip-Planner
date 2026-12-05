from collections.abc import Awaitable, Callable, Iterator
from datetime import timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pathik.api.main import create_app
from pathik.core.config import Settings
from pathik.core.ids import utcnow
from pydantic import SecretStr

ISSUER = "https://idp.example.test"
AUDIENCE = "pathik-api"


@pytest.fixture(scope="session")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def public_pem(rsa_key: rsa.RSAPrivateKey) -> str:
    return (
        rsa_key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )


@pytest.fixture
def settings(public_pem: str) -> Settings:
    return Settings(
        environment="test",
        database_url="sqlite+aiosqlite:///:memory:",
        log_level="WARNING",
        rate_limit_enabled=False,
        guest_jwt_secret=SecretStr("test-guest-secret-0123456789-0123456789"),
        auth_issuer=ISSUER,
        auth_audience=AUDIENCE,
        auth_public_key=public_pem,
        max_expenses_per_chat=6,
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def make_member_token(rsa_key: rsa.RSAPrivateKey) -> Callable[..., str]:
    def build(
        subject: str = "idp|asha",
        *,
        name: str | None = "Asha Rao",
        email: str | None = "asha@example.com",
        audience: str = AUDIENCE,
        issuer: str = ISSUER,
        expires_in: timedelta = timedelta(hours=1),
    ) -> str:
        now = utcnow()
        claims: dict[str, Any] = {
            "iss": issuer,
            "aud": audience,
            "sub": subject,
            "iat": now,
            "exp": now + expires_in,
        }
        if name:
            claims["name"] = name
        if email:
            claims["email"] = email
        return jwt.encode(claims, rsa_key, algorithm="RS256")

    return build


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def guest(client: TestClient) -> dict[str, Any]:
    """A fresh guest: its token, id and ready-to-use headers."""
    body = client.post("/v1/auth/guest").json()
    return {
        "token": body["access_token"],
        "id": body["user"]["id"],
        "headers": auth(body["access_token"]),
    }


def run_in_app[T](client: TestClient, work: Callable[[], Awaitable[T]]) -> T:
    """Run a coroutine on the app's own event loop (needed for the in-memory database)."""
    return client.portal.call(work)  # type: ignore[union-attr,no-any-return]

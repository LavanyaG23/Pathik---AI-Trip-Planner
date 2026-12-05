import asyncio
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

import jwt
from jwt import PyJWKClient

from pathik.core.config import Settings
from pathik.core.errors import ApiError, unauthenticated
from pathik.core.ids import utcnow

GUEST_ISSUER = "pathik-guest"
MEMBER_ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384"]


@dataclass(frozen=True)
class Principal:
    subject: str
    kind: Literal["guest", "member"]
    name: str | None = None
    email: str | None = None


class TokenService:
    """Issues guest tokens and verifies guest and member tokens.

    Guest tokens are signed by this API (HS256). Member tokens come from an external identity
    provider and are verified against its public key or JWKS. The API never sees passwords.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._jwks = PyJWKClient(settings.auth_jwks_url) if settings.auth_jwks_url else None

    def issue_guest_token(self, user_id: str) -> tuple[str, int]:
        now = utcnow()
        lifetime = timedelta(days=self.settings.guest_token_days)
        claims: dict[str, Any] = {
            "iss": GUEST_ISSUER,
            "sub": user_id,
            "kind": "guest",
            "iat": now,
            "exp": now + lifetime,
        }
        token = jwt.encode(
            claims, self.settings.guest_jwt_secret.get_secret_value(), algorithm="HS256"
        )
        return token, int(lifetime.total_seconds())

    def verify_guest(self, token: str) -> str:
        """The guest user id in a valid guest token."""
        try:
            claims = jwt.decode(
                token,
                self.settings.guest_jwt_secret.get_secret_value(),
                algorithms=["HS256"],
                issuer=GUEST_ISSUER,
                options={"require": ["exp", "sub", "iss"]},
            )
        except jwt.PyJWTError as error:
            raise unauthenticated("The guest token is invalid or expired.") from error
        if claims.get("kind") != "guest":
            raise unauthenticated("The token is not a guest token.")
        return str(claims["sub"])

    async def verify(self, token: str) -> Principal:
        try:
            unverified = jwt.decode(token, options={"verify_signature": False})
        except jwt.PyJWTError as error:
            raise unauthenticated("The token is malformed.") from error
        if unverified.get("iss") == GUEST_ISSUER:
            return Principal(subject=self.verify_guest(token), kind="guest")
        return await self._verify_member(token)

    async def _verify_member(self, token: str) -> Principal:
        settings = self.settings
        if not settings.auth_issuer or not settings.auth_audience:
            raise unauthenticated("Member sign-in is not configured on this server.")
        try:
            key = await self._signing_key(token)
            claims = jwt.decode(
                token,
                key,
                algorithms=MEMBER_ALGORITHMS,
                audience=settings.auth_audience,
                issuer=settings.auth_issuer,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
        except ApiError:
            raise
        except jwt.PyJWTError as error:
            raise unauthenticated("The token is invalid or expired.") from error
        return Principal(
            subject=str(claims["sub"]),
            kind="member",
            name=_text(claims.get("name")),
            email=_text(claims.get("email")),
        )

    async def _signing_key(self, token: str) -> Any:
        if self.settings.auth_public_key:
            return self.settings.auth_public_key
        if self._jwks is not None:
            jwks = self._jwks
            # PyJWKClient does blocking network I/O and caches keys.
            signing_key = await asyncio.to_thread(jwks.get_signing_key_from_jwt, token)
            return signing_key.key
        raise unauthenticated("Member sign-in is not configured on this server.")


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None

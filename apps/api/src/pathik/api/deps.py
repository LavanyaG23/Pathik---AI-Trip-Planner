from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from pathik.adapters.auth_jwt import TokenService
from pathik.adapters.db.models import UserRow
from pathik.adapters.db.session import Database
from pathik.api.ratelimit import enforce
from pathik.application.ratelimit import Policy
from pathik.application.services.accounts import AccountService
from pathik.core.config import Settings
from pathik.core.errors import unauthenticated


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_tokens(request: Request) -> TokenService:
    tokens: TokenService = request.app.state.tokens
    return tokens


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    database: Database = request.app.state.db
    async with database.session_factory() as session:
        yield session


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
TokensDep = Annotated[TokenService, Depends(get_tokens)]
SessionDep = Annotated[AsyncSession, Depends(get_session)]
AuthorizationHeader = Annotated[str | None, Header()]


def bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


async def current_user(
    request: Request,
    session: SessionDep,
    tokens: TokensDep,
    settings: SettingsDep,
    authorization: AuthorizationHeader = None,
) -> UserRow:
    token = bearer_token(authorization)
    if token is None:
        raise unauthenticated("Send an Authorization: Bearer <token> header.")
    principal = await tokens.verify(token)
    user = await AccountService(session, tokens).resolve(principal)
    await enforce(request, Policy("user", settings.rate_limit_user_per_minute, 60), user.id)
    return user


CurrentUser = Annotated[UserRow, Depends(current_user)]


async def message_rate_limit(request: Request, user: CurrentUser, settings: SettingsDep) -> None:
    """The stricter budget for endpoints that start (or restart) a planning run."""
    await enforce(
        request,
        Policy("messages-minute", settings.rate_limit_messages_per_minute, 60),
        user.id,
        "messages",
    )
    await enforce(
        request,
        Policy("messages-day", settings.rate_limit_messages_per_day, 86400),
        user.id,
        "messages today",
    )


MessageLimit = Depends(message_rate_limit)

from fastapi import APIRouter, Response

from pathik.api.deps import (
    AuthorizationHeader,
    CurrentUser,
    SessionDep,
    TokensDep,
    bearer_token,
)
from pathik.api.errors import PROBLEM_RESPONSES
from pathik.application.dto import (
    ClaimGuestIn,
    ClaimGuestOut,
    GuestAuthOut,
    MePatchIn,
    PreferencesModel,
    UserOut,
)
from pathik.application.services.accounts import AccountService, user_out
from pathik.application.services.preferences import load_preferences, save_preferences
from pathik.core.errors import ApiError

router = APIRouter(tags=["identity"])
authenticated = APIRouter(responses=PROBLEM_RESPONSES, tags=["identity"])


@router.post("/v1/auth/guest", response_model=GuestAuthOut, status_code=201)
async def guest(
    response: Response,
    session: SessionDep,
    tokens: TokensDep,
    authorization: AuthorizationHeader = None,
) -> GuestAuthOut:
    """Start as a guest, or refresh a guest token (same guest, new expiry)."""
    service = AccountService(session, tokens)
    token = bearer_token(authorization)
    if token:
        try:
            existing = await service.reissue_guest(tokens.verify_guest(token))
        except ApiError:
            existing = None
        if existing is not None:
            response.status_code = 200
            return existing
    return await service.create_guest()


@authenticated.get("/v1/me", response_model=UserOut)
async def me(user: CurrentUser) -> UserOut:
    return user_out(user)


@authenticated.patch("/v1/me", response_model=UserOut)
async def update_me(
    body: MePatchIn, user: CurrentUser, session: SessionDep, tokens: TokensDep
) -> UserOut:
    return user_out(await AccountService(session, tokens).rename(user, body.name))


@authenticated.get("/v1/me/preferences", response_model=PreferencesModel)
async def get_preferences(user: CurrentUser, session: SessionDep) -> PreferencesModel:
    return await load_preferences(session, user.id)


@authenticated.put("/v1/me/preferences", response_model=PreferencesModel)
async def put_preferences(
    body: PreferencesModel, user: CurrentUser, session: SessionDep
) -> PreferencesModel:
    """Replace the saved trip defaults. New trips start from these values."""
    return await save_preferences(session, user.id, body)


@authenticated.delete("/v1/me", status_code=204)
async def delete_me(user: CurrentUser, session: SessionDep, tokens: TokensDep) -> Response:
    """Delete the account and everything it owns."""
    await AccountService(session, tokens).delete(user)
    return Response(status_code=204)


@authenticated.post("/v1/me/claim-guest", response_model=ClaimGuestOut)
async def claim_guest(
    body: ClaimGuestIn, user: CurrentUser, session: SessionDep, tokens: TokensDep
) -> ClaimGuestOut:
    """Move a guest's chats and expenses into the signed-in account."""
    return await AccountService(session, tokens).claim_guest(user, body.guest_token)

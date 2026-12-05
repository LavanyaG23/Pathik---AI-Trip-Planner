from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from pathik.adapters.auth_jwt import Principal, TokenService
from pathik.adapters.db.models import UserRow
from pathik.adapters.repositories import UsersRepo
from pathik.application.dto import ClaimGuestOut, GuestAuthOut, UserOut
from pathik.core.errors import ApiError, conflict, unauthenticated
from pathik.core.ids import new_id, utcnow


def user_out(user: UserRow) -> UserOut:
    kind: Literal["guest", "member"] = "member" if user.kind == "member" else "guest"
    return UserOut(
        id=user.id, kind=kind, name=user.name, email=user.email, created_at=user.created_at
    )


class AccountService:
    def __init__(self, session: AsyncSession, tokens: TokenService) -> None:
        self.session = session
        self.tokens = tokens
        self.users = UsersRepo(session)

    async def create_guest(self) -> GuestAuthOut:
        now = utcnow()
        user = UserRow(
            id=new_id("usr"),
            kind="guest",
            external_subject=None,
            name="Guest",
            email=None,
            created_at=now,
            last_seen_at=now,
        )
        self.users.add(user)
        await self.session.commit()
        return self._auth_out(user)

    async def reissue_guest(self, user_id: str) -> GuestAuthOut | None:
        user = await self.users.get(user_id)
        if user is None or user.kind != "guest":
            return None
        user.last_seen_at = utcnow()
        await self.session.commit()
        return self._auth_out(user)

    def _auth_out(self, user: UserRow) -> GuestAuthOut:
        token, expires_in = self.tokens.issue_guest_token(user.id)
        return GuestAuthOut(access_token=token, expires_in=expires_in, user=user_out(user))

    async def resolve(self, principal: Principal) -> UserRow:
        """The user row for a verified token. Members are created on first sight."""
        now = utcnow()
        if principal.kind == "guest":
            guest = await self.users.get(principal.subject)
            if guest is None or guest.kind != "guest":
                raise unauthenticated("This guest no longer exists.")
            guest.last_seen_at = now
            await self.session.commit()
            return guest

        member = await self.users.get_by_subject(principal.subject)
        if member is None:
            member = UserRow(
                id=new_id("usr"),
                kind="member",
                external_subject=principal.subject,
                name=principal.name or (principal.email or "Traveller").split("@")[0],
                email=principal.email,
                created_at=now,
                last_seen_at=now,
            )
            self.users.add(member)
        else:
            member.last_seen_at = now
        await self.session.commit()
        return member

    async def rename(self, user: UserRow, name: str) -> UserRow:
        user.name = name
        await self.session.commit()
        return user

    async def delete(self, user: UserRow) -> None:
        await self.users.delete_with_log(user.id)
        await self.session.commit()

    async def claim_guest(self, member: UserRow, guest_token: str) -> ClaimGuestOut:
        """Move a guest's chats and expenses into the signed-in member's account."""
        if member.kind != "member":
            raise ApiError(403, "forbidden", "Forbidden", "Sign in before claiming guest data.")
        try:
            guest_id = self.tokens.verify_guest(guest_token)
        except ApiError as error:
            raise ApiError(
                401, "invalid_guest_token", "Invalid guest token", error.detail
            ) from error
        guest = await self.users.get(guest_id)
        if guest is None or guest.kind != "guest":
            raise conflict(
                "already_claimed", "Already claimed", "This guest data was already moved."
            )
        chats, expenses = await self.users.move_chats(guest.id, member.id)
        await self.users.delete(guest.id)
        await self.session.commit()
        return ClaimGuestOut(moved_chats=chats, moved_expenses=expenses)

import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from pathik.adapters.db.models import IdempotencyRow
from pathik.adapters.repositories import IdempotencyRepo
from pathik.core.errors import conflict
from pathik.core.ids import utcnow

MAX_KEY_CHARS = 128


def request_hash(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


async def run_idempotent(
    session: AsyncSession,
    *,
    user_id: str,
    route: str,
    key: str | None,
    payload: Any,
    produce: Callable[[], Awaitable[tuple[int, dict[str, Any]]]],
) -> tuple[int, dict[str, Any], bool]:
    """Run ``produce`` once per (user, route, key). A repeat returns the stored response.

    Returns (status, body, replayed). Reusing a key with a different request is a conflict.
    """
    if not key:
        status, body = await produce()
        return status, body, False

    repo = IdempotencyRepo(session)
    digest = request_hash(payload)
    stored = await repo.get(user_id, route, key[:MAX_KEY_CHARS])
    if stored is not None:
        if stored.request_hash != digest:
            raise conflict(
                "idempotency_conflict",
                "Idempotency key reused",
                "This Idempotency-Key was already used with a different request.",
            )
        return stored.response_status, stored.response_body, True

    status, body = await produce()
    repo.add(
        IdempotencyRow(
            key=key[:MAX_KEY_CHARS],
            user_id=user_id,
            route=route,
            request_hash=digest,
            response_status=status,
            response_body=body,
            created_at=utcnow(),
        )
    )
    await session.commit()
    return status, body, False

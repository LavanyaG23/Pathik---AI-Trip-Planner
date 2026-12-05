import secrets
from datetime import UTC, datetime


def new_id(prefix: str) -> str:
    """A short, unguessable, type-prefixed id such as ``chat_3fa91c0be2d14a77``."""
    return f"{prefix}_{secrets.token_hex(8)}"


def utcnow() -> datetime:
    return datetime.now(UTC)

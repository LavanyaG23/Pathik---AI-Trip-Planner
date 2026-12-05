from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from pathik.adapters.db.base import Base, JsonType, UTCDateTime


class UserRow(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # "guest" or "member"
    external_subject: Mapped[str | None] = mapped_column(String(255), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)


class ChatRow(Base):
    __tablename__ = "chats"
    __table_args__ = (Index("ix_chats_user_updated", "user_id", "updated_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(120))
    active_artifact_id: Mapped[str | None] = mapped_column(String(40))
    budget_paise: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class MessageRow(Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_chat_created", "chat_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(10))
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12))
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, default=list)
    artifact_id: Mapped[str | None] = mapped_column(String(40))
    expense_card: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    guide_card: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    run_id: Mapped[str | None] = mapped_column(String(40))
    feedback: Mapped[str | None] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


class ExpenseRow(Base):
    __tablename__ = "expenses"
    __table_args__ = (Index("ix_expenses_chat_created", "chat_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    category: Mapped[str] = mapped_column(String(12))
    note: Mapped[str] = mapped_column(String(60))
    day: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(10))  # "chat" or "manual"
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


class ArtifactRow(Base):
    """A plan or options comparison. Immutable: an edit stores a new version."""

    __tablename__ = "artifacts"
    __table_args__ = (Index("ix_artifacts_chat_created", "chat_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(10))  # "trip" or "options"
    version: Mapped[int] = mapped_column(Integer, default=1)
    parent_id: Mapped[str | None] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200))
    requirements: Mapped[dict[str, Any]] = mapped_column(JsonType)
    itinerary: Mapped[dict[str, Any]] = mapped_column(JsonType)
    validation: Mapped[dict[str, Any]] = mapped_column(JsonType)
    extras: Mapped[dict[str, Any]] = mapped_column(JsonType)
    provenance: Mapped[dict[str, Any]] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


class RunRow(Base):
    """One execution of the planner for a user message. At most one is active per chat."""

    __tablename__ = "runs"
    __table_args__ = (Index("ix_runs_chat_status", "chat_id", "status"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16))
    user_message_id: Mapped[str] = mapped_column(String(40))
    assistant_message_id: Mapped[str] = mapped_column(String(40))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    heartbeat_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seq: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    # The question a paused (awaiting_input) run is waiting on.
    pending_interrupt: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    usage: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)


class RunEventRow(Base):
    """The replayable event log of a run; ``seq`` is the SSE event id."""

    __tablename__ = "run_events"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(40))
    data: Mapped[dict[str, Any]] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


class PreferencesRow(Base):
    __tablename__ = "user_preferences"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    data: Mapped[dict[str, Any]] = mapped_column(JsonType)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class IdempotencyRow(Base):
    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    route: Mapped[str] = mapped_column(String(200), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int] = mapped_column(Integer)
    response_body: Mapped[dict[str, Any]] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


class GuideReportRow(Base):
    """A reader's report that a guide item is wrong, closed, offensive or out of date."""

    __tablename__ = "guide_reports"
    __table_args__ = (Index("ix_guide_reports_city_open", "city_id", "resolved_at"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    city_id: Mapped[str] = mapped_column(String(60))
    item_name: Mapped[str] = mapped_column(String(200))
    issue: Mapped[str] = mapped_column(String(16))
    comment: Mapped[str | None] = mapped_column(Text)
    citation_id: Mapped[str | None] = mapped_column(String(20))
    # The report stays for reviewers after the reader deletes their account.
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class DeletionLogRow(Base):
    """Only the id and time: proof that an account was deleted, with no personal data."""

    __tablename__ = "deletion_log"

    user_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    deleted_at: Mapped[datetime] = mapped_column(UTCDateTime)

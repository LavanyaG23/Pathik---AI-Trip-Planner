"""Request and response models. Field names match docs/api-contracts.md exactly."""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from pathik.domain.expenses import ExpenseCategory

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ExpenseNote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Problems -----------------------------------------------------------------------------------


class ProblemError(BaseModel):
    field: str
    message: str
    rule: str | None = None


class Problem(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str
    request_id: str
    code: str
    errors: list[ProblemError] | None = None
    retry_after_seconds: int | None = None


# --- Identity -----------------------------------------------------------------------------------


class UserOut(BaseModel):
    id: str
    kind: Literal["guest", "member"]
    name: str
    email: str | None
    created_at: datetime


class GuestAuthOut(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    user: UserOut


class MePatchIn(Strict):
    name: PersonName


class ClaimGuestIn(Strict):
    guest_token: str = Field(min_length=10)


class ClaimGuestOut(BaseModel):
    moved_chats: int
    moved_expenses: int


# --- Chats and messages -------------------------------------------------------------------------


class ChatState(BaseModel):
    active_artifact_id: str | None
    budget_inr: float | None
    expense_total_inr: float
    expense_count: int


class ChatOut(BaseModel):
    id: str
    title: str
    created_at: datetime
    updated_at: datetime
    message_count: int
    state: ChatState


class ChatListOut(BaseModel):
    items: list[ChatOut]
    next_cursor: str | None


class ChatCreateIn(Strict):
    title: Title | None = None


class ChatPatchIn(Strict):
    title: Title


class StepOut(BaseModel):
    id: str
    label: str
    status: Literal["running", "done", "failed"]


class MessageOut(BaseModel):
    id: str
    chat_id: str
    role: Literal["user", "assistant"]
    text: str
    status: Literal["complete", "streaming", "failed", "cancelled"]
    steps: list[StepOut]
    artifact: dict[str, Any] | None
    expense_card: dict[str, Any] | None
    guide_card: dict[str, Any] | None
    run_id: str | None
    feedback: Literal["up", "down"] | None
    created_at: datetime


class MessageListOut(BaseModel):
    items: list[MessageOut]
    prev_cursor: str | None


# --- Messages, runs, artifacts and preferences --------------------------------------------------


class SetPreferencesAction(Strict):
    type: Literal["set_preferences"]
    travellers: int | None = Field(default=None, ge=1, le=20)
    mileage_kmpl: float | None = Field(default=None, ge=5, le=40)
    fuel_price_inr: float | None = Field(default=None, gt=0, le=500)
    drive_hours_per_day: float | None = Field(default=None, ge=2, le=12)
    budget_inr: float | None = Field(default=None, gt=0)


class SelectModeAction(Strict):
    type: Literal["select_mode"]
    mode: Literal["road", "train", "flight"]
    options_artifact_id: str | None = None


Action = Annotated[SelectModeAction | SetPreferencesAction, Field(discriminator="type")]


class MessageCreateIn(Strict):
    text: str = Field(min_length=1)
    client_message_id: str | None = Field(default=None, max_length=64)
    action: Action | None = None


class StartedRunOut(BaseModel):
    run_id: str
    user_message: MessageOut
    assistant_message_id: str
    events_url: str


class GuideFeedbackIn(Strict):
    """A reader's report on one item of a city guide."""

    item_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    issue: Literal["wrong", "closed", "offensive", "outdated", "other"]
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None
    citation_id: str | None = Field(default=None, max_length=20)


class ResumeIn(Strict):
    """The answer to a paused run's question. ``type`` must match the pending interrupt."""

    interrupt_id: str = Field(min_length=1, max_length=100)
    type: Literal["clarify", "options", "approval"]
    answers: dict[str, Any] = Field(default_factory=dict)
    selected_option_ids: list[str] | None = None
    approved: bool | None = None


class RunOut(BaseModel):
    id: str
    chat_id: str
    status: Literal["running", "completed", "failed", "cancelled", "awaiting_input"]
    started_at: datetime
    finished_at: datetime | None
    last_seq: int
    pending_interrupt: dict[str, Any] | None
    error: dict[str, Any] | None
    usage: dict[str, Any]


class ArtifactSummary(BaseModel):
    id: str
    kind: Literal["trip", "options"]
    title: str
    version: int
    mode: str | None
    days: int
    stops: int
    total_inr: float
    budget_inr: float | None
    created_at: datetime


class ArtifactOut(BaseModel):
    id: str
    chat_id: str
    kind: Literal["trip", "options"]
    version: int
    parent_id: str | None
    title: str
    requirements: dict[str, Any]
    itinerary: dict[str, Any]
    validation: dict[str, Any]
    extras: dict[str, Any]
    provenance: dict[str, Any]
    created_at: datetime


class ArtifactListOut(BaseModel):
    items: list[ArtifactSummary]
    next_cursor: str | None


class PreferencesModel(Strict):
    travellers: int = Field(default=2, ge=1, le=20)
    mileage_kmpl: float = Field(default=15, ge=5, le=40)
    fuel_price_inr: float = Field(default=100, gt=0, le=500)
    drive_hours_per_day: float = Field(default=6, ge=2, le=12)
    hotel_budget_inr: float | None = Field(default=None, gt=0)
    home_city: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = None


# --- Expenses -----------------------------------------------------------------------------------


class ExpenseItemIn(Strict):
    amount_inr: float = Field(gt=0, le=10_000_000)
    category: ExpenseCategory | None = None
    note: ExpenseNote
    day: int | None = Field(default=None, ge=1, le=60)


class ExpenseCreateIn(Strict):
    items: list[ExpenseItemIn] = Field(min_length=1, max_length=20)


class ExpenseOut(BaseModel):
    id: str
    chat_id: str
    amount_inr: float
    category: ExpenseCategory
    note: str
    day: int | None
    source: Literal["chat", "manual"]
    created_at: datetime


class ExpenseDayOut(BaseModel):
    day: int | None
    actual_inr: float
    planned_inr: float | None


class ExpenseSummaryOut(BaseModel):
    total_inr: float
    count: int
    budget_inr: float | None
    remaining_inr: float | None
    by_category: dict[ExpenseCategory, float]
    by_day: list[ExpenseDayOut]


class ExpenseListOut(BaseModel):
    items: list[ExpenseOut]
    summary: ExpenseSummaryOut


class ExpenseDeleteOut(BaseModel):
    summary: ExpenseSummaryOut


class ExpensePatchIn(Strict):
    """Only the fields sent are changed; ``day: null`` clears the day."""

    amount_inr: float | None = Field(default=None, gt=0, le=10_000_000)
    category: ExpenseCategory | None = None
    note: ExpenseNote | None = None
    day: int | None = Field(default=None, ge=1, le=60)


class ExpensePatchOut(BaseModel):
    item: ExpenseOut
    summary: ExpenseSummaryOut


# --- Health -------------------------------------------------------------------------------------


class ReadyOut(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, str]

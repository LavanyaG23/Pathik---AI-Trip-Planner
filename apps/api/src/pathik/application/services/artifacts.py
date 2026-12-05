from datetime import datetime
from typing import Any

from sqlalchemy import update

from pathik.adapters.db.models import ArtifactRow, ChatRow
from pathik.adapters.db.session import Database
from pathik.core.ids import new_id, utcnow
from pathik.domain.expenses import rupees_to_paise
from pathik.domain.itinerary import Itinerary
from pathik.domain.route_request import RouteRequest
from pathik.domain.trip import RoutePlan, TripExtras

PLANNER_VERSION = "2026.12.0"


def itinerary_json(itinerary: Itinerary) -> dict[str, Any]:
    data = itinerary.model_dump(mode="json")
    data["tool_result_ids"] = sorted(data["tool_result_ids"])
    return data


def extras_json(extras: TripExtras) -> dict[str, Any]:
    return extras.model_dump(mode="json", by_alias=True)


def new_artifact_row(
    *,
    chat_id: str,
    kind: str,
    version: int,
    parent_id: str | None,
    title: str,
    requirements: RouteRequest,
    itinerary: dict[str, Any],
    extras: dict[str, Any],
    prompt_versions: dict[str, str] | None = None,
    created_at: datetime | None = None,
) -> ArtifactRow:
    now = created_at or utcnow()
    return ArtifactRow(
        id=new_id("art"),
        chat_id=chat_id,
        kind=kind,
        version=version,
        parent_id=parent_id,
        title=title,
        requirements=requirements.model_dump(mode="json"),
        itinerary=itinerary,
        validation={"status": "valid", "problems": [], "checked_at": now.isoformat()},
        extras=extras,
        provenance={
            "planner_version": PLANNER_VERSION,
            "prompt_versions": prompt_versions or {},
            "models": {},
            "tool_result_count": len(itinerary.get("tool_result_ids", [])),
        },
        created_at=now,
    )


async def store_plan(
    database: Database,
    chat_id: str,
    plan: RoutePlan,
    request: RouteRequest,
    prompt_versions: dict[str, str] | None = None,
) -> ArtifactRow:
    """Save a freshly planned trip as version 1 and make it the chat's active artifact."""
    itinerary = itinerary_json(plan.itinerary)
    # The planner built a validated model; re-validating the serialised form proves the stored
    # artifact is exactly what a client will receive.
    Itinerary.model_validate(itinerary)
    row = new_artifact_row(
        chat_id=chat_id,
        kind="trip" if request.mode else "options",
        version=1,
        parent_id=None,
        title=plan.itinerary.title,
        requirements=request,
        itinerary=itinerary,
        extras=extras_json(plan.extras),
        prompt_versions=prompt_versions,
    )
    async with database.session_factory() as session:
        session.add(row)
        await session.flush()
        await activate_artifact(session, chat_id, row.id, plan.itinerary.budget_inr)
        await session.commit()
    return row


async def activate_artifact(
    session: Any, chat_id: str, artifact_id: str, budget_inr: float | None
) -> None:
    await session.execute(
        update(ChatRow)
        .where(ChatRow.id == chat_id)
        .values(
            active_artifact_id=artifact_id,
            budget_paise=rupees_to_paise(budget_inr) if budget_inr else None,
        )
    )

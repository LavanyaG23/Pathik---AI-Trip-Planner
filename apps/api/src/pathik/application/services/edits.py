"""Manual edits to a stored plan. Deterministic: no model is involved.

An edit never changes an artifact: it validates the operations against the stored plan, re-routes
only the legs whose stops changed, re-prices, re-validates with the strict ``Itinerary`` model and
stores the result as a new version. The original stays viewable.
"""

import copy
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from pathik.adapters.db.models import ArtifactRow, ChatRow, MessageRow
from pathik.adapters.planning_repositories import ArtifactsRepo
from pathik.application.artifact_views import artifact_out
from pathik.application.ports import ProviderError, Providers
from pathik.application.route_planner import PlanningError, plan_route
from pathik.application.services.artifacts import (
    activate_artifact,
    extras_json,
    itinerary_json,
    new_artifact_row,
)
from pathik.core.config import Settings
from pathik.core.errors import ApiError, FieldError, not_found
from pathik.core.ids import utcnow
from pathik.domain.costs import TRAFFIC_FACTOR, fuel_cost
from pathik.domain.formatting import format_inr
from pathik.domain.geo import LatLon, haversine_km
from pathik.domain.itinerary import Itinerary
from pathik.domain.route_request import RouteRequest


class RemoveStop(BaseModel):
    op: Literal["remove_stop"]
    stop_id: str


class MoveStop(BaseModel):
    op: Literal["move_stop"]
    stop_id: str
    to_day: int = Field(ge=1)
    position: int = Field(default=1, ge=1)


class AddPlace(BaseModel):
    op: Literal["add_place"]
    day: int = Field(ge=1)
    source_id: str = Field(
        pattern=r"^(?:wikipedia:\d+|wikidata:Q\d+|osm:(?:node|way|relation)/\d+)$"
    )


class SwapHotel(BaseModel):
    op: Literal["swap_hotel"]
    stop_id: str
    hotel_id: str


class SetDays(BaseModel):
    op: Literal["set_days"]
    days: int = Field(ge=1, le=30)


Operation = Annotated[
    RemoveStop | MoveStop | AddPlace | SwapHotel | SetDays, Field(discriminator="op")
]


class ArtifactPatchIn(BaseModel):
    base_version: int = Field(ge=1)
    operations: list[Operation] = Field(min_length=1, max_length=20)


class ChangeOut(BaseModel):
    op: str
    applied: bool


class ArtifactPatchOut(BaseModel):
    artifact: dict[str, Any]
    changes: list[ChangeOut]
    warnings: list[str]


class EditError(Exception):
    def __init__(self, index: int, message: str, rule: str = "invalid_operation") -> None:
        super().__init__(message)
        self.index, self.message, self.rule = index, message, rule


def _invalid(error: EditError) -> ApiError:
    return ApiError(
        422,
        "invalid_operation",
        "Invalid operation",
        error.message,
        errors=[FieldError(f"operations[{error.index}]", error.message, error.rule)],
    )


class _Plan:
    """The editable form of a stored plan: plain dicts, so nothing is lost in a round trip."""

    def __init__(self, row: ArtifactRow) -> None:
        self.itinerary: dict[str, Any] = copy.deepcopy(row.itinerary)
        self.extras: dict[str, Any] = copy.deepcopy(row.extras)
        self.dirty: set[str] = (
            set()
        )  # stops whose position changed, so their legs must be re-routed

    def locate(self, stop_id: str) -> tuple[int, int]:
        for d, day in enumerate(self.itinerary["days"]):
            for s, stop in enumerate(day["stops"]):
                if stop["id"] == stop_id:
                    return d, s
        raise KeyError(stop_id)


def _removable(stop: dict[str, Any]) -> bool:
    return str(stop["id"]).startswith(("wiki-", "place-"))


async def apply_operations(
    plan: _Plan, operations: list[Any], providers: Providers
) -> list[ChangeOut]:
    changes: list[ChangeOut] = []
    for index, op in enumerate(operations):
        try:
            if isinstance(op, RemoveStop):
                day, pos = _find(plan, op.stop_id, index)
                if not _removable(plan.itinerary["days"][day]["stops"][pos]):
                    raise EditError(index, "Only places to visit can be removed.")
                plan.itinerary["days"][day]["stops"].pop(pos)
                plan.extras["places"].pop(op.stop_id, None)
            elif isinstance(op, MoveStop):
                day, pos = _find(plan, op.stop_id, index)
                stop = plan.itinerary["days"][day]["stops"][pos]
                if not _removable(stop):
                    raise EditError(index, "Only places to visit can be moved.")
                days = plan.itinerary["days"]
                if op.to_day > len(days):
                    raise EditError(index, f"There is no day {op.to_day}.")
                days[day]["stops"].pop(pos)
                target = days[op.to_day - 1]["stops"]
                # Keep the day's start first and its overnight stay last.
                last = len(target) - 1 if target[-1]["id"].startswith("stay-") else len(target)
                target.insert(max(1, min(op.position, last)), stop)
                plan.dirty.add(stop["id"])
            elif isinstance(op, AddPlace):
                await _add_place(plan, op, index, providers)
            elif isinstance(op, SwapHotel):
                _swap_hotel(plan, op, index)
            changes.append(ChangeOut(op=op.op, applied=True))
        except EditError:
            raise
    return changes


def _find(plan: _Plan, stop_id: str, index: int) -> tuple[int, int]:
    try:
        return plan.locate(stop_id)
    except KeyError:
        raise EditError(index, f"There is no stop {stop_id} in this plan.") from None


async def _add_place(plan: _Plan, op: AddPlace, index: int, providers: Providers) -> None:
    days = plan.itinerary["days"]
    if op.day > len(days):
        raise EditError(index, f"There is no day {op.day}.")
    target = days[op.day - 1]["stops"]
    anchor = next(
        (stop for stop in target if stop["kind"] in {"destination", "stay"}),
        target[0],
    )
    center = LatLon(
        anchor["coordinate"]["latitude"],
        anchor["coordinate"]["longitude"],
    )
    try:
        if op.source_id.startswith("wikipedia:"):
            found = await providers.places.nearby(center)
        else:
            found = await providers.sacred_sites.nearby(center)
    except ProviderError as error:
        raise EditError(index, "I couldn't look that place up right now.") from error
    place = next((p for p in found if p.source_key == op.source_id), None)
    if place is None:
        raise EditError(index, "That place is not near this day's stops.")
    stop_id = place.stop_id
    if any(s["id"] == stop_id for d in days for s in d["stops"]):
        raise EditError(index, "That place is already in the plan.")
    stop: dict[str, Any] = {
        "id": stop_id,
        "name": place.title,
        "kind": place.kind.value,
        "coordinate": {"latitude": place.lat, "longitude": place.lon},
        "source_id": op.source_id,
        "optional": False,
        "selected": True,
        "date": None,
        "estimated_cost_inr": None,
        "cost_verified": False,
        "opening_hours": None,
        "opening_hours_verified": False,
        "warnings": [],
    }
    last = len(target) - 1 if target[-1]["id"].startswith("stay-") else len(target)
    target.insert(max(1, last), stop)
    plan.dirty.add(stop_id)
    plan.extras["places"][stop_id] = {
        "description": place.description or "Notable place",
        "url": place.url,
    }
    ids = plan.itinerary["tool_result_ids"]
    if op.source_id not in ids:
        ids.append(op.source_id)


def _swap_hotel(plan: _Plan, op: SwapHotel, index: int) -> None:
    options = plan.extras["hotels"].get(op.stop_id)
    if not options:
        raise EditError(index, f"{op.stop_id} is not a hotel stay with alternatives.")
    chosen = next((h for h in options if h["id"] == op.hotel_id), None)
    if chosen is None:
        raise EditError(index, "That hotel is not one of the options for this stay.")
    rooms = max(1, -(-int(plan.extras["travellers"]) // 2))
    plan.extras["hotels"][op.stop_id] = [chosen, *[h for h in options if h is not chosen]]
    for day in plan.itinerary["days"]:
        for stop in day["stops"]:
            if stop["id"] in (op.stop_id, f"depart-{op.stop_id}"):
                prefix = "Leave " if stop["id"].startswith("depart-") else ""
                stop.update(
                    name=f"{prefix}{chosen['name']}",
                    coordinate={"latitude": chosen["latitude"], "longitude": chosen["longitude"]},
                    source_id=chosen["id"],
                    estimated_cost_inr=chosen["est_price_inr"] * rooms,
                    warnings=[],
                )
                plan.dirty.add(stop["id"])
    ids = plan.itinerary["tool_result_ids"]
    if chosen["id"] not in ids:
        ids.append(chosen["id"])


async def reroute(plan: _Plan, providers: Providers) -> list[str]:
    """Rebuild each day's legs, reusing every leg whose two stops did not change."""
    warnings: list[str] = []
    ids: list[str] = plan.itinerary["tool_result_ids"]
    for day in plan.itinerary["days"]:
        old = {(leg["from_stop_id"], leg["to_stop_id"]): leg for leg in day["legs"]}
        legs: list[dict[str, Any]] = []
        for a, b in zip(day["stops"], day["stops"][1:], strict=False):
            key = (a["id"], b["id"])
            reusable = old.get(key)
            if reusable and a["id"] not in plan.dirty and b["id"] not in plan.dirty:
                legs.append(reusable)
                continue
            start = LatLon(a["coordinate"]["latitude"], a["coordinate"]["longitude"])
            end = LatLon(b["coordinate"]["latitude"], b["coordinate"]["longitude"])
            try:
                routed = (await providers.router.legs([start, end]))[0]
                geometry, km, minutes = routed.geometry, routed.distance_km, routed.duration_min
                source = "osrm:route"
            except (ProviderError, IndexError):
                km = haversine_km(start, end) * 1.3
                minutes, geometry, source = (
                    km / 40 * 60 / TRAFFIC_FACTOR,
                    [start, end],
                    "osrm:route",
                )
                warnings.append(
                    "Some legs use straight-line estimates because routing was unavailable."
                )
            step = max(1, (len(geometry) - 1) // 79)
            points = geometry[::step] if len(geometry) > 80 else geometry
            if len(points) < 2:
                points = [start, end]
            legs.append(
                {
                    "from_stop_id": a["id"],
                    "to_stop_id": b["id"],
                    "distance_km": round(km, 1),
                    "travel_minutes": round(minutes * TRAFFIC_FACTOR),
                    "geometry": [{"latitude": p.lat, "longitude": p.lon} for p in points],
                    "source_id": source,
                }
            )
            if source not in ids:
                ids.append(source)
        day["legs"] = legs
    return list(dict.fromkeys(warnings))


def reprice(plan: _Plan, request: RouteRequest) -> list[str]:
    """Update the costs that depend on what was edited: fuel and hotels. Others are unchanged."""
    extras, itinerary = plan.extras, plan.itinerary
    legs = [leg for day in itinerary["days"] for leg in day["legs"]]
    total_km = sum(leg["distance_km"] for leg in legs)
    stays = [s for d in itinerary["days"] for s in d["stops"] if str(s["id"]).startswith("stay-")]
    hotel_total = sum(float(s.get("estimated_cost_inr") or 0) for s in stays)
    for line in extras["costs"]:
        if line["label"] == "Fuel":
            line["amount_inr"] = round(fuel_cost(total_km, request))
            line["detail"] = (
                f"{round(total_km)} km ÷ {request.mileage_kmpl:g} km/l "
                f"× ₹{request.fuel_price_inr:g}/l"
            )
        elif line["label"] == "Hotels (estimate)":
            line["amount_inr"] = round(hotel_total)
    total = sum(line["amount_inr"] for line in extras["costs"])
    extras["total_inr"] = total
    extras["per_person_inr"] = round(total / request.travellers)
    if request.budget_inr is None:
        itinerary["budget_inr"] = total
    warnings = [
        w
        for w in itinerary["warnings"]
        if not w.startswith("Estimated total") and not w.startswith("Day ")
    ]
    max_day = max(
        (sum(leg["travel_minutes"] for leg in d["legs"]) for d in itinerary["days"]), default=0
    )
    for number, day in enumerate(itinerary["days"], start=1):
        minutes = sum(leg["travel_minutes"] for leg in day["legs"])
        if extras["mode"] == "road" and minutes > request.drive_hours_per_day * 60 * 1.5:
            warnings.insert(0, f"Day {number} has {minutes // 60} h {minutes % 60} min of driving.")
    if request.budget_inr is not None and total > request.budget_inr:
        warnings.insert(
            0,
            f"Estimated total {format_inr(total)} is over your "
            f"{format_inr(request.budget_inr)} budget.",
        )
    itinerary["warnings"] = warnings
    itinerary["daily_driving_limit_minutes"] = max(
        itinerary["daily_driving_limit_minutes"], -(-max_day // 30) * 30
    )
    return [w for w in warnings if w.startswith(("Day ", "Estimated total"))]


class EditService:
    def __init__(self, session: AsyncSession, providers: Providers, settings: Settings) -> None:
        self.session = session
        self.providers = providers
        self.settings = settings

    async def patch(
        self, user_id: str, artifact_id: str, body: ArtifactPatchIn
    ) -> ArtifactPatchOut:
        repo = ArtifactsRepo(self.session)
        row = await repo.get_for_user(user_id, artifact_id)
        if row is None:
            raise not_found("artifact_not_found")
        if row.kind != "trip":
            raise ApiError(
                422,
                "invalid_operation",
                "Invalid operation",
                "Pick a travel mode first; a comparison cannot be edited.",
            )
        if body.base_version != row.version or await repo.has_child(row.id):
            raise ApiError(
                409,
                "stale_version",
                "Stale version",
                "This plan has a newer version. Reload it and apply your edit to that one.",
            )
        request = RouteRequest.model_validate(row.requirements)

        set_days = [op for op in body.operations if isinstance(op, SetDays)]
        if set_days:
            if len(body.operations) > 1:
                raise ApiError(
                    422,
                    "invalid_operation",
                    "Invalid operation",
                    "Changing the number of days cannot be combined with other edits.",
                )
            return await self._replan(row, request, set_days[0].days)

        plan = _Plan(row)
        try:
            changes = await apply_operations(plan, list(body.operations), self.providers)
        except EditError as error:
            raise _invalid(error) from error
        warnings = await reroute(plan, self.providers)
        warnings += reprice(plan, request)
        try:
            itinerary = Itinerary.model_validate(plan.itinerary)
        except ValidationError as error:
            raise ApiError(
                422,
                "itinerary_invalid",
                "Invalid Request",
                "That edit breaks a planning rule, so nothing was saved.",
                errors=[
                    FieldError(".".join(str(p) for p in e["loc"]), e["msg"], "itinerary_rule")
                    for e in error.errors()
                ][:5],
            ) from error
        saved = await self._save(
            row, request, itinerary_json(itinerary), plan.extras, itinerary.budget_inr
        )
        return ArtifactPatchOut(
            artifact=saved, changes=changes, warnings=list(dict.fromkeys(warnings))
        )

    async def _replan(self, row: ArtifactRow, request: RouteRequest, days: int) -> ArtifactPatchOut:
        updated = request.model_copy(update={"days": days})
        plan = None
        try:
            async for event in plan_route(updated, self.providers):
                if hasattr(event, "plan"):
                    plan = event.plan
        except PlanningError as error:
            raise ApiError(422, "invalid_operation", "Invalid operation", str(error)) from error
        assert plan is not None
        saved = await self._save(
            row,
            updated,
            itinerary_json(plan.itinerary),
            extras_json(plan.extras),
            plan.itinerary.budget_inr,
        )
        return ArtifactPatchOut(
            artifact=saved,
            changes=[ChangeOut(op="set_days", applied=True)],
            warnings=[w for w in plan.itinerary.warnings if w.startswith(("Day ", "This route"))],
        )

    async def _save(
        self,
        parent: ArtifactRow,
        request: RouteRequest,
        itinerary: dict[str, Any],
        extras: dict[str, Any],
        budget: float | None,
    ) -> dict[str, Any]:
        new = new_artifact_row(
            chat_id=parent.chat_id,
            kind=parent.kind,
            version=parent.version + 1,
            parent_id=parent.id,
            title=parent.title,
            requirements=request,
            itinerary=itinerary,
            extras=extras,
        )
        new.title = itinerary["title"]
        new.provenance = {
            **parent.provenance,
            "tool_result_count": len(itinerary["tool_result_ids"]),
        }
        self.session.add(new)
        await self.session.flush()
        # Chat messages show the current version; earlier versions stay readable by id.
        await self.session.execute(
            update(MessageRow).where(MessageRow.artifact_id == parent.id).values(artifact_id=new.id)
        )
        await activate_artifact(self.session, parent.chat_id, new.id, budget)
        chat = await self.session.get(ChatRow, parent.chat_id)
        if chat is not None:
            chat.updated_at = utcnow()
        await self.session.commit()
        return artifact_out(new).model_dump(mode="json")

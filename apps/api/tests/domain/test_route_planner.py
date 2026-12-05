import pytest
from fake_providers import (
    FakeGeocoder,
    FakeHotels,
    FakePlaces,
    FakeProviders,
    FakeRouter,
)
from pathik.application.route_planner import DoneEvent, PlanningError, StepEvent, plan_route
from pathik.domain.itinerary import Itinerary, StopType
from pathik.domain.route_request import RouteRequest, parse_route_request
from pathik.domain.trip import RoutePlan


def request(text: str, previous: RouteRequest | None = None) -> RouteRequest:
    parsed = parse_route_request(text, previous)
    assert parsed is not None
    return parsed


async def run(req: RouteRequest, providers: FakeProviders) -> tuple[list[str], RoutePlan]:
    steps: list[str] = []
    plan: RoutePlan | None = None
    async for event in plan_route(req, providers):
        if isinstance(event, StepEvent):
            steps.append(event.id)
        elif isinstance(event, DoneEvent):
            plan = event.plan
    assert plan is not None
    return steps, plan


def kinds(itinerary: Itinerary) -> list[list[StopType]]:
    return [[s.kind for s in day.stops] for day in itinerary.days]


async def test_road_trip_has_night_stops_hotels_and_costs() -> None:
    req = request("Plan a trip from Raipur to Varanasi by road for 7 days")
    steps, plan = await run(req, FakeProviders())

    assert steps == ["geocode", "route", "compare", "nights", "hotels", "places", "legs"]
    itinerary, extras = plan.itinerary, plan.extras
    assert len(itinerary.days) == 7 == extras.days
    assert extras.nights == 6
    assert extras.mode == "road"
    # 700 km at 6 h a day (plus 20% traffic) needs more than one driving day.
    assert extras.travel_days >= 2
    assert len(plan.night_towns) >= extras.travel_days - 1

    for day in itinerary.days[:-1]:
        assert day.stops[-1].kind == StopType.STAY
    assert itinerary.days[0].stops[0].kind == StopType.ORIGIN
    assert any(s.kind == StopType.SIGHT for d in itinerary.days for s in d.stops)

    # The plan is internally consistent: costs add up, and every stop is grounded.
    assert extras.total_inr == sum(c.amount_inr for c in extras.costs)
    assert [c.label for c in extras.costs] == [
        "Fuel",
        "Tolls (estimate)",
        "Hotels (estimate)",
        "Food (estimate)",
    ]
    for day in itinerary.days:
        for stop in day.stops:
            assert stop.source_id in itinerary.tool_result_ids
    assert set(extras.hotels) == {
        s.id for d in itinerary.days for s in d.stops if s.id.startswith("stay-")
    }
    assert extras.places  # notes for every wikipedia stop
    assert all(sid.startswith("wiki-") for sid in extras.places)
    assert "Costs and hotel prices are estimates, not live quotes." in itinerary.warnings


async def test_days_shorter_than_the_drive_are_extended_with_a_warning() -> None:
    req = request("from Raipur to Varanasi by road for 1 day")
    _, plan = await run(req, FakeProviders())
    assert len(plan.itinerary.days) == plan.extras.travel_days >= 2
    assert any("needs at least" in w for w in plan.itinerary.warnings)


async def test_unchosen_mode_compares_options_and_lists_hotels_per_city() -> None:
    req = request("Plan my trip from raipur to jaipur and back to delhi")
    steps, plan = await run(req, FakeProviders())

    assert steps == ["geocode", "route", "compare", "hotels"]
    extras = plan.extras
    assert extras.mode is None
    assert {o.id for o in extras.options} == {"road", "train-3ac", "train-sl", "flight"}
    assert [c.city for c in extras.city_hotels] == ["Raipur", "Jaipur", "Delhi"]
    assert all(c.hotels for c in extras.city_hotels)
    assert [s.kind for s in plan.itinerary.days[0].stops] == [
        StopType.ORIGIN,
        StopType.TRANSIT,
        StopType.DESTINATION,
    ]
    assert len(plan.itinerary.days[0].legs) == 2


async def test_train_trip_uses_estimated_legs_and_city_hotels() -> None:
    first = request("from Raipur to Jaipur and back to Delhi")
    req = request("by train for 6 days", first)
    _, plan = await run(req, FakeProviders())

    assert plan.extras.mode == "train"
    assert len(plan.itinerary.days) == 6
    assert "estimate:train" in plan.itinerary.tool_result_ids
    assert plan.extras.costs[0].label == "Train fares (estimate)"
    assert [c.label for c in plan.extras.costs][1] == "Local transport (estimate)"
    assert plan.extras.nights == 5


async def test_round_trip_ends_at_the_origin() -> None:
    req = request("trip from Raipur to Varanasi and back by flight for 5 days")
    _, plan = await run(req, FakeProviders())
    last_day = plan.itinerary.days[-1]
    assert plan.extras.route_label == "Raipur → Varanasi → Raipur"
    assert len(plan.itinerary.days) == 5
    arrival = next(s for s in last_day.stops if s.id.startswith("dest-"))
    assert (arrival.name, arrival.kind) == ("Arrive: Raipur", StopType.ORIGIN)


async def test_unknown_origin_is_a_user_facing_error() -> None:
    with pytest.raises(PlanningError, match="couldn't find “Atlantis”"):
        await run(request("from Atlantis to Varanasi by road"), FakeProviders())


async def test_unknown_later_stop_is_skipped_with_a_warning() -> None:
    req = request("from Raipur to Varanasi then Atlantis by train for 4 days")
    _, plan = await run(req, FakeProviders())
    assert plan.skipped == ["Atlantis"]
    assert any("Could not locate: Atlantis" in w for w in plan.itinerary.warnings)


async def test_geocoder_outage_is_reported_not_raised_raw() -> None:
    providers = FakeProviders(geocoder=FakeGeocoder(fail=True))
    with pytest.raises(PlanningError, match="map service"):
        await run(request("from Raipur to Varanasi by road"), providers)


async def test_road_trip_without_a_route_cannot_be_planned() -> None:
    providers = FakeProviders(router=FakeRouter(fail=True))
    with pytest.raises(PlanningError, match="drivable route"):
        await run(request("from Raipur to Varanasi by road"), providers)


async def test_missing_road_route_falls_back_for_train_and_flight() -> None:
    providers = FakeProviders(router=FakeRouter(fail=True, fail_legs=True))
    _, plan = await run(request("from Raipur to Varanasi by train for 3 days"), providers)
    assert any("straight-line estimate" in w for w in plan.itinerary.warnings)


async def test_routing_outage_mid_plan_uses_straight_lines_and_says_so() -> None:
    providers = FakeProviders(router=FakeRouter(fail_legs=True))
    _, plan = await run(request("from Raipur to Varanasi by road for 6 days"), providers)
    assert any("straight-line estimates" in w for w in plan.itinerary.warnings)


async def test_sight_provider_outage_still_gives_a_valid_plan_with_a_warning() -> None:
    providers = FakeProviders(places=FakePlaces(fail=True))
    _, plan = await run(request("from Raipur to Varanasi by road for 5 days"), providers)
    assert any("sightseeing data could not be loaded" in w for w in plan.itinerary.warnings)
    assert plan.extras.places == {}


async def test_missing_hotels_become_a_visible_placeholder() -> None:
    providers = FakeProviders(hotels=FakeHotels(none=True))
    _, plan = await run(request("from Raipur to Varanasi by road for 5 days"), providers)
    stays = [s for d in plan.itinerary.days for s in d.stops if s.id.startswith("stay-")]
    assert stays
    assert all(s.name.startswith("Stay in ") and s.warnings for s in stays)


async def test_more_or_fewer_places_changes_how_many_sights_are_picked() -> None:
    base = request("from Raipur to Varanasi by train for 2 days")
    count = {}
    for label, extra in (("fewer", -1), ("normal", 0), ("more", 2)):
        _, plan = await run(base.model_copy(update={"extra_places": extra}), FakeProviders())
        count[label] = len(plan.extras.places)
    assert count["fewer"] < count["normal"] < count["more"]


async def test_budget_overrun_is_flagged() -> None:
    req = request("from Raipur to Varanasi by road for 7 days, budget 5000")
    _, plan = await run(req, FakeProviders())
    assert any("over your ₹5,000 budget" in w for w in plan.itinerary.warnings)
    assert plan.itinerary.budget_inr == 5000

import pytest
from fake_providers import (
    FakeGeocoder,
    FakeHotels,
    FakePlaces,
    FakeProviders,
    FakeRouter,
    FakeSacredSites,
)
from pathik.application.route_planner import DoneEvent, PlanningError, StepEvent, plan_route
from pathik.domain.geo import LatLon
from pathik.domain.itinerary import Itinerary, StopType
from pathik.domain.route_request import RouteRequest, parse_route_request
from pathik.domain.trip import GeoPlace, Place, RoutePlan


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


async def test_city_only_trip_builds_local_sightseeing_days_without_hotels() -> None:
    center = GeoPlace("nominatim:hyderabad", "Hyderabad", 17.385, 78.4867, "Telangana")
    providers = FakeProviders(geocoder=FakeGeocoder(named_places={"hyderabad": center}))
    providers.places.items.extend(
        FakePlaces._place(
            9000 + index,
            f"Hyderabad Sight {index}",
            LatLon(center.lat + index * 0.005, center.lon + index * 0.005),
            "sight",
            10 - index,
        )
        for index in range(1, 7)
    )
    req = request("plan 2 days trip to explore city Hyderabad")
    steps, plan = await run(req, providers)

    assert steps == ["geocode", "route", "places", "legs"]
    assert plan.extras.mode == "local"
    assert plan.extras.route_label == "Hyderabad"
    assert plan.extras.options == []
    assert plan.extras.days == 2 and plan.extras.nights == 0
    assert plan.extras.costs[0].label == "Local transport (estimate)"
    assert all(stop.kind != StopType.STAY for day in plan.itinerary.days for stop in day.stops)
    assert all(
        stop.source_id in plan.itinerary.tool_result_ids
        for day in plan.itinerary.days
        for stop in day.stops
    )
    assert all(
        any(stop.kind == StopType.SIGHT for stop in day.stops) for day in plan.itinerary.days
    )
    assert plan.extras.distance_km > 0
    assert plan.extras.travel_minutes > 0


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


async def test_verified_sacred_sites_are_added_to_destination_days() -> None:
    site = Place(
        page_id=123456,
        title="Kashi Vishwanath Temple",
        description="Jyotirlinga; Hindu temple",
        lat=25.3109,
        lon=83.0109,
        kind=StopType.TEMPLE,
        score=12,
        url="https://www.wikidata.org/wiki/Q123456",
        source_id="wikidata:Q123456",
        wikidata_id="Q123456",
    )
    providers = FakeProviders(sacred_sites=FakeSacredSites([site]))
    _, plan = await run(request("from Raipur to Varanasi by train for 3 days"), providers)

    stop = next(
        stop
        for day in plan.itinerary.days
        for stop in day.stops
        if stop.source_id == "wikidata:Q123456"
    )
    assert stop.kind == StopType.TEMPLE
    assert stop.name == "Kashi Vishwanath Temple"
    assert stop.source_id in plan.itinerary.tool_result_ids
    assert plan.extras.places[stop.id].description.startswith("Jyotirlinga")


async def test_named_must_visit_site_is_routed_and_marked_as_a_temple() -> None:
    providers = FakeProviders(
        geocoder=FakeGeocoder(
            named_places={
                "udaipur": GeoPlace("nominatim:udaipur", "Udaipur", 24.5854, 73.7125, "Rajasthan")
            }
        )
    )
    _, plan = await run(
        request(
            "from Jaipur to Udaipur by train for 3 days; include sacred sites like Khatu Shyam"
        ),
        providers,
    )

    stop = next(
        stop
        for day in plan.itinerary.days
        for stop in day.stops
        if stop.source_id == "nominatim:temple1"
    )
    assert stop.kind == StopType.TEMPLE
    assert stop.name == "Khatu Shyam Ji Temple"
    assert "Khatu Shyam Ji Temple" in plan.extras.route_label
    assert stop.source_id in plan.itinerary.tool_result_ids
    assert "Khatu Shyam, Rajasthan, India" in providers.geocoder.queries


async def test_named_site_resolved_outside_the_trip_region_is_excluded() -> None:
    wrong_region = Place(
        page_id=765433,
        title="Gorakhnath Math",
        description="Hindu temple",
        lat=26.7739,
        lon=83.3578,
        kind=StopType.TEMPLE,
        score=12,
        url="https://www.wikidata.org/wiki/Q765433",
        source_id="wikidata:Q765433",
        wikidata_id="Q765433",
    )
    geocoder = FakeGeocoder(
        named_places={
            "udaipur": GeoPlace("nominatim:udaipur", "Udaipur", 24.5854, 73.7125, "Rajasthan"),
            "khatu shyam, rajasthan, india": GeoPlace(
                "nominatim:wrong-temple", "Khatu Shyam", 26.7794, 83.3614, "Uttar Pradesh"
            ),
        }
    )
    _, plan = await run(
        request(
            "from Jaipur to Udaipur by train for 3 days; include sacred sites like Khatu Shyam"
        ),
        FakeProviders(
            geocoder=geocoder,
            sacred_sites=FakeSacredSites([wrong_region]),
        ),
    )

    assert not any(
        stop.source_id == "nominatim:wrong-temple" or stop.source_id == "wikidata:Q765433"
        for day in plan.itinerary.days
        for stop in day.stops
    )
    assert any(
        "could not be verified in Rajasthan" in warning for warning in plan.itinerary.warnings
    )


async def test_sacred_interest_loads_region_results_near_the_route() -> None:
    site = Place(
        page_id=765432,
        title="Delhi Sacred Shrine",
        description="Hindu temple",
        lat=28.62,
        lon=77.21,
        kind=StopType.TEMPLE,
        score=12,
        url="https://www.wikidata.org/wiki/Q765432",
        source_id="wikidata:Q765432",
        wikidata_id="Q765432",
    )
    sacred_sites = FakeSacredSites(regions={"Delhi": [site]})
    _, plan = await run(
        request("from Jaipur to Delhi by train for 3 days; include sacred sites"),
        FakeProviders(sacred_sites=sacred_sites),
    )

    assert "Delhi" in sacred_sites.region_queries
    assert any(
        stop.source_id == "wikidata:Q765432" for day in plan.itinerary.days for stop in day.stops
    )
    assert any("cannot guarantee every temple" in warning for warning in plan.itinerary.warnings)


async def test_sacred_site_provider_outage_is_reported_in_the_plan() -> None:
    providers = FakeProviders(sacred_sites=FakeSacredSites(fail=True))
    _, plan = await run(request("from Raipur to Varanasi by train for 3 days"), providers)

    assert any(
        "temple and pilgrimage-site data could not be loaded" in warning
        for warning in plan.itinerary.warnings
    )


async def test_budget_overrun_is_flagged() -> None:
    req = request("from Raipur to Varanasi by road for 7 days, budget 5000")
    _, plan = await run(req, FakeProviders())
    assert any("over your ₹5,000 budget" in w for w in plan.itinerary.warnings)
    assert plan.itinerary.budget_inr == 5000

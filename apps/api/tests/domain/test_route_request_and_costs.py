from pathik.domain.costs import compare_modes
from pathik.domain.formatting import format_inr, hours_minutes
from pathik.domain.geo import LatLon
from pathik.domain.route_request import parse_budget, parse_route_request


def test_parses_the_road_trip_prompt_from_the_brief() -> None:
    request = parse_route_request(
        "Plan a trip from Raipur to varanasi by road for 7 days and also include must visit "
        "stops in between to visit.",
        None,
    )
    assert request is not None
    assert request.waypoints == ["Raipur", "Varanasi"]
    assert request.mode == "road"
    assert request.days == 7
    assert request.travellers == 2
    assert request.round_trip is False


def test_parses_a_multi_city_trip_without_choosing_a_mode() -> None:
    request = parse_route_request("Plan my trip from raipur to jaipur and back to delhi", None)
    assert request is not None
    assert request.waypoints == ["Raipur", "Jaipur", "Delhi"]
    assert request.mode is None
    assert request.days is None


def test_parses_a_city_only_sightseeing_request() -> None:
    request = parse_route_request("plan 2 days trip to explore city hyderabad", None)
    assert request is not None
    assert request.waypoints == ["Hyderabad", "Hyderabad"]
    assert request.mode == "local"
    assert request.days == 2
    assert request.round_trip is False


def test_city_only_request_defaults_to_two_days_and_handles_follow_up() -> None:
    request = parse_route_request("I want to explore Hyderabad only", None)
    assert request is not None
    assert request.waypoints == ["Hyderabad", "Hyderabad"]
    assert request.mode == "local"
    assert request.days == 2

    updated = parse_route_request("make it 3 days", request)
    assert updated is not None
    assert updated.mode == "local"
    assert updated.days == 3


def test_current_city_and_month_duration_are_parsed_before_sightseeing_text() -> None:
    request = parse_route_request(
        "I am in hyderabad for 1 month and I want to explore the complete city with all the "
        "famous restaurants, temples, shops and nearby places. Can you plan an itinerary for me",
        None,
    )

    assert request is not None
    assert request.waypoints == ["Hyderabad", "Hyderabad"]
    assert request.mode == "local"
    assert request.days == 30


def test_complete_city_without_a_place_does_not_become_a_destination() -> None:
    request = parse_route_request(
        "I want to explore the complete city with all the famous restaurants and shops",
        None,
    )

    assert request is None


def test_city_correction_retargets_the_previous_local_plan() -> None:
    previous = parse_route_request("I want to explore Bengaluru", None)
    assert previous is not None

    corrected = parse_route_request(
        "I asked about Hyderabad why are you planning for Bengaluru?", previous
    )

    assert corrected is not None
    assert corrected.waypoints == ["Hyderabad", "Hyderabad"]
    assert corrected.mode == "local"


def test_temple_visit_does_not_become_a_city_trip_edit() -> None:
    previous = parse_route_request("from Raipur to Varanasi by train for 3 days", None)
    assert previous is not None

    updated = parse_route_request("visit Somnath temple", previous)

    assert updated is not None
    assert updated.waypoints == previous.waypoints
    assert updated.mode == "train"


def test_round_trip_returns_to_the_origin() -> None:
    request = parse_route_request("trip from Pune to Goa and back by train, 4 people", None)
    assert request is not None
    assert request.waypoints == ["Pune", "Goa", "Pune"]
    assert request.round_trip is True
    assert request.mode == "train"
    assert request.travellers == 4


def test_follow_up_messages_update_the_previous_request() -> None:
    first = parse_route_request("from Raipur to Varanasi", None)
    assert first is not None
    by_train = parse_route_request("go by train", first)
    assert by_train is not None
    assert by_train.waypoints == first.waypoints
    assert by_train.mode == "train"
    tuned = parse_route_request("mileage 18, petrol 105, 6 people", by_train)
    assert tuned is not None
    assert (tuned.mileage_kmpl, tuned.fuel_price_inr, tuned.travellers) == (18, 105, 6)


def test_everyday_phrasing_is_read_by_the_rules_too() -> None:
    request = parse_route_request("take me from Raipur to Banaras, 4 of us, in my own car", None)
    assert request is not None
    assert request.waypoints == ["Raipur", "Banaras"]
    assert (request.mode, request.travellers) == ("road", 4)


def test_sacred_site_preferences_and_named_must_visit_places_are_parsed() -> None:
    request = parse_route_request(
        "from Jaipur to Delhi by train for 4 days; include temples, jyotirlingas and "
        "shakti peethas like Khatu Shyam, Somnath etc",
        None,
    )
    assert request is not None
    assert request.interests == ["sacred sites"]
    assert request.must_visit == ["Khatu Shyam", "Somnath"]


def test_region_only_follow_up_updates_the_existing_trip_scope() -> None:
    first = parse_route_request("from Jaipur to Jaisalmer by train for 10 days", None)
    assert first is not None

    scoped = parse_route_request(
        "If I am saving only to include places in Rajasthan why are you including places in UP?",
        first,
    )

    assert scoped is not None
    assert scoped.waypoints == first.waypoints
    assert scoped.region_scope == "Rajasthan"


def test_pace_requests_adjust_sights_per_day_within_limits() -> None:
    first = parse_route_request("from Raipur to Varanasi by train for 3 days", None)
    assert first is not None and first.extra_places == 0
    more = parse_route_request("add some more places", first)
    assert more is not None and more.waypoints == first.waypoints and more.extra_places == 1
    most = parse_route_request("even more things to see", more)
    most = parse_route_request("more sights please", most)  # type: ignore[arg-type]
    most = parse_route_request("pack more in", most)  # type: ignore[arg-type]
    assert most is not None and most.extra_places == 3  # capped
    fewer = parse_route_request("fewer places, a slower pace", first)
    assert fewer is not None and fewer.extra_places == -1
    assert parse_route_request("add some more places", None) is None  # nothing to change yet


def test_text_without_places_or_settings_is_not_a_route_request() -> None:
    assert parse_route_request("hello there", None) is None
    assert parse_route_request("by train", None) is None


def test_settings_are_clamped_to_sensible_ranges() -> None:
    first = parse_route_request("from Raipur to Varanasi by road", None)
    request = parse_route_request("mileage 99 and 40 days", first)
    assert request is not None
    assert request.mileage_kmpl == 40
    assert request.days == 30


def test_budget_parsing() -> None:
    assert parse_budget("budget ₹6,000") == 6000
    assert parse_budget("about 5k") == 5000
    assert parse_budget("Rs. 12000") == 12000
    assert parse_budget("only ₹300") is None
    assert parse_budget("no money talk") is None


def test_indian_number_grouping() -> None:
    assert format_inr(950) == "₹950"
    assert format_inr(27713) == "₹27,713"
    assert format_inr(1234567) == "₹12,34,567"
    assert hours_minutes(643) == "10 h 43 min"
    assert hours_minutes(120) == "2 h"
    assert hours_minutes(45) == "45 min"


def test_mode_comparison_orders_cost_and_time_sensibly() -> None:
    from pathik.domain.costs import LegInfo

    request = parse_route_request("from Raipur to Varanasi", None)
    assert request is not None
    leg = LegInfo(
        "Raipur", "Varanasi", 700, 700 / 55 * 60 * 1.2, LatLon(21.24, 81.63), LatLon(25.32, 82.97)
    )
    options = {o.id: o for o in compare_modes([leg], request)}
    assert set(options) == {"road", "train-3ac", "train-sl", "flight"}
    assert options["flight"].total_minutes < options["train-3ac"].total_minutes
    assert options["train-sl"].total_cost_inr < options["train-3ac"].total_cost_inr
    assert options["road"].legs[0].from_ == "Raipur"
    assert options["road"].model_dump(by_alias=True)["legs"][0]["from"] == "Raipur"

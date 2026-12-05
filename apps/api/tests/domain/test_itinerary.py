from datetime import date

import pytest
from pathik.domain.itinerary import Coordinate, Itinerary, ItineraryDay, Leg, Stop, StopType
from pydantic import ValidationError


def _stop(stop_id: str, source_id: str = "places-1") -> Stop:
    return Stop(
        id=stop_id,
        name=stop_id.title(),
        kind=StopType.SIGHT,
        coordinate=Coordinate(latitude=25.3, longitude=83.0),
        source_id=source_id,
    )


def _leg(start: str, end: str, minutes: int = 30) -> Leg:
    coordinate = Coordinate(latitude=25.3, longitude=83.0)
    return Leg(
        from_stop_id=start,
        to_stop_id=end,
        distance_km=10,
        travel_minutes=minutes,
        geometry=(coordinate, coordinate),
        source_id="route-1",
    )


def _itinerary(day: ItineraryDay, **overrides: object) -> Itinerary:
    values: dict[str, object] = {
        "id": "trip-1",
        "title": "Banaras",
        "days": (day,),
        "tool_result_ids": frozenset({"places-1", "route-1"}),
    }
    values.update(overrides)
    return Itinerary.model_validate(values)


def test_accepts_grounded_itinerary_and_labels_unverified_cost() -> None:
    stop = _stop("sarnath")
    day = ItineraryDay(
        day_number=1,
        date=date(2026, 12, 4).isoformat(),
        stops=(stop,),
    )
    itinerary = _itinerary(day)

    assert itinerary.days[0].stops[0].cost_verified is False
    assert itinerary.days[0].stops[0].estimated_cost_inr is None


def test_rejects_stop_without_tool_result_provenance() -> None:
    with pytest.raises(ValidationError, match="no matching tool result"):
        _itinerary(ItineraryDay(day_number=1, stops=(_stop("sarnath", "unknown"),)))


def test_rejects_duplicate_stop_ids_across_days() -> None:
    day_one = ItineraryDay(day_number=1, stops=(_stop("same"),))
    day_two = ItineraryDay(day_number=2, stops=(_stop("same"),))

    with pytest.raises(ValidationError, match="duplicate stop id"):
        _itinerary(ItineraryDay.model_validate(day_one.model_dump()), days=(day_one, day_two))


def test_rejects_driving_time_over_daily_limit() -> None:
    day = ItineraryDay(
        day_number=1,
        stops=(_stop("start"), _stop("end")),
        legs=(_leg("start", "end", 481),),
    )

    with pytest.raises(ValidationError, match="exceeds the daily driving limit"):
        _itinerary(day)


def test_requires_legs_to_follow_stop_order() -> None:
    with pytest.raises(ValidationError, match="adjacent pair"):
        ItineraryDay(
            day_number=1,
            stops=(_stop("a"), _stop("b"), _stop("c")),
            legs=(_leg("a", "c"),),
        )


def test_rejects_invalid_coordinates() -> None:
    with pytest.raises(ValidationError):
        Coordinate(latitude=91, longitude=0)

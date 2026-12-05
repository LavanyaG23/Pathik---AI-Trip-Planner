import pytest
from pathik.domain.planning_rules import RouteLegDuration, split_route_into_days


def test_splits_contiguous_legs_at_daily_limit() -> None:
    legs = (
        RouteLegDuration("a", "b", 300),
        RouteLegDuration("b", "c", 240),
        RouteLegDuration("c", "d", 120),
    )

    days = split_route_into_days(legs, daily_limit_minutes=480)

    assert [[leg.start_id for leg in day] for day in days] == [["a"], ["b", "c"]]
    assert [sum(leg.travel_minutes for leg in day) for day in days] == [300, 360]


def test_empty_route_has_no_days() -> None:
    assert split_route_into_days(()) == ()


@pytest.mark.parametrize("limit", [0, -1])
def test_rejects_non_positive_daily_limit(limit: int) -> None:
    with pytest.raises(ValueError, match="must be positive"):
        split_route_into_days((), daily_limit_minutes=limit)


def test_rejects_non_contiguous_route() -> None:
    legs = (RouteLegDuration("a", "b", 10), RouteLegDuration("c", "d", 10))

    with pytest.raises(ValueError, match="contiguous"):
        split_route_into_days(legs)


def test_requires_provider_split_for_a_leg_longer_than_a_day() -> None:
    with pytest.raises(ValueError, match="overnight split point"):
        split_route_into_days((RouteLegDuration("a", "b", 481),))

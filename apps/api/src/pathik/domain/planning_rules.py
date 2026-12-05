from dataclasses import dataclass


@dataclass(frozen=True)
class RouteLegDuration:
    """A routed section that must remain intact when assigning overnight days."""

    start_id: str
    end_id: str
    travel_minutes: int

    def __post_init__(self) -> None:
        if not self.start_id or not self.end_id:
            raise ValueError("route leg endpoints are required")
        if self.travel_minutes < 0:
            raise ValueError("travel duration cannot be negative")


def split_route_into_days(
    legs: tuple[RouteLegDuration, ...],
    daily_limit_minutes: int = 480,
) -> tuple[tuple[RouteLegDuration, ...], ...]:
    """Group ordered route legs without exceeding the daily driving allowance."""
    if daily_limit_minutes <= 0:
        raise ValueError("daily driving limit must be positive")
    if not legs:
        return ()

    days: list[tuple[RouteLegDuration, ...]] = []
    current_day: list[RouteLegDuration] = []
    current_minutes = 0
    previous_end: str | None = None

    for leg in legs:
        if leg.travel_minutes > daily_limit_minutes:
            raise ValueError(
                f"leg {leg.start_id}->{leg.end_id} exceeds the daily driving limit; "
                "the route provider must supply an overnight split point"
            )
        if previous_end is not None and leg.start_id != previous_end:
            raise ValueError("route legs must be contiguous and in travel order")
        if current_day and current_minutes + leg.travel_minutes > daily_limit_minutes:
            days.append(tuple(current_day))
            current_day = []
            current_minutes = 0
        current_day.append(leg)
        current_minutes += leg.travel_minutes
        previous_end = leg.end_id

    if current_day:
        days.append(tuple(current_day))
    return tuple(days)

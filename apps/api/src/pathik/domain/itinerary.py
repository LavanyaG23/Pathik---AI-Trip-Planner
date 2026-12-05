from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StopType(StrEnum):
    ORIGIN = "origin"
    DESTINATION = "destination"
    SIGHT = "sight"
    TEMPLE = "temple"
    EVENT = "event"
    SHOPPING = "shopping"
    FOOD = "food"
    STAY = "stay"
    TRANSIT = "transit"


class Coordinate(StrictModel):
    latitude: Annotated[float, Field(ge=-90, le=90)]
    longitude: Annotated[float, Field(ge=-180, le=180)]


class Stop(StrictModel):
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    kind: StopType
    coordinate: Coordinate
    source_id: str = Field(min_length=1, max_length=200)
    optional: bool = False
    selected: bool = True
    date: str | None = None
    estimated_cost_inr: Annotated[float, Field(ge=0)] | None = None
    cost_verified: bool = False
    opening_hours: str | None = None
    opening_hours_verified: bool = False
    warnings: tuple[str, ...] = ()


class Leg(StrictModel):
    from_stop_id: str = Field(min_length=1, max_length=100)
    to_stop_id: str = Field(min_length=1, max_length=100)
    distance_km: Annotated[float, Field(ge=0)]
    travel_minutes: Annotated[int, Field(ge=0)]
    geometry: tuple[Coordinate, ...] = Field(min_length=2)
    source_id: str = Field(min_length=1, max_length=200)


class ItineraryDay(StrictModel):
    day_number: Annotated[int, Field(ge=1)]
    date: str | None = None
    stops: tuple[Stop, ...] = Field(min_length=1)
    legs: tuple[Leg, ...] = ()

    @model_validator(mode="after")
    def legs_follow_stop_order(self) -> ItineraryDay:
        expected = list(zip(self.stops, self.stops[1:], strict=False))
        actual = [(leg.from_stop_id, leg.to_stop_id) for leg in self.legs]
        if actual != [(start.id, end.id) for start, end in expected]:
            raise ValueError("legs must connect each adjacent pair of stops in order")
        return self


class Itinerary(StrictModel):
    id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    days: tuple[ItineraryDay, ...] = Field(min_length=1)
    tool_result_ids: frozenset[str] = Field(min_length=1)
    daily_driving_limit_minutes: Annotated[int, Field(gt=0)] = 480
    budget_inr: Annotated[float, Field(gt=0)] | None = None
    warnings: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_grounding_and_limits(self) -> Itinerary:
        if [day.day_number for day in self.days] != list(range(1, len(self.days) + 1)):
            raise ValueError("day numbers must be sequential, starting at 1")

        seen_stops: set[str] = set()
        for day in self.days:
            for stop in day.stops:
                if stop.id in seen_stops:
                    raise ValueError(f"duplicate stop id: {stop.id}")
                seen_stops.add(stop.id)
                if stop.source_id not in self.tool_result_ids:
                    raise ValueError(f"stop {stop.id} has no matching tool result")
            for leg in day.legs:
                if leg.source_id not in self.tool_result_ids:
                    raise ValueError(
                        f"leg {leg.from_stop_id}->{leg.to_stop_id} has no matching tool result"
                    )
            total_drive_minutes = sum(leg.travel_minutes for leg in day.legs)
            if total_drive_minutes > self.daily_driving_limit_minutes:
                raise ValueError(
                    f"day {day.day_number} exceeds the daily driving limit "
                    f"({total_drive_minutes} > {self.daily_driving_limit_minutes} minutes)"
                )
        return self

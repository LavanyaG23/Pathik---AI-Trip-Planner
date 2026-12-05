"""Cost assumptions and the road/train/flight comparison. A port of ``route/costs.ts``.

Every number here is a rough planning assumption, not a live price, and the planner surfaces
them to the user as assumptions.
"""

import math
from dataclasses import dataclass

from pathik.domain.geo import LatLon, haversine_km
from pathik.domain.route_request import RouteRequest, TravelMode
from pathik.domain.trip import ModeLeg, ModeOption

TRAFFIC_FACTOR = 1.2
TOLL_INR_PER_KM = 1.8
FOOD_INR_PER_PERSON_DAY = 700
LOCAL_TRANSPORT_INR_PER_DAY = 800
DEFAULT_ROOM_INR = 2000
LOCAL_DRIVING_KM_PER_DAY = 40
RAIL_KM_FACTOR = 0.95
RAIL_KMH = 58
FLIGHT_KMH = 760
FLIGHT_OVERHEAD_MIN = 150

TRAIN_CLASSES = (
    ("train-3ac", "Train · 3AC", 1.3, 150),
    ("train-sl", "Train · Sleeper", 0.5, 100),
)


@dataclass(frozen=True)
class LegInfo:
    from_name: str
    to_name: str
    road_km: float
    road_minutes: float
    start: LatLon
    end: LatLon


def rooms_for(travellers: int) -> int:
    return math.ceil(travellers / 2)


def fuel_cost(km: float, req: RouteRequest) -> float:
    return km / req.mileage_kmpl * req.fuel_price_inr


def toll_cost(km: float) -> float:
    return km * TOLL_INR_PER_KM


def travel_days_for(minutes: float, hours_per_day: float) -> int:
    return max(1, math.ceil(minutes / (hours_per_day * 60)))


def _round(value: float) -> int:
    """Round half up, like the prototype, rather than Python's banker's rounding."""
    return math.floor(value + 0.5)


def _trip_total(
    mode: TravelMode, transport_inr: float, req: RouteRequest, travel_days: int, leg_count: int
) -> int:
    days = max(req.days or 0, travel_days + (0 if req.days else leg_count))
    hotels = (days - 1) * rooms_for(req.travellers) * DEFAULT_ROOM_INR
    food = days * req.travellers * FOOD_INR_PER_PERSON_DAY
    local = (
        fuel_cost(days * LOCAL_DRIVING_KM_PER_DAY, req)
        if mode == "road"
        else days * LOCAL_TRANSPORT_INR_PER_DAY
    )
    return _round(transport_inr + hotels + food + local)


def compare_modes(legs: list[LegInfo], req: RouteRequest) -> list[ModeOption]:
    """Road vs train vs flight for the whole route, from real road distances plus estimates."""
    options: list[ModeOption] = []

    road_legs = [
        ModeLeg(
            from_=leg.from_name,
            to=leg.to_name,
            distance_km=_round(leg.road_km),
            minutes=_round(leg.road_minutes),
            cost_inr=_round(fuel_cost(leg.road_km, req) + toll_cost(leg.road_km)),
        )
        for leg in legs
    ]
    road_travel_days = sum(
        travel_days_for(leg.road_minutes, req.drive_hours_per_day) for leg in legs
    )
    options.append(
        ModeOption(
            id="road",
            mode="road",
            label="Road · own car",
            legs=road_legs,
            total_minutes=sum(leg.minutes for leg in road_legs),
            total_cost_inr=_trip_total(
                "road", sum(leg.cost_inr for leg in road_legs), req, road_travel_days, len(legs)
            ),
            note=(
                f"Fuel at {req.mileage_kmpl:g} km/l and ₹{req.fuel_price_inr:g}/l plus estimated "
                "tolls, shared by everyone. Night halts needed."
            ),
        )
    )

    for class_id, label, per_km, base in TRAIN_CLASSES:
        train_legs = []
        for leg in legs:
            km = leg.road_km * RAIL_KM_FACTOR
            train_legs.append(
                ModeLeg(
                    from_=leg.from_name,
                    to=leg.to_name,
                    distance_km=_round(km),
                    minutes=_round(km / RAIL_KMH * 60 + 30),
                    cost_inr=_round((km * per_km + base) * req.travellers),
                )
            )
        options.append(
            ModeOption(
                id=class_id,
                mode="train",
                label=label,
                legs=train_legs,
                total_minutes=sum(leg.minutes for leg in train_legs),
                total_cost_inr=_trip_total(
                    "train", sum(leg.cost_inr for leg in train_legs), req, len(legs), len(legs)
                ),
                note=(
                    "Fare estimated from distance for all travellers. Check IRCTC for real "
                    "trains, timings and availability."
                ),
            )
        )

    flight_legs = []
    for leg in legs:
        km = haversine_km(leg.start, leg.end)
        flight_legs.append(
            ModeLeg(
                from_=leg.from_name,
                to=leg.to_name,
                distance_km=_round(km),
                minutes=_round(km / FLIGHT_KMH * 60 + FLIGHT_OVERHEAD_MIN),
                cost_inr=_round(max(2800, 2200 + 3 * km) * req.travellers),
            )
        )
    short_hop = any(leg.distance_km < 350 for leg in flight_legs)
    options.append(
        ModeOption(
            id="flight",
            mode="flight",
            label="Flight · economy",
            legs=flight_legs,
            total_minutes=sum(leg.minutes for leg in flight_legs),
            total_cost_inr=_trip_total(
                "flight", sum(leg.cost_inr for leg in flight_legs), req, len(legs), len(legs)
            ),
            note=(
                "Includes a short hop (under 350 km) where a flight is rarely worth it. Fares "
                "are estimates; direct flights may not exist."
                if short_hop
                else "Fare estimated from distance, with about 2.5 h for airport transfer and "
                "check-in. Direct flights may not exist."
            ),
        )
    )
    return options

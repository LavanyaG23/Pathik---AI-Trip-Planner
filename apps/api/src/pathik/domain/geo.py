"""Geometry helpers shared by the route planner. Pure functions, no I/O."""

import math
from dataclasses import dataclass
from typing import Protocol

EARTH_RADIUS_KM = 6371.0


@dataclass(frozen=True)
class LatLon:
    lat: float
    lon: float


class HasPosition(Protocol):
    @property
    def lat(self) -> float: ...

    @property
    def lon(self) -> float: ...


def pos(p: HasPosition) -> LatLon:
    return LatLon(p.lat, p.lon)


def haversine_km(a: HasPosition, b: HasPosition) -> float:
    dlat = math.radians(b.lat - a.lat)
    dlon = math.radians(b.lon - a.lon)
    h = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(a.lat)) * math.cos(math.radians(b.lat)) * math.sin(dlon / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(h))


def decimate[T](points: list[T], limit: int) -> list[T]:
    """At most ``limit`` evenly spaced points, always keeping the first and last."""
    if len(points) <= limit or limit < 2:
        return points
    step = (len(points) - 1) / (limit - 1)
    return [points[round(i * step)] for i in range(limit)]


def cumulative_km(points: list[LatLon]) -> list[float]:
    cumulative = [0.0]
    for previous, current in zip(points, points[1:], strict=False):
        cumulative.append(cumulative[-1] + haversine_km(previous, current))
    return cumulative


def point_at_km(points: list[LatLon], cumulative: list[float], km: float) -> LatLon:
    target = max(0.0, min(km, cumulative[-1]))
    lo, hi = 0, len(cumulative) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if cumulative[mid] < target:
            lo = mid + 1
        else:
            hi = mid
    return points[lo]


def nearest_index(points: list[LatLon], target: HasPosition) -> int:
    best, best_distance = 0, math.inf
    for index, point in enumerate(points):
        distance = haversine_km(point, target)
        if distance < best_distance:
            best, best_distance = index, distance
    return best

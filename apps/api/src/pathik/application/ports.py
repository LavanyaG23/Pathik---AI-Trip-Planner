from collections.abc import Sequence
from typing import Protocol

from pathik.domain.itinerary import Coordinate, Leg, Stop


class Geocoder(Protocol):
    async def geocode(self, place: str) -> tuple[str, Coordinate]: ...


class Router(Protocol):
    async def route(self, origin: Coordinate, destination: Coordinate) -> Sequence[Leg]: ...


class PlacesProvider(Protocol):
    async def search(self, center: Coordinate, category: str) -> Sequence[Stop]: ...

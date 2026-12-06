"""What the application needs from the outside world. Adapters implement these."""

from typing import Protocol

from pathik.domain.geo import LatLon
from pathik.domain.trip import GeoPlace, Hotel, Place, RoutedLeg


class ProviderError(Exception):
    """A provider could not answer. The planner decides whether to degrade or give up."""


class Geocoder(Protocol):
    async def geocode(self, query: str) -> GeoPlace | None:
        """The best match for a place name, or None when nothing matches."""
        ...

    async def reverse_town(self, point: LatLon) -> GeoPlace:
        """The town nearest a point; a generic placeholder when it cannot be named."""
        ...


class Router(Protocol):
    async def overview(self, start: LatLon, end: LatLon) -> RoutedLeg:
        """The full road route between two places. Raises ``ProviderError`` when there is none."""
        ...

    async def legs(self, points: list[LatLon]) -> list[RoutedLeg]:
        """One road leg between each adjacent pair of points, in order."""
        ...


class PlacesProvider(Protocol):
    async def nearby(self, center: LatLon) -> list[Place]:
        """Notable sights within about ten kilometres. Raises ``ProviderError`` on failure."""
        ...


class SacredSitesProvider(Protocol):
    async def nearby(self, center: LatLon, radius_m: int = 25000) -> list[Place]:
        """Structured Hindu sacred sites near a point, with verifiable source identifiers."""
        ...

    async def in_region(self, region: str) -> list[Place]:
        """Structured Hindu sacred sites within a named administrative area."""
        ...


class HotelsProvider(Protocol):
    async def find(self, center: LatLon) -> list[Hotel]:
        """A few hotel suggestions near a point; empty when none are known."""
        ...


class Providers(Protocol):
    @property
    def geocoder(self) -> Geocoder: ...

    @property
    def router(self) -> Router: ...

    @property
    def places(self) -> PlacesProvider: ...

    @property
    def sacred_sites(self) -> SacredSitesProvider: ...

    @property
    def hotels(self) -> HotelsProvider: ...

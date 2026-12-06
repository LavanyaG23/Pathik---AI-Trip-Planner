"""In-memory providers laid over a straight line between two real cities, for planner tests."""

from pathik.application.ports import ProviderError
from pathik.domain.geo import LatLon, haversine_km
from pathik.domain.trip import GeoPlace, Hotel, Place, RoutedLeg

CITIES = {
    "raipur": GeoPlace("nominatim:node1", "Raipur", 21.2379, 81.6337, "Chhattisgarh"),
    "varanasi": GeoPlace("nominatim:node2", "Varanasi", 25.3176, 82.9739, "Uttar Pradesh"),
    "jaipur": GeoPlace("nominatim:node3", "Jaipur", 26.9124, 75.7873, "Rajasthan"),
    "delhi": GeoPlace("nominatim:node4", "Delhi", 28.6139, 77.2090, "Delhi"),
}
NAMED_SITES = {
    "khatu shyam": GeoPlace(
        "nominatim:wrong-temple", "Khatu Shyam", 26.7794, 83.3614, "Uttar Pradesh"
    ),
    "khatu shyam, rajasthan, india": GeoPlace(
        "nominatim:temple1", "Khatu Shyam Ji Temple", 27.365, 75.4, "Rajasthan"
    ),
}


def interpolate(a: LatLon, b: LatLon, steps: int = 40) -> list[LatLon]:
    return [
        LatLon(a.lat + (b.lat - a.lat) * i / steps, a.lon + (b.lon - a.lon) * i / steps)
        for i in range(steps + 1)
    ]


class FakeGeocoder:
    def __init__(
        self, *, fail: bool = False, named_places: dict[str, GeoPlace] | None = None
    ) -> None:
        self.fail = fail
        self.named_places = {**NAMED_SITES, **(named_places or {})}
        self.queries: list[str] = []

    async def geocode(self, query: str) -> GeoPlace | None:
        self.queries.append(query)
        if self.fail:
            raise ProviderError("geocoder down")
        normalized = query.casefold()
        return self.named_places.get(normalized) or CITIES.get(normalized)

    async def reverse_town(self, point: LatLon) -> GeoPlace:
        key = f"{point.lat:.2f},{point.lon:.2f}"
        return GeoPlace(f"nominatim:town{key}", f"Town {key}", point.lat, point.lon)


class FakeRouter:
    def __init__(self, *, fail: bool = False, fail_legs: bool = False) -> None:
        self.fail = fail
        self.fail_legs = fail_legs

    @staticmethod
    def _leg(a: LatLon, b: LatLon) -> RoutedLeg:
        km = haversine_km(a, b) * 1.2
        return RoutedLeg(km, km / 55 * 60, interpolate(a, b))

    async def overview(self, start: LatLon, end: LatLon) -> RoutedLeg:
        if self.fail:
            raise ProviderError("no route")
        return self._leg(start, end)

    async def legs(self, points: list[LatLon]) -> list[RoutedLeg]:
        if self.fail_legs:
            raise ProviderError("routing down")
        return [self._leg(a, b) for a, b in zip(points, points[1:], strict=False)]


class FakePlaces:
    """A sight every ~0.25 degrees on the Raipur-Varanasi line, plus a few in each city."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.items: list[Place] = []
        line = interpolate(
            LatLon(CITIES["raipur"].lat, CITIES["raipur"].lon),
            LatLon(CITIES["varanasi"].lat, CITIES["varanasi"].lon),
            60,
        )
        for index, point in enumerate(line[::3]):
            self.items.append(self._place(1000 + index, f"Fort {index}", point, "fort", 5))
        for city_index, city in enumerate(CITIES.values()):
            for k in range(5):
                point = LatLon(city.lat + 0.01 * k, city.lon + 0.01 * k)
                page = 2000 + city_index * 10 + k
                self.items.append(self._place(page, f"{city.name} Temple {k}", point, "temple", 4))

    @staticmethod
    def _place(page_id: int, title: str, point: LatLon, kind: str, score: int) -> Place:
        from pathik.domain.itinerary import StopType

        return Place(
            page_id=page_id,
            title=title,
            description=f"Notable {kind}",
            lat=point.lat,
            lon=point.lon,
            kind=StopType(kind if kind == "temple" else "sight"),
            score=score,
            url=f"https://en.wikipedia.org/?curid={page_id}",
        )

    async def nearby(self, center: LatLon) -> list[Place]:
        if self.fail:
            raise ProviderError("wikipedia down")
        return [p for p in self.items if haversine_km(center, p) <= 10]


class FakeSacredSites:
    def __init__(
        self,
        places: list[Place] | None = None,
        *,
        regions: dict[str, list[Place]] | None = None,
        fail: bool = False,
    ) -> None:
        self.items = places or []
        self.regions = {name.casefold(): sites for name, sites in (regions or {}).items()}
        self.region_queries: list[str] = []
        self.fail = fail

    async def nearby(self, center: LatLon, radius_m: int = 25000) -> list[Place]:
        if self.fail:
            raise ProviderError("sacred-site data unavailable")
        return [place for place in self.items if haversine_km(center, place) <= radius_m / 1000]

    async def in_region(self, region: str) -> list[Place]:
        if self.fail:
            raise ProviderError("sacred-site data unavailable")
        self.region_queries.append(region)
        return list(self.regions.get(region.casefold(), []))


class FakeHotels:
    def __init__(self, *, none: bool = False) -> None:
        self.none = none

    async def find(self, center: LatLon) -> list[Hotel]:
        if self.none:
            return []
        key = f"{center.lat:.3f}{center.lon:.3f}".replace(".", "").replace("-", "m")
        return [
            Hotel(
                f"nominatim:node{key}{n}",
                f"Hotel {n} {key[:6]}",
                center.lat + 0.001 * n,
                center.lon,
                3 if n == 0 else None,
                2600 if n == 0 else 2000,
            )
            for n in range(3)
        ]


class FakeProviders:
    def __init__(
        self,
        *,
        geocoder: FakeGeocoder | None = None,
        router: FakeRouter | None = None,
        places: FakePlaces | None = None,
        sacred_sites: FakeSacredSites | None = None,
        hotels: FakeHotels | None = None,
    ) -> None:
        self.geocoder = geocoder or FakeGeocoder()
        self.router = router or FakeRouter()
        self.places = places or FakePlaces()
        self.sacred_sites = sacred_sites or FakeSacredSites()
        self.hotels = hotels or FakeHotels()

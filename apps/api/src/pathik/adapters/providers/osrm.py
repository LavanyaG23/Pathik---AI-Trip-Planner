"""Road routing through an OSRM server."""

from typing import Any

from pathik.adapters.providers.http import ProviderClient
from pathik.application.ports import ProviderError
from pathik.domain.geo import LatLon
from pathik.domain.trip import RoutedLeg


def _points(coordinates: list[list[float]]) -> list[LatLon]:
    return [LatLon(lat, lon) for lon, lat in coordinates]


def _path(points: list[LatLon]) -> str:
    return ";".join(f"{p.lon:.5f},{p.lat:.5f}" for p in points)


class OsrmRouter:
    def __init__(self, client: ProviderClient, base_url: str) -> None:
        self._client = client
        self._base = base_url.rstrip("/")

    async def _route(self, points: list[LatLon], params: dict[str, str]) -> dict[str, Any]:
        data = await self._client.get_json(
            f"{self._base}/route/v1/driving/{_path(points)}", params, ttl=86400
        )
        routes = data.get("routes") if isinstance(data, dict) else None
        if not routes or data.get("code") != "Ok":
            raise ProviderError("no road route found")
        route: dict[str, Any] = routes[0]
        return route

    async def overview(self, start: LatLon, end: LatLon) -> RoutedLeg:
        route = await self._route([start, end], {"overview": "full", "geometries": "geojson"})
        geometry = route.get("geometry")
        if not geometry:
            raise ProviderError("no road route found")
        return RoutedLeg(
            route["distance"] / 1000, route["duration"] / 60, _points(geometry["coordinates"])
        )

    async def legs(self, points: list[LatLon]) -> list[RoutedLeg]:
        route = await self._route(
            points, {"overview": "false", "steps": "true", "geometries": "geojson"}
        )
        return [
            RoutedLeg(
                leg["distance"] / 1000,
                leg["duration"] / 60,
                _points(
                    [c for step in leg.get("steps", []) for c in step["geometry"]["coordinates"]]
                ),
            )
            for leg in route["legs"]
        ]

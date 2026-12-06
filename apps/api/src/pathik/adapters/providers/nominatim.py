"""Geocoding, reverse geocoding and hotel search through Nominatim (OpenStreetMap)."""

import re
from collections.abc import Mapping
from typing import Any

from pathik.adapters.providers.http import ProviderClient
from pathik.application.ports import ProviderError
from pathik.domain.geo import LatLon
from pathik.domain.place_rules import hotels_from_items
from pathik.domain.trip import GeoPlace, Hotel

_TRAILING_ADMIN = r"\s+(tahsil|tehsil|taluk|taluka|block|district|division|mandal)$"


class NominatimGeocoder:
    """Nominatim allows one request per second, which the client's minimum interval enforces."""

    def __init__(self, client: ProviderClient, base_url: str) -> None:
        self._client = client
        self._base = base_url.rstrip("/")

    async def _get(self, endpoint: str, params: dict[str, str]) -> Any:
        merged = {"format": "jsonv2", "accept-language": "en", **params}
        return await self._client.get_json(f"{self._base}/{endpoint}", merged, ttl=7 * 86400)

    async def geocode(self, query: str) -> GeoPlace | None:
        # India first, because most requests are domestic; then anywhere.
        for extra in ({"countrycodes": "in"}, {}):
            items = await self._get(
                "search", {"q": query, "limit": "1", "addressdetails": "1", **extra}
            )
            if items:
                return _place(items[0])
        return None

    async def reverse_town(self, point: LatLon) -> GeoPlace:
        fallback = GeoPlace("nominatim:point", "Roadside stop", point.lat, point.lon)
        try:
            item = await self._get(
                "reverse",
                {
                    "lat": str(point.lat),
                    "lon": str(point.lon),
                    "zoom": "10",
                    "addressdetails": "1",
                },
            )
        except ProviderError:
            return fallback
        if not isinstance(item, dict) or "lat" not in item:
            return fallback
        address: Mapping[str, str] = item.get("address") or {}
        region = address.get("state") or address.get("province")
        raw = next(
            (
                address[key]
                for key in ("city", "town", "municipality", "village", "county", "state_district")
                if address.get(key)
            ),
            item.get("name"),
        )
        name = re.sub(_TRAILING_ADMIN, "", raw, flags=re.IGNORECASE) if raw else ""
        return GeoPlace(
            f"nominatim:{item['osm_type']}{item['osm_id']}",
            name or fallback.name,
            float(item["lat"]),
            float(item["lon"]),
            region,
        )


class NominatimHotels:
    def __init__(self, client: ProviderClient, base_url: str) -> None:
        self._client = client
        self._base = base_url.rstrip("/")

    async def find(self, center: LatLon) -> list[Hotel]:
        for span in (0.1, 0.3):
            viewbox = ",".join(
                f"{value:.6f}"
                for value in (
                    center.lon - span,
                    center.lat + span,
                    center.lon + span,
                    center.lat - span,
                )
            )
            try:
                items = await self._client.get_json(
                    f"{self._base}/search",
                    {
                        "format": "jsonv2",
                        "accept-language": "en",
                        "q": "hotel",
                        "viewbox": viewbox,
                        "bounded": "1",
                        "limit": "30",
                        "extratags": "1",
                    },
                    ttl=7 * 86400,
                )
            except ProviderError:
                return []
            hotels = hotels_from_items(items, center)
            if hotels:
                return hotels
        return []


def _place(item: Mapping[str, Any]) -> GeoPlace:
    name = item.get("name") or str(item["display_name"]).split(",")[0]
    address = item.get("address")
    region = (
        address.get("state") or address.get("province") if isinstance(address, Mapping) else None
    )
    return GeoPlace(
        f"nominatim:{item['osm_type']}{item['osm_id']}",
        name,
        float(item["lat"]),
        float(item["lon"]),
        region,
    )

"""Notable sights near a point, from Wikipedia's geosearch."""

from pathik.adapters.providers.http import ProviderClient
from pathik.domain.geo import LatLon
from pathik.domain.place_rules import classify_place
from pathik.domain.trip import Place


class WikipediaPlaces:
    def __init__(self, client: ProviderClient, api_url: str, user_agent: str) -> None:
        self._client = client
        self._url = api_url
        # Wikimedia throttles anonymous clients hard; this header identifies the app.
        self._headers = {"Api-User-Agent": user_agent}

    async def nearby(self, center: LatLon) -> list[Place]:
        data = await self._client.get_json(
            self._url,
            {
                "action": "query",
                "format": "json",
                "generator": "geosearch",
                "ggscoord": f"{center.lat:.4f}|{center.lon:.4f}",
                "ggsradius": "10000",
                "ggslimit": "40",
                "prop": "coordinates|description",
                "colimit": "40",
            },
            ttl=7 * 86400,
            headers=self._headers,
        )
        pages = (data.get("query") or {}).get("pages") or {}
        places: list[Place] = []
        for page in pages.values():
            coordinates = page.get("coordinates") or []
            if not coordinates:
                continue
            description = page.get("description") or ""
            verdict = classify_place(page["title"], description)
            if verdict is None:
                continue
            kind, score = verdict
            places.append(
                Place(
                    page_id=page["pageid"],
                    title=page["title"],
                    description=description,
                    lat=coordinates[0]["lat"],
                    lon=coordinates[0]["lon"],
                    kind=kind,
                    score=score,
                    url=f"https://en.wikipedia.org/?curid={page['pageid']}",
                )
            )
        return places

"""Nearby Hindu sacred sites from structured Wikidata and OpenStreetMap data."""

import re
from typing import Any

import structlog

from pathik.adapters.providers.http import ProviderClient
from pathik.application.ports import ProviderError
from pathik.domain.geo import LatLon
from pathik.domain.itinerary import StopType
from pathik.domain.trip import Place

log = structlog.get_logger()

_QID = re.compile(r"Q\d+")
_POINT = re.compile(r"Point\((-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)")
_SPECIAL_SITE = re.compile(
    r"\b(jyotirlingas?|shakti\s*p(?:ee|i)th(?:a)?s?|char\s*dhams?|dhams?|dhaams?)\b", re.I
)
_HINDU_AFFILIATION = re.compile(
    r"\b(hindu(?:ism)?|mandir|jyotirlinga|shakti\s*peeth|tirth(?:a)?|dhaa?m|"
    r"vaishnav(?:ism)?|shaiv(?:ism)?|shakt(?:ism)?|shiva|shiv|vishnu|krishna|"
    r"rama|ram|hanuman|durga|kali|lakshmi|ganesh|ganesha|jagannath|"
    r"venkateswara|balaji|ayyappa|murugan|parvati|saraswati)\b",
    re.I,
)
_NON_HINDU_AFFILIATION = re.compile(
    r"\b(buddhist|buddhism|buddha|sikh|sikhism|jain|jainism|christian|christianity|"
    r"church|cathedral|mosque|masjid|islam|muslim|dargah|synagogue|jewish|judaism|"
    r"monastery|stupa|gurdwara)\b",
    re.I,
)
_REGION_NAME = re.compile(r"[\w\s.'’()-]{1,80}", re.UNICODE)
_WIKIDATA_QUERY = """
SELECT DISTINCT ?site ?siteLabel ?siteDescription ?coordinate ?religion WHERE {
  SERVICE wikibase:around {
    ?site wdt:P625 ?coordinate .
    bd:serviceParam wikibase:center "Point({lon} {lat})"^^geo:wktLiteral .
    bd:serviceParam wikibase:radius "{radius_km}" .
    bd:serviceParam wikibase:distance ?distance .
  }
  OPTIONAL { ?site wdt:P140 ?religion . }
  FILTER (!BOUND(?religion) || ?religion = wd:Q9089)
  FILTER (
    EXISTS { ?site wdt:P31/wdt:P279* wd:Q842402 }
    || EXISTS { ?site wdt:P31/wdt:P279* wd:Q4519595 }
    || EXISTS { ?site wdt:P31/wdt:P279* wd:Q1344358 }
    || EXISTS { ?site wdt:P31/wdt:P279* wd:Q5766476 }
    || EXISTS { ?site wdt:P361 wd:Q1372264 }
    || EXISTS { wd:Q1372264 wdt:P527 ?site }
  )
  OPTIONAL {
    ?site schema:description ?siteDescription .
    FILTER (LANG(?siteDescription) = "en")
  }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
LIMIT 100
"""
_WIKIDATA_REGION_QUERY = """
SELECT DISTINCT ?site ?siteLabel ?siteDescription ?coordinate ?religion WHERE {
  ?admin rdfs:label "{region}"@en ;
         wdt:P17 wd:Q668 .
  ?site wdt:P131/wdt:P131* ?admin ;
        wdt:P625 ?coordinate .
  OPTIONAL { ?site wdt:P140 ?religion . }
  FILTER (!BOUND(?religion) || ?religion = wd:Q9089)
  FILTER (
    EXISTS { ?site wdt:P31/wdt:P279* wd:Q842402 }
    || EXISTS { ?site wdt:P31/wdt:P279* wd:Q4519595 }
    || EXISTS { ?site wdt:P31/wdt:P279* wd:Q1344358 }
    || EXISTS { ?site wdt:P31/wdt:P279* wd:Q5766476 }
    || EXISTS { ?site wdt:P361 wd:Q1372264 }
    || EXISTS { wd:Q1372264 wdt:P527 ?site }
  )
  OPTIONAL {
    ?site schema:description ?siteDescription .
    FILTER (LANG(?siteDescription) = "en")
  }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
LIMIT 100
"""


class SacredSites:
    """Search and merge nearby structured sacred-site results from two public sources."""

    def __init__(
        self,
        overpass: ProviderClient,
        wikidata: ProviderClient,
        overpass_url: str,
        wikidata_url: str,
    ) -> None:
        self._overpass = overpass
        self._wikidata = wikidata
        self._overpass_url = overpass_url
        self._wikidata_url = wikidata_url

    async def nearby(self, center: LatLon, radius_m: int = 25000) -> list[Place]:
        if not 1000 <= radius_m <= 50000:
            raise ValueError("sacred-site search radius must be between 1 km and 50 km")
        results: list[Place] = []
        failures: list[str] = []
        for source, fetch in (
            ("wikidata", self._nearby_wikidata),
            ("openstreetmap", self._nearby_overpass),
        ):
            try:
                results.extend(await fetch(center, radius_m))
            except ProviderError:
                failures.append(source)
        if failures and not results:
            raise ProviderError(f"sacred-site sources unavailable: {', '.join(failures)}")
        if failures:
            log.warning("sacred_site_source_partial", failed_sources=failures)
        return _deduplicate(results)

    async def in_region(self, region: str) -> list[Place]:
        region = region.strip()
        if not _REGION_NAME.fullmatch(region):
            raise ValueError("region must be a plain place name no longer than 80 characters")
        results: list[Place] = []
        failures: list[str] = []
        for source, fetch in (
            ("wikidata", self._region_wikidata),
            ("openstreetmap", self._region_overpass),
        ):
            try:
                results.extend(await fetch(region))
            except ProviderError:
                failures.append(source)
        if failures and not results:
            raise ProviderError(f"sacred-site sources unavailable: {', '.join(failures)}")
        if failures:
            log.warning("sacred_site_source_partial", failed_sources=failures)
        return _deduplicate(results)[:50]

    async def _nearby_overpass(self, center: LatLon, radius_m: int) -> list[Place]:
        query = _overpass_query(center, radius_m)
        data = await self._overpass.get_json(
            self._overpass_url,
            {"data": query},
            ttl=7 * 86400,
        )
        return parse_overpass(data)

    async def _nearby_wikidata(self, center: LatLon, radius_m: int) -> list[Place]:
        query = _wikidata_query(center, radius_m)
        data = await self._wikidata.get_json(
            self._wikidata_url,
            {"query": query, "format": "json"},
            ttl=7 * 86400,
            headers={"Accept": "application/sparql-results+json"},
        )
        return parse_wikidata(data)

    async def _region_overpass(self, region: str) -> list[Place]:
        query = _overpass_region_query(region)
        data = await self._overpass.get_json(
            self._overpass_url,
            {"data": query},
            ttl=7 * 86400,
        )
        return parse_overpass(data)

    async def _region_wikidata(self, region: str) -> list[Place]:
        query = _wikidata_region_query(region)
        data = await self._wikidata.get_json(
            self._wikidata_url,
            {"query": query, "format": "json"},
            ttl=7 * 86400,
            headers={"Accept": "application/sparql-results+json"},
        )
        return parse_wikidata(data)


def _overpass_query(center: LatLon, radius_m: int) -> str:
    lat, lon = f"{center.lat:.5f}", f"{center.lon:.5f}"
    return (
        "[out:json][timeout:20];("
        f'nwr(around:{radius_m},{lat},{lon})["amenity"="place_of_worship"]'
        '["religion"~"hindu",i];'
        f'nwr(around:{radius_m},{lat},{lon})["amenity"="place_of_worship"]'
        '["name"~"temple|mandir|jyotirlinga|shakti|peeth|dham|dhaam",i];'
        ");out center tags;"
    )


def _wikidata_query(center: LatLon, radius_m: int) -> str:
    return (
        _WIKIDATA_QUERY.replace("{lon}", f"{center.lon:.5f}")
        .replace("{lat}", f"{center.lat:.5f}")
        .replace("{radius_km}", f"{radius_m / 1000:g}")
    )


def _overpass_region_query(region: str) -> str:
    escaped = region.replace("\\", "\\\\").replace('"', '\\"')
    return (
        "[out:json][timeout:20];"
        f'area["name"="{escaped}"]["boundary"="administrative"]->.searchArea;'
        "("
        'nwr(area.searchArea)["amenity"="place_of_worship"]["religion"~"hindu",i];'
        'nwr(area.searchArea)["amenity"="place_of_worship"]'
        '["name"~"temple|mandir|jyotirlinga|shakti|peeth|dham|dhaam|tirth",i];'
        ");out center tags;"
    )


def _wikidata_region_query(region: str) -> str:
    escaped = region.replace("\\", "\\\\").replace('"', '\\"')
    return _WIKIDATA_REGION_QUERY.replace("{region}", escaped)


def parse_overpass(data: Any) -> list[Place]:
    elements = data.get("elements", []) if isinstance(data, dict) else []
    places: list[Place] = []
    for element in elements:
        if not isinstance(element, dict):
            continue
        tags = element.get("tags")
        if not isinstance(tags, dict):
            continue
        name = tags.get("name") or tags.get("name:en")
        if not isinstance(name, str) or not name.strip():
            continue
        site_description = tags.get("description")
        if not isinstance(site_description, str):
            site_description = ""
        religion = tags.get("religion")
        site_text = f"{name} {site_description} {religion if isinstance(religion, str) else ''}"
        if _NON_HINDU_AFFILIATION.search(site_text):
            continue
        if isinstance(religion, str) and religion.strip():
            is_hindu = bool(_HINDU_AFFILIATION.search(religion))
        else:
            is_hindu = bool(_HINDU_AFFILIATION.search(f"{name} {site_description}"))
        if not is_hindu:
            continue
        point = element if "lat" in element and "lon" in element else element.get("center")
        if not isinstance(point, dict) or "lat" not in point or "lon" not in point:
            continue
        element_type, osm_id = element.get("type"), element.get("id")
        if not isinstance(element_type, str) or element_type not in {"node", "way", "relation"}:
            continue
        if not isinstance(osm_id, int):
            continue
        wikidata_id = tags.get("wikidata")
        if not isinstance(wikidata_id, str) or _QID.fullmatch(wikidata_id) is None:
            wikidata_id = None
        source_id = f"osm:{element_type}/{osm_id}"
        description = "Hindu place of worship (OpenStreetMap)"
        category = _special_category(name, site_description)
        if category:
            description = f"{category}; {description}"
        try:
            latitude, longitude = float(point["lat"]), float(point["lon"])
        except (TypeError, ValueError):
            continue
        places.append(
            Place(
                page_id=osm_id,
                title=name.strip(),
                description=description,
                lat=latitude,
                lon=longitude,
                kind=StopType.TEMPLE,
                score=13 if category else 11 if wikidata_id else 7,
                url=f"https://www.openstreetmap.org/{element_type}/{osm_id}",
                source_id=source_id,
                wikidata_id=wikidata_id,
            )
        )
    return places


def parse_wikidata(data: Any) -> list[Place]:
    bindings = data.get("results", {}).get("bindings", []) if isinstance(data, dict) else []
    places: list[Place] = []
    for item in bindings:
        if not isinstance(item, dict):
            continue
        entity_url = _value(item, "site")
        match = re.search(r"/(Q\d+)$", entity_url)
        label = _value(item, "siteLabel")
        point = _POINT.fullmatch(_value(item, "coordinate"))
        religion = _value(item, "religion")
        description = _value(item, "siteDescription")
        site_text = f"{label} {description}"
        if (
            match is None
            or not label
            or point is None
            or (religion and religion != "http://www.wikidata.org/entity/Q9089")
            or _NON_HINDU_AFFILIATION.search(site_text)
            or (
                religion != "http://www.wikidata.org/entity/Q9089"
                and not _HINDU_AFFILIATION.search(site_text)
            )
        ):
            continue
        qid = match.group(1)
        description = description or "Hindu sacred site (Wikidata)"
        category = _special_category(label, description)
        places.append(
            Place(
                page_id=int(qid[1:]),
                title=label,
                description=(f"{category}; {description}" if category else description),
                lat=float(point.group(2)),
                lon=float(point.group(1)),
                kind=StopType.TEMPLE,
                score=13 if category else 11,
                url=f"https://www.wikidata.org/wiki/{qid}",
                source_id=f"wikidata:{qid}",
                wikidata_id=qid,
            )
        )
    return places


def _value(binding: dict[str, Any], key: str) -> str:
    value = binding.get(key)
    if not isinstance(value, dict):
        return ""
    result = value.get("value")
    return result if isinstance(result, str) else ""


def _special_category(name: str, description: str) -> str | None:
    match = _SPECIAL_SITE.search(f"{name} {description}")
    if match is None:
        return None
    category = match.group(1).lower()
    if "shakti" in category:
        return "Shakti Peetha"
    if "jyotirlinga" in category:
        return "Jyotirlinga"
    if "char" in category:
        return "Char Dham"
    return "Dham"


def _deduplicate(places: list[Place]) -> list[Place]:
    result: list[Place] = []
    for place in sorted(places, key=lambda item: (-item.score, item.source_key)):
        if any(
            existing.source_key == place.source_key
            or (existing.wikidata_id is not None and existing.wikidata_id == place.wikidata_id)
            or (abs(existing.lat - place.lat) < 0.0005 and abs(existing.lon - place.lon) < 0.0005)
            for existing in result
        ):
            continue
        result.append(place)
    return result

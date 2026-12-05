"""The cities the pipeline knows about, and where to read about each."""

import json
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel

_RESOURCE = Path(__file__).resolve().parents[1] / "resources" / "cities.json"


class CityEntry(BaseModel):
    id: str
    name: str
    region: str
    aliases: list[str]
    wikipedia: str
    wikivoyage: str


@lru_cache
def registry() -> dict[str, CityEntry]:
    raw = json.loads(_RESOURCE.read_text(encoding="utf-8"))
    return {item["id"]: CityEntry.model_validate(item) for item in raw["cities"]}


def get_city(city_id: str) -> CityEntry:
    try:
        return registry()[city_id]
    except KeyError:
        known = ", ".join(sorted(registry()))
        raise KeyError(f"unknown city {city_id!r}; known cities: {known}") from None

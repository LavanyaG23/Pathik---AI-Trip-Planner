"""Shapes shared by the planner, the providers and the stored artifacts."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from pathik.domain.geo import LatLon
from pathik.domain.itinerary import Itinerary, StopType
from pathik.domain.route_request import TravelMode, TripMode


@dataclass(frozen=True)
class GeoPlace:
    id: str
    name: str
    lat: float
    lon: float
    region: str | None = None


@dataclass(frozen=True)
class Place:
    """A notable place with a stable source identifier and provider URL."""

    page_id: int
    title: str
    description: str
    lat: float
    lon: float
    kind: StopType
    score: int
    url: str
    source_id: str | None = None
    wikidata_id: str | None = None

    @property
    def source_key(self) -> str:
        return self.source_id or f"wikipedia:{self.page_id}"

    @property
    def stop_id(self) -> str:
        if self.source_key.startswith("wikipedia:"):
            return f"wiki-{self.page_id}"
        safe_id = self.source_key.replace(":", "-").replace("/", "-")
        return f"place-{safe_id}"


@dataclass(frozen=True)
class Hotel:
    id: str
    name: str
    lat: float
    lon: float
    stars: int | None
    est_price_inr: int
    price_is_guess: bool = True


@dataclass(frozen=True)
class RoutedLeg:
    distance_km: float
    duration_min: float
    geometry: list[LatLon]


class HotelOut(BaseModel):
    id: str
    name: str
    latitude: float
    longitude: float
    stars: int | None
    est_price_inr: int
    price_is_guess: bool


def hotel_out(hotel: Hotel) -> HotelOut:
    return HotelOut(
        id=hotel.id,
        name=hotel.name,
        latitude=hotel.lat,
        longitude=hotel.lon,
        stars=hotel.stars,
        est_price_inr=hotel.est_price_inr,
        price_is_guess=hotel.price_is_guess,
    )


class PlaceNote(BaseModel):
    description: str
    url: str


class CostLine(BaseModel):
    label: str
    amount_inr: int
    detail: str


class ModeLeg(BaseModel):
    from_: str = Field(serialization_alias="from")
    to: str
    distance_km: int
    minutes: int
    cost_inr: int


class ModeOption(BaseModel):
    id: str
    mode: TravelMode
    label: str
    legs: list[ModeLeg]
    total_minutes: int
    total_cost_inr: int
    note: str


class CityHotels(BaseModel):
    city: str
    hotels: list[HotelOut]


class TripExtras(BaseModel):
    """Plan details that do not fit the strict itinerary schema."""

    mode: TripMode | None
    route_label: str
    distance_km: int
    travel_minutes: int
    travel_days: int
    days: int
    nights: int
    travellers: int
    costs: list[CostLine]
    total_inr: int
    per_person_inr: int
    assumptions: list[str]
    hotels: dict[str, list[HotelOut]]
    places: dict[str, PlaceNote]
    options: list[ModeOption]
    city_hotels: list[CityHotels]


@dataclass(frozen=True)
class RoutePlan:
    itinerary: Itinerary
    extras: TripExtras
    night_towns: list[str]
    skipped: list[str]


ArtifactKind = Literal["trip", "options"]

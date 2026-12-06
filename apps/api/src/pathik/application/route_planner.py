"""Plans a road, train or flight trip between named places. A port of the prototype's ``plan.ts``.

The planner only decides and assembles; every fact (coordinates, distances, sights, hotels) comes
from a provider through a port, and every stop carries the id of the result that vouches for it.
The result is checked by the strict ``Itinerary`` model, so a plan that breaks a rule is an error
rather than something shown to the user.
"""

import asyncio
import math
import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from pathik.application.ports import ProviderError, Providers
from pathik.domain.costs import (
    DEFAULT_ROOM_INR,
    FOOD_INR_PER_PERSON_DAY,
    LOCAL_TRANSPORT_INR_PER_DAY,
    TOLL_INR_PER_KM,
    TRAFFIC_FACTOR,
    LegInfo,
    compare_modes,
    fuel_cost,
    rooms_for,
    toll_cost,
    travel_days_for,
)
from pathik.domain.formatting import format_inr
from pathik.domain.geo import (
    HasPosition,
    LatLon,
    cumulative_km,
    decimate,
    haversine_km,
    nearest_index,
    point_at_km,
    pos,
)
from pathik.domain.itinerary import (
    Coordinate,
    Itinerary,
    ItineraryDay,
    Leg,
    Stop,
    StopType,
)
from pathik.domain.route_request import RouteRequest, TripMode
from pathik.domain.trip import (
    CityHotels,
    CostLine,
    GeoPlace,
    Hotel,
    ModeOption,
    Place,
    PlaceNote,
    RoutedLeg,
    RoutePlan,
    TripExtras,
    hotel_out,
)


class PlanningError(Exception):
    """The trip cannot be planned; the message is safe to show to the user."""


@dataclass(frozen=True)
class StepEvent:
    id: str
    label: str


@dataclass(frozen=True)
class DoneEvent:
    plan: RoutePlan


PlanEvent = StepEvent | DoneEvent


def coordinate(p: LatLon | GeoPlace | Place) -> Coordinate:
    return Coordinate(latitude=p.lat, longitude=p.lon)


def _distance_to_segment(point: GeoPlace, start: GeoPlace, end: GeoPlace) -> tuple[float, float]:
    latitude_scale = 111.32
    longitude_scale = latitude_scale * math.cos(math.radians((start.lat + end.lat) / 2))
    px, py = point.lon * longitude_scale, point.lat * latitude_scale
    sx, sy = start.lon * longitude_scale, start.lat * latitude_scale
    ex, ey = end.lon * longitude_scale, end.lat * latitude_scale
    dx, dy = ex - sx, ey - sy
    length_squared = dx * dx + dy * dy
    fraction = (
        0.0
        if length_squared == 0
        else max(0.0, min(1.0, ((px - sx) * dx + (py - sy) * dy) / length_squared))
    )
    projected = LatLon(
        start.lat + fraction * (end.lat - start.lat),
        start.lon + fraction * (end.lon - start.lon),
    )
    return haversine_km(point, projected), fraction


def _insert_required_sites(
    waypoints: list[GeoPlace], requested: list[GeoPlace]
) -> tuple[list[GeoPlace], set[str]]:
    insertions: dict[int, list[tuple[float, GeoPlace]]] = {}
    required_ids: set[str] = set()
    seen_ids: set[str] = set()
    for site in requested:
        if site.id in seen_ids:
            continue
        seen_ids.add(site.id)
        existing = next((point for point in waypoints if haversine_km(site, point) <= 0.5), None)
        if existing is not None:
            required_ids.add(existing.id)
            continue
        candidates: list[tuple[float, int, float]] = []
        for index, (start, end) in enumerate(zip(waypoints, waypoints[1:], strict=False)):
            distance, fraction = _distance_to_segment(site, start, end)
            candidates.append((distance, index, fraction))
        _, leg, fraction = min(candidates, key=lambda item: item[0])
        insertions.setdefault(leg, []).append((fraction, site))
        required_ids.add(site.id)

    ordered: list[GeoPlace] = []
    for index, waypoint in enumerate(waypoints[:-1]):
        ordered.append(waypoint)
        ordered.extend(
            site for _, site in sorted(insertions.get(index, []), key=lambda item: item[0])
        )
    ordered.append(waypoints[-1])
    return ordered, required_ids


def _shared_region(waypoints: list[GeoPlace]) -> str | None:
    if not waypoints or any(not waypoint.region for waypoint in waypoints):
        return None
    regions = {waypoint.region.casefold() for waypoint in waypoints if waypoint.region}
    return waypoints[0].region if len(regions) == 1 else None


@dataclass
class _Item:
    stop: Stop
    via: tuple[float, int, str] | None = None  # distance km, minutes, source id


@dataclass
class _Draft:
    items: list[_Item]
    travel: bool
    night_hotel: Stop | None = None


@dataclass
class _Night:
    town: GeoPlace
    hotels: list[Hotel]


@dataclass
class _State:
    sources: set[str] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)
    used_places: set[str] = field(default_factory=set)
    sights_missing: bool = False
    sacred_sites_missing: bool = False
    fallback_legs: bool = False
    place_notes: dict[str, PlaceNote] = field(default_factory=dict)
    hotel_map: dict[str, list[Hotel]] = field(default_factory=dict)
    night_number: int = 0


def assumptions_for(req: RouteRequest, mode: TripMode | None) -> list[str]:
    if mode == "local":
        travel = [
            "This plan stays in one city; distances and times between sightseeing stops use "
            "OpenStreetMap road routing.",
            f"Local transport is guessed at ₹{LOCAL_TRANSPORT_INR_PER_DAY} per day for cabs "
            "and autos.",
        ]
    elif mode in (None, "road"):
        travel = [
            "Distances come from OpenStreetMap road routing; drive times are increased by 20% "
            "for traffic and breaks.",
            f"Driving is limited to about {req.drive_hours_per_day:g} hours a day.",
            f"Fuel: {req.mileage_kmpl:g} km/l at ₹{req.fuel_price_inr:g}/l "
            "(say “mileage 18” or “petrol 105” to change).",
            f"Tolls are guessed at ₹{TOLL_INR_PER_KM}/km on inter-city driving.",
        ]
    else:
        travel = [
            "Road distances from OpenStreetMap routing are used to estimate rail and flight "
            "distances.",
            "Train and flight fares and durations are estimates from distance. Check IRCTC or "
            "an airline app for real options.",
            f"Local transport is guessed at ₹{LOCAL_TRANSPORT_INR_PER_DAY} per day for cabs "
            "and autos.",
        ]
    hotel_assumption = (
        []
        if mode == "local"
        else [
            "Hotels come from OpenStreetMap near each stop. Room prices are guesses "
            f"({format_inr(DEFAULT_ROOM_INR)} by default, or from the star rating)."
        ]
    )
    return [
        *travel,
        *hotel_assumption,
        f"Food is ₹{FOOD_INR_PER_PERSON_DAY} per person per day. Entry fees are not included.",
        "Places to visit come from Wikipedia geosearch; Hindu sacred sites are also checked "
        "against OpenStreetMap and Wikidata. Opening hours are not checked.",
    ]


async def plan_route(req: RouteRequest, providers: Providers) -> AsyncIterator[PlanEvent]:
    """Yield progress steps, then one ``DoneEvent`` with the finished plan."""
    state = _State()
    run_id = secrets.token_hex(4)
    if any(
        any(term in interest.casefold() for term in ("temple", "sacred", "pilgrimage"))
        for interest in req.interests
    ):
        state.warnings.append(
            "Sacred-site listings depend on public map data and cannot guarantee every temple "
            "or pilgrimage site."
        )

    yield StepEvent("geocode", "Finding the places on the map")
    geo: list[GeoPlace] = []
    skipped: list[str] = []
    for index, name in enumerate(req.waypoints):
        if (
            req.mode == "local"
            and index > 0
            and name.casefold() == req.waypoints[index - 1].casefold()
        ):
            continue
        try:
            found = await providers.geocoder.geocode(name)
        except ProviderError as error:
            raise PlanningError(
                "I couldn't reach the map service to find those places. Please try again shortly."
            ) from error
        if found:
            geo.append(found)
        elif index < 2:
            raise PlanningError(f"I couldn't find “{name}” on the map. Check the spelling.")
        else:
            skipped.append(name)
    if skipped:
        state.warnings.append(f"Could not locate: {', '.join(skipped)}. Left out of the plan.")

    region_scope = req.region_scope or _shared_region(geo)
    requested_sites: list[GeoPlace] = []
    for name in req.must_visit:
        try:
            query = f"{name}, {region_scope}, India" if region_scope else name
            found = await providers.geocoder.geocode(query)
        except ProviderError:
            found = None
        if found is None:
            state.warnings.append(
                f"Could not locate the requested sacred site “{name}”; it was not added."
            )
        elif region_scope and (
            found.region is None or found.region.casefold() != region_scope.casefold()
        ):
            state.warnings.append(
                f"The requested stop “{name}” could not be verified in {region_scope}; "
                "it was excluded from the route."
            )
        else:
            requested_sites.append(found)
    if req.mode == "local":
        required_site_ids = {site.id for site in requested_sites}
        geo.extend(site for site in requested_sites if site.id not in {point.id for point in geo})
    else:
        geo, required_site_ids = _insert_required_sites(geo, requested_sites)

    names = [g.name for g in geo]
    leg_count = len(geo) - 1

    yield StepEvent(
        "route",
        "Preparing local sightseeing"
        if req.mode == "local"
        else "Calculating road distances and drive times",
    )
    overview: list[RoutedLeg] = []
    infos: list[LegInfo] = []
    for i in range(0 if req.mode == "local" else leg_count):
        try:
            routed = await providers.router.overview(pos(geo[i]), pos(geo[i + 1]))
        except ProviderError as error:
            if req.mode == "road":
                raise PlanningError(
                    f"I couldn't find a drivable route from {names[i]} to {names[i + 1]}."
                ) from error
            km = haversine_km(geo[i], geo[i + 1]) * 1.25
            routed = RoutedLeg(km, km / 45 * 60, [pos(geo[i]), pos(geo[i + 1])])
            state.warnings.append(
                f"No road route for {names[i]} to {names[i + 1]}; distance is a straight-line "
                "estimate."
            )
        overview.append(routed)
        infos.append(
            LegInfo(
                from_name=names[i],
                to_name=names[i + 1],
                road_km=routed.distance_km,
                road_minutes=routed.duration_min * TRAFFIC_FACTOR,
                start=pos(geo[i]),
                end=pos(geo[i + 1]),
            )
        )

    if req.mode == "local":
        options = []
    else:
        yield StepEvent("compare", "Comparing road, train and flight")
        options = compare_modes(infos, req)
    route_label = geo[0].name if req.mode == "local" else " → ".join(names)
    planner = _Planner(
        req,
        providers,
        state,
        geo,
        overview,
        infos,
        options,
        route_label,
        run_id,
        required_site_ids,
        region_scope,
    )

    if req.mode is None:
        yield StepEvent("hotels", "Looking up hotels in each city")
        yield DoneEvent(await planner.options_overview(skipped))
        return

    async for event in planner.full_plan(skipped):
        yield event


class _Planner:
    def __init__(
        self,
        req: RouteRequest,
        providers: Providers,
        state: _State,
        geo: list[GeoPlace],
        overview: list[RoutedLeg],
        infos: list[LegInfo],
        options: list[ModeOption],
        route_label: str,
        run_id: str,
        required_site_ids: set[str],
        region_scope: str | None,
    ) -> None:
        self.req = req
        self.providers = providers
        self.state = state
        self.geo = geo
        self.overview = overview
        self.infos = infos
        self.options = options
        self.route_label = route_label
        self.run_id = run_id
        self.required_site_ids = required_site_ids
        self.region_scope = region_scope
        self.rooms = rooms_for(req.travellers)
        self.hotel_cache: dict[str, list[Hotel]] = {}
        self.sacred_cache: dict[tuple[int, int], list[Place]] = {}
        self.sacred_region_cache: dict[str, list[Place]] = {}
        self.include_sacred = any(
            any(term in interest.casefold() for term in ("temple", "sacred", "pilgrimage"))
            for interest in req.interests
        )
        for g in geo:
            state.sources.add(g.id)

    # -- helpers ----------------------------------------------------------------------------

    def _count(self, base: int) -> int:
        """Sights to pick for a slot, adjusted by "more places" or "fewer places"."""
        return max(0, base + self.req.extra_places)

    def add_source(self, source_id: str) -> str:
        self.state.sources.add(source_id)
        return source_id

    def city_stop(self, stop_id: str, g: GeoPlace, kind: StopType, name: str | None = None) -> Stop:
        return Stop(
            id=stop_id,
            name=name or g.name,
            kind=kind,
            coordinate=coordinate(g),
            source_id=self.add_source(g.id),
        )

    async def hotels_near(self, g: GeoPlace) -> list[Hotel]:
        if g.id not in self.hotel_cache:
            try:
                self.hotel_cache[g.id] = await self.providers.hotels.find(pos(g))
            except ProviderError:
                self.hotel_cache[g.id] = []
        return self.hotel_cache[g.id]

    async def places_around(self, point: LatLon) -> list[Place]:
        try:
            return await self.providers.places.nearby(point)
        except ProviderError:
            self.state.sights_missing = True
            return []

    async def sacred_sites_around(self, point: LatLon) -> list[Place]:
        try:
            return await self.providers.sacred_sites.nearby(point)
        except ProviderError:
            self.state.sacred_sites_missing = True
            return []

    def unique_places(self, lists: list[list[Place]]) -> list[Place]:
        seen: list[Place] = []
        for places in lists:
            for place in places:
                duplicate = next(
                    (
                        index
                        for index, existing in enumerate(seen)
                        if existing.source_key == place.source_key
                        or (
                            existing.wikidata_id is not None
                            and existing.wikidata_id == place.wikidata_id
                        )
                        or (
                            abs(existing.lat - place.lat) < 0.0005
                            and abs(existing.lon - place.lon) < 0.0005
                        )
                    ),
                    None,
                )
                if duplicate is None:
                    seen.append(place)
                elif place.score > seen[duplicate].score:
                    seen[duplicate] = place
        return [p for p in seen if p.source_key not in self.state.used_places]

    async def city_pool(self, center: HasPosition) -> list[Place]:
        offsets = ((0.0, 0.0), (0.07, 0.0), (0.0, 0.07))
        lists = await asyncio.gather(
            *(self.places_around(LatLon(center.lat + dy, center.lon + dx)) for dy, dx in offsets)
        )
        nearby = [p for p in self.unique_places(list(lists)) if haversine_km(p, center) <= 14]
        if not self.include_sacred and not any(
            haversine_km(center, waypoint) <= 1 for waypoint in self.geo
        ):
            return nearby
        key = (round(center.lat * 1000), round(center.lon * 1000))
        if self.region_scope:
            sacred = []
        else:
            if key not in self.sacred_cache:
                try:
                    self.sacred_cache[key] = await self.providers.sacred_sites.nearby(
                        LatLon(center.lat, center.lon)
                    )
                except ProviderError:
                    self.state.sacred_sites_missing = True
                    self.sacred_cache[key] = []
            sacred = [
                place for place in self.sacred_cache[key] if haversine_km(place, center) <= 25
            ]
        regional = await self.sacred_places_in_nearest_region(center)
        return self.unique_places([nearby, sacred, regional])

    async def sacred_places_in_nearest_region(self, center: HasPosition) -> list[Place]:
        if not self.include_sacred:
            return []
        region = (
            self.region_scope
            or min(self.geo, key=lambda waypoint: haversine_km(center, waypoint)).region
        )
        if not region:
            return []
        key = region.casefold()
        if key not in self.sacred_region_cache:
            try:
                self.sacred_region_cache[key] = await self.providers.sacred_sites.in_region(region)
            except ProviderError:
                self.state.sacred_sites_missing = True
                self.sacred_region_cache[key] = []
        return [
            place for place in self.sacred_region_cache[key] if haversine_km(place, center) <= 25
        ]

    @staticmethod
    def order_from(start: LatLon, places: list[Place]) -> list[Place]:
        left = list(places)
        ordered: list[Place] = []
        at = start
        while left:
            nearest = min(left, key=lambda p: haversine_km(at, p))
            left.remove(nearest)
            ordered.append(nearest)
            at = pos(nearest)
        return ordered

    def pick_cluster(self, pool: list[Place], count: int, start: LatLon) -> list[Place]:
        available = sorted(
            (p for p in pool if p.source_key not in self.state.used_places),
            key=lambda p: (-p.score, haversine_km(start, p)),
        )
        if not available or count <= 0:
            return []
        seed = available[0]
        near = sorted(available[1:30], key=lambda p: haversine_km(seed, p))[: count - 1]
        picks = self.order_from(start, [seed, *near])
        self.state.used_places.update(p.source_key for p in picks)
        return picks

    async def route_places(self, path: list[LatLon], count: int) -> list[Place]:
        if len(path) < 2 or count <= 0:
            return []
        cumulative = cumulative_km(path)
        total = cumulative[-1]
        samples: list[LatLon] = []
        km = min(20.0, total / 2)
        while km < total - 5:
            samples.append(point_at_km(path, cumulative, km))
            km += 80
        if not samples:
            samples.append(point_at_km(path, cumulative, total / 2))
        result_sets = list(await asyncio.gather(*(self.places_around(s) for s in samples)))
        if self.include_sacred:
            if not self.region_scope:
                result_sets.extend(
                    await asyncio.gather(*(self.sacred_sites_around(sample) for sample in samples))
                )
            regions = (
                [self.region_scope]
                if self.region_scope
                else [waypoint.region for waypoint in self.geo if waypoint.region is not None]
            )
            for region in regions:
                result_sets.append(await self.sacred_region_by_name(region))
        pool = self.unique_places(result_sets)
        sparse = decimate(path, 300)

        def detour(place: Place) -> float:
            return min(haversine_km(place, q) for q in sparse)

        ranked = sorted((p for p in pool if detour(p) <= 8), key=lambda p: -p.score)
        picks: list[Place] = []
        for place in ranked:
            if len(picks) >= count:
                break
            if all(haversine_km(place, q) > 12 for q in picks):
                picks.append(place)
        self.state.used_places.update(p.source_key for p in picks)
        return sorted(picks, key=lambda p: nearest_index(path, p))

    async def sacred_region_by_name(self, region: str) -> list[Place]:
        key = region.casefold()
        if key not in self.sacred_region_cache:
            try:
                self.sacred_region_cache[key] = await self.providers.sacred_sites.in_region(region)
            except ProviderError:
                self.state.sacred_sites_missing = True
                self.sacred_region_cache[key] = []
        return self.sacred_region_cache[key]

    def place_stop(self, place: Place) -> Stop:
        stop_id = place.stop_id
        self.state.place_notes[stop_id] = PlaceNote(
            description=place.description or "Notable place", url=place.url
        )
        return Stop(
            id=stop_id,
            name=place.title,
            kind=place.kind,
            coordinate=coordinate(place),
            source_id=self.add_source(place.source_key),
        )

    def make_hotel(self, hotels: list[Hotel], town: GeoPlace) -> Stop:
        self.state.night_number += 1
        stop_id = f"stay-{self.state.night_number}"
        self.state.hotel_map[stop_id] = hotels
        if not hotels:
            return Stop(
                id=stop_id,
                name=f"Stay in {town.name}",
                kind=StopType.STAY,
                coordinate=coordinate(town),
                source_id=self.add_source(town.id),
                warnings=("No hotel data found nearby. Search for a stay in this area.",),
            )
        best = hotels[0]
        return Stop(
            id=stop_id,
            name=best.name,
            kind=StopType.STAY,
            coordinate=Coordinate(latitude=best.lat, longitude=best.lon),
            source_id=self.add_source(best.id),
            estimated_cost_inr=best.est_price_inr * self.rooms,
            cost_verified=False,
        )

    @staticmethod
    def depart_from(hotel: Stop) -> Stop:
        return hotel.model_copy(update={"id": f"depart-{hotel.id}", "name": f"Leave {hotel.name}"})

    @staticmethod
    def stop_point(stop: Stop) -> LatLon:
        return LatLon(stop.coordinate.latitude, stop.coordinate.longitude)

    # -- plans ------------------------------------------------------------------------------

    async def options_overview(self, skipped: list[str]) -> RoutePlan:
        """No mode chosen yet: the route, the mode comparison and hotels in each city."""
        req, geo, infos = self.req, self.geo, self.infos
        city_hotels: list[CityHotels] = []
        for g in geo:
            if not any(c.city == g.name for c in city_hotels):
                city_hotels.append(
                    CityHotels(
                        city=g.name, hotels=[hotel_out(h) for h in await self.hotels_near(g)]
                    )
                )
        kinds = [
            StopType.TEMPLE
            if g.id in self.required_site_ids
            else StopType.ORIGIN
            if i == 0
            else StopType.DESTINATION
            if i == len(geo) - 1
            else StopType.TRANSIT
            for i, g in enumerate(geo)
        ]
        stops = [self.city_stop(f"wp-{i}", g, kinds[i]) for i, g in enumerate(geo)]
        legs = [
            Leg(
                from_stop_id=f"wp-{i}",
                to_stop_id=f"wp-{i + 1}",
                distance_km=round(info.road_km, 1),
                travel_minutes=round(info.road_minutes),
                geometry=tuple(coordinate(p) for p in decimate(self.overview[i].geometry, 120))
                or (coordinate(geo[i]), coordinate(geo[i + 1])),
                source_id=self.add_source("osrm:overview"),
            )
            for i, info in enumerate(infos)
        ]
        total_minutes = sum(leg.travel_minutes for leg in legs)
        road = self.options[0]
        itinerary = Itinerary(
            id=f"route-{self.run_id}",
            title=f"{self.route_label} · travel options",
            days=(ItineraryDay(day_number=1, stops=tuple(stops), legs=tuple(legs)),),
            tool_result_ids=frozenset(self.state.sources),
            daily_driving_limit_minutes=total_minutes + 60,
            budget_inr=req.budget_inr,
            warnings=(
                "Overview of the route only. Pick a travel mode to get the day-by-day plan.",
                *self.state.warnings,
            ),
        )
        extras = TripExtras(
            mode=None,
            route_label=self.route_label,
            distance_km=round(sum(i.road_km for i in infos)),
            travel_minutes=total_minutes,
            travel_days=0,
            days=0,
            nights=0,
            travellers=req.travellers,
            costs=[],
            total_inr=road.total_cost_inr,
            per_person_inr=round(road.total_cost_inr / req.travellers),
            assumptions=assumptions_for(req, None),
            hotels={},
            places={},
            options=self.options,
            city_hotels=city_hotels,
        )
        return RoutePlan(itinerary, extras, [], skipped)

    async def full_plan(self, skipped: list[str]) -> AsyncIterator[PlanEvent]:
        req, geo, infos, state = self.req, self.geo, self.infos, self.state
        assert req.mode is not None
        mode = req.mode
        if mode == "local":
            yield StepEvent("places", "Finding places to explore in the city")
            drafts = await self._build_local_drafts(req.days or 2)
            if state.sights_missing:
                state.warnings.append(
                    "Some sightseeing data could not be loaded, so a few days may have "
                    "fewer places."
                )
            if state.sacred_sites_missing:
                state.warnings.append(
                    "Some temple and pilgrimage-site data could not be loaded for the city."
                )
            yield StepEvent("legs", "Routing local sightseeing stops")
            days = await self._route_days(drafts)
            if state.fallback_legs:
                state.warnings.append(
                    "Some local legs use straight-line estimates because routing was unavailable."
                )
            yield DoneEvent(self._finish(mode, None, drafts, days, 0, [], skipped))
            return

        leg_count = len(geo) - 1
        mode_option = next((o for o in self.options if o.mode == mode), self.options[0])

        per_leg_days = [
            travel_days_for(info.road_minutes, req.drive_hours_per_day) if mode == "road" else 1
            for info in infos
        ]
        travel_days = sum(per_leg_days)
        ends_home = len(geo) > 2 and geo[0].id == geo[-1].id
        stay_waypoints = [
            i for i in range(len(geo)) if i >= 1 and not (ends_home and i == len(geo) - 1)
        ]
        requested = req.days if req.days is not None else travel_days + len(stay_waypoints)
        if requested < travel_days:
            state.warnings.append(
                f"This route needs at least {travel_days} days of travel, so I planned "
                f"{travel_days} instead of {requested}."
            )
        extra_days = max(0, requested - travel_days)
        allocation: dict[int, int] = {}
        for k, w in enumerate(stay_waypoints):
            base = extra_days // len(stay_waypoints)
            remainder = extra_days % len(stay_waypoints) if k == len(stay_waypoints) - 1 else 0
            allocation[w] = base + remainder

        nights: list[list[_Night]] = []
        if mode == "road":
            yield StepEvent("nights", "Choosing overnight stops with sights and hotels")
            for i in range(leg_count):
                nights.append(await self._overnight_towns(i, per_leg_days[i]))

        yield StepEvent("hotels", "Finding hotels where you'll stay")
        for w in stay_waypoints:
            await self.hotels_near(geo[w])

        yield StepEvent("places", "Picking places to visit along the way")
        drafts, night_towns = await self._build_drafts(
            mode, mode_option, per_leg_days, allocation, ends_home, nights
        )
        if state.sights_missing:
            state.warnings.append(
                "Some sightseeing data could not be loaded, so a few days may have fewer places."
            )
        if state.sacred_sites_missing:
            state.warnings.append(
                "Some temple and pilgrimage-site data could not be loaded for one or more cities."
            )

        yield StepEvent("legs", "Routing each day")
        days = await self._route_days(drafts)
        if state.fallback_legs:
            state.warnings.append(
                "Some legs use straight-line estimates because routing was unavailable."
            )
        yield DoneEvent(
            self._finish(mode, mode_option, drafts, days, travel_days, night_towns, skipped)
        )

    async def _build_local_drafts(self, day_count: int) -> list[_Draft]:
        center = self.geo[0]
        pool = await self.city_pool(pos(center))
        required = [point for point in self.geo if point.id in self.required_site_ids]
        drafts: list[_Draft] = []
        for day in range(1, day_count + 1):
            start = self.city_stop(
                f"city-start-{day}", center, StopType.ORIGIN, f"Explore {center.name}"
            )
            items = [_Item(start)]
            if day == 1:
                items.extend(
                    _Item(self.city_stop(f"temple-{index}", site, StopType.TEMPLE, site.name))
                    for index, site in enumerate(required, start=1)
                )
            picks = self.pick_cluster(pool, self._count(3), pos(center))
            if not picks and len(items) == 1:
                self.state.sights_missing = True
                items[0] = _Item(
                    start.model_copy(
                        update={"warnings": ("No notable places found nearby. Explore locally.",)}
                    )
                )
            items.extend(_Item(self.place_stop(place)) for place in picks)
            drafts.append(_Draft(items, False))
        return drafts

    async def _overnight_towns(self, leg_index: int, travel_days: int) -> list[_Night]:
        path = self.overview[leg_index].geometry
        cumulative = cumulative_km(path)
        total = cumulative[-1]
        anchors: list[_Night] = []
        for j in range(1, travel_days):
            target = total * j / travel_days
            candidates = [
                (o, point_at_km(path, cumulative, target + o * total)) for o in (0, -0.07, 0.07)
            ]
            scored: list[tuple[float, LatLon]] = []
            for offset, point in candidates:
                places = await self.places_around(point)
                top = sorted((p.score for p in places), reverse=True)[:3]
                scored.append((sum(top) - abs(offset) * total / 20, point))
            chosen: _Night | None = None
            # Prefer the most interesting spot, but only settle on a town that has hotels.
            for _, point in sorted(scored, key=lambda item: -item[0]):
                town = await self.providers.geocoder.reverse_town(point)
                hotels = await self.hotels_near(town)
                if chosen is None:
                    chosen = _Night(town, hotels)
                if hotels:
                    chosen = _Night(town, hotels)
                    break
            if chosen:
                anchors.append(chosen)
        return anchors

    async def _build_drafts(
        self,
        mode: str,
        mode_option: ModeOption,
        per_leg_days: list[int],
        allocation: dict[int, int],
        ends_home: bool,
        nights: list[list[_Night]],
    ) -> tuple[list[_Draft], list[str]]:
        geo, state = self.geo, self.state
        leg_count = len(geo) - 1
        drafts: list[_Draft] = []
        night_towns: list[str] = []
        cursor = self.city_stop("origin", geo[0], StopType.ORIGIN, f"Start: {geo[0].name}")

        for i in range(leg_count):
            to = geo[i + 1]
            w = i + 1
            stay_days = allocation.get(w, 0)
            last_waypoint = w == leg_count
            is_trip_end = last_waypoint and stay_days == 0
            to_kind = (
                StopType.TEMPLE
                if to.id in self.required_site_ids
                else StopType.ORIGIN
                if ends_home and last_waypoint
                else StopType.DESTINATION
            )
            destination = (
                self.city_stop(f"temple-{w}", to, StopType.TEMPLE, to.name)
                if to_kind == StopType.TEMPLE
                else self.city_stop(f"dest-{w}", to, to_kind, f"Arrive: {to.name}")
            )
            path = self.overview[i].geometry
            days = per_leg_days[i]
            origin = self.depart_from(cursor) if cursor.kind == StopType.STAY else cursor

            for j in range(days):
                arrival = j == days - 1
                items = [_Item(origin)]
                if mode == "road":
                    end_town = to if arrival else nights[i][j].town
                    i_start = nearest_index(path, pos_of(origin))
                    i_end = len(path) - 1 if arrival else nearest_index(path, end_town)
                    segment = path[min(i_start, i_end) : max(i_start, i_end) + 1]
                    items.extend(
                        _Item(self.place_stop(p))
                        for p in await self.route_places(segment, self._count(2))
                    )
                    if arrival and is_trip_end:
                        items.append(_Item(destination))
                        drafts.append(_Draft(items, True))
                    else:
                        if arrival and to_kind == StopType.TEMPLE:
                            items.append(_Item(destination))
                        town = to if arrival else nights[i][j].town
                        hotels = self.hotel_cache.get(to.id, []) if arrival else nights[i][j].hotels
                        near = (
                            []
                            if arrival
                            else self.pick_cluster(
                                await self.city_pool(town), self._count(1), pos(town)
                            )
                        )
                        items.extend(_Item(self.place_stop(p)) for p in near)
                        hotel = self.make_hotel(hotels, town)
                        night_towns.append(town.name)
                        items.append(_Item(hotel))
                        drafts.append(_Draft(items, True, hotel))
                        cursor = hotel
                        origin = self.depart_from(hotel)
                else:
                    leg = mode_option.legs[i]
                    source = self.add_source(f"estimate:{mode}")
                    items.append(
                        _Item(
                            destination,
                            (float(leg.distance_km), leg.minutes, source),
                        )
                    )
                    items.extend(
                        _Item(self.place_stop(p))
                        for p in self.pick_cluster(
                            await self.city_pool(pos(to)), self._count(1), pos(to)
                        )
                    )
                    if is_trip_end:
                        drafts.append(_Draft(items, True))
                    else:
                        hotel = self.make_hotel(self.hotel_cache.get(to.id, []), to)
                        night_towns.append(to.name)
                        items.append(_Item(hotel))
                        drafts.append(_Draft(items, True, hotel))
                        cursor = hotel
                        origin = self.depart_from(hotel)

            if stay_days > 0:
                pool = await self.city_pool(pos(to))
                for d in range(1, stay_days + 1):
                    last_day = last_waypoint and d == stay_days
                    start = self.depart_from(cursor)
                    picks = self.pick_cluster(pool, self._count(3), pos_of(start))
                    if not picks:
                        state.sights_missing = True
                        start = start.model_copy(
                            update={
                                "warnings": ("No notable places found nearby. Explore locally.",)
                            }
                        )
                    items = [_Item(start), *(_Item(self.place_stop(p)) for p in picks)]
                    if last_day:
                        drafts.append(_Draft(items, False))
                    else:
                        hotel = self.make_hotel(self.hotel_cache.get(to.id, []), to)
                        night_towns.append(to.name)
                        items.append(_Item(hotel))
                        drafts.append(_Draft(items, False, hotel))
                        cursor = hotel
        return drafts, night_towns

    def _leg(self, a: Stop, b: Stop, routed: RoutedLeg) -> Leg:
        geometry = decimate(routed.geometry, 80)
        points = geometry if len(geometry) >= 2 else [pos_of(a), pos_of(b)]
        return Leg(
            from_stop_id=a.id,
            to_stop_id=b.id,
            distance_km=round(routed.distance_km, 1),
            travel_minutes=round(routed.duration_min * TRAFFIC_FACTOR),
            geometry=tuple(coordinate(p) for p in points),
            source_id=self.add_source("osrm:route"),
        )

    def _straight(self, a: Stop, b: Stop) -> RoutedLeg:
        self.state.fallback_legs = True
        km = haversine_km(pos_of(a), pos_of(b)) * 1.3
        return RoutedLeg(km, km / 40 * 60 / TRAFFIC_FACTOR, [pos_of(a), pos_of(b)])

    async def _route_days(self, drafts: list[_Draft]) -> list[ItineraryDay]:
        days: list[ItineraryDay] = []
        for index, draft in enumerate(drafts):
            legs: list[Leg] = []
            items = draft.items
            i = 1
            while i < len(items):
                via = items[i].via
                if via:
                    km, minutes, source = via
                    legs.append(
                        Leg(
                            from_stop_id=items[i - 1].stop.id,
                            to_stop_id=items[i].stop.id,
                            distance_km=km,
                            travel_minutes=minutes,
                            geometry=(
                                coordinate(pos_of(items[i - 1].stop)),
                                coordinate(pos_of(items[i].stop)),
                            ),
                            source_id=source,
                        )
                    )
                    i += 1
                    continue
                j = i
                while j < len(items) and items[j].via is None:
                    j += 1
                run = [it.stop for it in items[i - 1 : j]]
                try:
                    routed = await self.providers.router.legs([pos_of(s) for s in run])
                    if len(routed) != len(run) - 1:
                        raise ProviderError("leg count mismatch")
                except ProviderError:
                    routed = [self._straight(run[k], s) for k, s in enumerate(run[1:])]
                legs.extend(self._leg(run[k], run[k + 1], leg) for k, leg in enumerate(routed))
                i = j
            days.append(
                ItineraryDay(
                    day_number=index + 1,
                    stops=tuple(it.stop for it in items),
                    legs=tuple(legs),
                )
            )
        return days

    def _finish(
        self,
        mode: TripMode,
        mode_option: ModeOption | None,
        drafts: list[_Draft],
        days: list[ItineraryDay],
        travel_days: int,
        night_towns: list[str],
        skipped: list[str],
    ) -> RoutePlan:
        req, state, infos = self.req, self.state, self.infos
        all_legs = [leg for day in days for leg in day.legs]
        total_km = sum(leg.distance_km for leg in all_legs)
        travel_km = sum(
            sum(leg.distance_km for leg in days[k].legs) for k, d in enumerate(drafts) if d.travel
        )
        night_count = sum(1 for d in drafts if d.night_hotel)
        hotel_total = 0
        for d in drafts:
            if d.night_hotel:
                options = state.hotel_map.get(d.night_hotel.id) or []
                price = options[0].est_price_inr if options else DEFAULT_ROOM_INR
                hotel_total += price * self.rooms
        day_count = len(drafts)
        costs: list[CostLine] = []
        if mode == "local":
            costs.append(
                CostLine(
                    label="Local transport (estimate)",
                    amount_inr=day_count * LOCAL_TRANSPORT_INR_PER_DAY,
                    detail=(
                        f"{day_count} days × {format_inr(LOCAL_TRANSPORT_INR_PER_DAY)} "
                        "for cabs and autos"
                    ),
                )
            )
        elif mode == "road":
            costs.append(
                CostLine(
                    label="Fuel",
                    amount_inr=round(fuel_cost(total_km, req)),
                    detail=(
                        f"{round(total_km)} km ÷ {req.mileage_kmpl:g} km/l "
                        f"× ₹{req.fuel_price_inr:g}/l"
                    ),
                )
            )
            costs.append(
                CostLine(
                    label="Tolls (estimate)",
                    amount_inr=round(toll_cost(travel_km)),
                    detail=f"{round(travel_km)} km of inter-city driving × ₹{TOLL_INR_PER_KM}/km",
                )
            )
        else:
            assert mode_option is not None
            costs.append(
                CostLine(
                    label=f"{'Train' if mode == 'train' else 'Flight'} fares (estimate)",
                    amount_inr=sum(leg.cost_inr for leg in mode_option.legs),
                    detail=(
                        f"{mode_option.label} for {req.travellers} "
                        f"traveller{'s' if req.travellers > 1 else ''}"
                    ),
                )
            )
            costs.append(
                CostLine(
                    label="Local transport (estimate)",
                    amount_inr=day_count * LOCAL_TRANSPORT_INR_PER_DAY,
                    detail=(
                        f"{day_count} days × {format_inr(LOCAL_TRANSPORT_INR_PER_DAY)} "
                        "for cabs and autos"
                    ),
                )
            )
        if mode != "local":
            costs.append(
                CostLine(
                    label="Hotels (estimate)",
                    amount_inr=round(hotel_total),
                    detail=(
                        f"{night_count} night{'' if night_count == 1 else 's'} × {self.rooms} "
                        f"room{'s' if self.rooms > 1 else ''}"
                    ),
                )
            )
        costs.append(
            CostLine(
                label="Food (estimate)",
                amount_inr=day_count * req.travellers * FOOD_INR_PER_PERSON_DAY,
                detail=(
                    f"{day_count} days × {req.travellers} × {format_inr(FOOD_INR_PER_PERSON_DAY)}"
                ),
            )
        )
        total_inr = sum(c.amount_inr for c in costs)

        day_minutes = [sum(leg.travel_minutes for leg in day.legs) for day in days]
        if mode == "road":
            travel_minutes = round(sum(i.road_minutes for i in infos))
        elif mode == "local":
            travel_minutes = sum(day_minutes)
        else:
            assert mode_option is not None
            travel_minutes = mode_option.total_minutes
        long_day = next(
            (k for k, m in enumerate(day_minutes) if m > req.drive_hours_per_day * 60 * 1.5), -1
        )
        if mode == "road" and long_day >= 0:
            state.warnings.append(
                f"Day {long_day + 1} has a long drive. Consider an extra night on the way."
            )
        if req.budget_inr is not None and total_inr > req.budget_inr:
            state.warnings.append(
                f"Estimated total {format_inr(total_inr)} is over your "
                f"{format_inr(req.budget_inr)} budget."
            )
        state.warnings.append(
            "Local transport and food costs are estimates, not live quotes."
            if mode == "local"
            else "Costs and hotel prices are estimates, not live quotes."
        )

        itinerary = Itinerary(
            id=f"route-{self.run_id}",
            title=(
                f"{self.route_label} · {day_count}-day city plan"
                if mode == "local"
                else f"{self.route_label} by {mode} · {day_count} days"
            ),
            days=tuple(days),
            tool_result_ids=frozenset(state.sources),
            daily_driving_limit_minutes=max(600, math.ceil(max(day_minutes) / 30) * 30),
            budget_inr=req.budget_inr or total_inr,
            warnings=tuple(state.warnings),
        )
        extras = TripExtras(
            mode=mode,
            route_label=self.route_label,
            distance_km=round(total_km if mode == "local" else sum(i.road_km for i in infos)),
            travel_minutes=travel_minutes,
            travel_days=travel_days,
            days=day_count,
            nights=night_count,
            travellers=req.travellers,
            costs=costs,
            total_inr=total_inr,
            per_person_inr=round(total_inr / req.travellers),
            assumptions=assumptions_for(req, mode),
            hotels={k: [hotel_out(h) for h in v] for k, v in state.hotel_map.items()},
            places=state.place_notes,
            options=self.options,
            city_hotels=[],
        )
        return RoutePlan(itinerary, extras, night_towns, skipped)


def pos_of(stop: Stop) -> LatLon:
    return LatLon(stop.coordinate.latitude, stop.coordinate.longitude)

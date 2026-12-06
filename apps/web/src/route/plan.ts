import {
  type GeoPlace,
  type LatLon,
  type Place,
  type RoutedLeg,
  cumulativeKm,
  decimate,
  findHotels,
  geocode,
  haversineKm,
  nearbyPlaces,
  nearestIndex,
  pointAtKm,
  reverseTown,
  routeLegs,
  routeOverview,
  toCoordinate,
} from "../geo";
import type {
  CostLine,
  Hotel,
  Itinerary,
  ItineraryDay,
  Leg,
  ModeOption,
  PlaceNote,
  RouteRequest,
  Stop,
  StopType,
  TripExtras,
} from "../types";
import {
  DEFAULT_ROOM_INR,
  FOOD_INR_PER_PERSON_DAY,
  LOCAL_TRANSPORT_INR_PER_DAY,
  type LegInfo,
  TOLL_INR_PER_KM,
  TRAFFIC_FACTOR,
  compareModes,
  fuelCost,
  roomsFor,
  tollCost,
  travelDaysFor,
} from "./costs";

export type PlanEvent =
  | { type: "step"; id: string; label: string }
  | { type: "done"; result: RoutePlan };

export interface RoutePlan {
  itinerary: Itinerary;
  extras: TripExtras;
  nightTowns: string[];
  skipped: string[];
}

interface Item {
  stop: Stop;
  via?: { km: number; minutes: number; source: string };
}

interface Draft {
  items: Item[];
  travel: boolean;
  nightHotel: Stop | null;
}

const step = (id: string, label: string): PlanEvent => ({ type: "step", id, label });
const fmtInr = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

export async function* planRoute(req: RouteRequest): AsyncGenerator<PlanEvent, void> {
  const skipped: string[] = [];
  const warnings: string[] = [];

  yield step("geocode", "Finding the places on the map");
  const geo: GeoPlace[] = [];
  for (const [i, name] of req.waypoints.entries()) {
    if (req.mode === "local" && i > 0 && name.toLowerCase() === req.waypoints[i - 1].toLowerCase()) {
      continue;
    }
    const found = await geocode(name);
    if (found) geo.push(found);
    else if (i < 2) throw new Error(`I couldn't find “${name}” on the map. Check the spelling.`);
    else skipped.push(name);
  }
  if (skipped.length > 0) warnings.push(`Could not locate: ${skipped.join(", ")}. Left out of the plan.`);
  const legCount = geo.length - 1;
  const names = geo.map((g) => g.name);

  yield step(
    "route",
    req.mode === "local" ? "Preparing local sightseeing" : "Calculating road distances and drive times",
  );
  const overview: RoutedLeg[] = [];
  const infos: LegInfo[] = [];
  for (let i = 0; i < (req.mode === "local" ? 0 : legCount); i++) {
    let routed: RoutedLeg;
    try {
      routed = await routeOverview(geo[i], geo[i + 1]);
    } catch {
      if (req.mode === "road") {
        throw new Error(`I couldn't find a drivable route from ${names[i]} to ${names[i + 1]}.`);
      }
      const km = haversineKm(geo[i], geo[i + 1]) * 1.25;
      routed = { distanceKm: km, durationMin: (km / 45) * 60, geometry: [geo[i], geo[i + 1]] };
      warnings.push(`No road route for ${names[i]} to ${names[i + 1]}; distance is a straight-line estimate.`);
    }
    overview.push(routed);
    infos.push({
      from: names[i],
      to: names[i + 1],
      roadKm: routed.distanceKm,
      roadMinutes: routed.durationMin * TRAFFIC_FACTOR,
      start: geo[i],
      end: geo[i + 1],
    });
  }

  const options = req.mode === "local" ? [] : compareModes(infos, req);
  if (req.mode !== "local") yield step("compare", "Comparing road, train and flight");

  const sources = new Set<string>(geo.map((g) => g.id));
  const placeNotes: Record<string, PlaceNote> = {};
  const hotelMap: Record<string, Hotel[]> = {};
  const rooms = roomsFor(req.travellers);
  const routeLabel = req.mode === "local" ? geo[0].name : names.join(" → ");
  const addSource = (id: string) => {
    sources.add(id);
    return id;
  };

  const cityStop = (id: string, g: GeoPlace, kind: StopType, name = g.name): Stop => ({
    id,
    name,
    kind,
    coordinate: toCoordinate(g),
    source_id: addSource(g.id),
  });

  if (req.mode === null) {
    yield step("hotels", "Looking up hotels in each city");
    const cityHotels: { city: string; hotels: Hotel[] }[] = [];
    for (const g of geo) {
      const unique = cityHotels.some((c) => c.city === g.name);
      if (!unique) cityHotels.push({ city: g.name, hotels: await findHotels(g) });
    }
    const stops: Stop[] = geo.map((g, i) =>
      cityStop(`wp-${i}`, g, i === 0 ? "origin" : i === geo.length - 1 ? "destination" : "transit"),
    );
    const legs: Leg[] = infos.map((info, i) => ({
      from_stop_id: `wp-${i}`,
      to_stop_id: `wp-${i + 1}`,
      distance_km: Math.round(info.roadKm * 10) / 10,
      travel_minutes: Math.round(info.roadMinutes),
      geometry: decimate(overview[i].geometry, 120).map(toCoordinate),
      source_id: addSource("osrm:overview"),
    }));
    const totalMin = legs.reduce((s, l) => s + l.travel_minutes, 0);
    const roadOption = options[0];
    const itinerary: Itinerary = {
      id: `route-${Date.now().toString(36)}`,
      title: `${routeLabel} · travel options`,
      days: [{ day_number: 1, stops, legs }],
      tool_result_ids: [...sources],
      daily_driving_limit_minutes: totalMin + 60,
      budget_inr: req.budgetInr,
      warnings: ["Overview of the route only. Pick a travel mode to get the day-by-day plan.", ...warnings],
    };
    const extras: TripExtras = {
      mode: null,
      routeLabel,
      distanceKm: Math.round(infos.reduce((s, i) => s + i.roadKm, 0)),
      travelMinutes: totalMin,
      travelDays: 0,
      days: 0,
      nights: 0,
      travellers: req.travellers,
      costs: [],
      totalInr: roadOption.totalCostInr,
      perPersonInr: Math.round(roadOption.totalCostInr / req.travellers),
      assumptions: assumptionsFor(req, null),
      hotels: {},
      places: {},
      options,
      cityHotels,
    };
    yield { type: "done", result: { itinerary, extras, nightTowns: [], skipped } };
    return;
  }

  // ---- Full day-by-day plan --------------------------------------------------
  const mode = req.mode;
  const used = new Set<number>();
  let sightsMissing = false;

  const placesAround = async (p: LatLon): Promise<Place[]> => {
    try {
      return await nearbyPlaces(p);
    } catch {
      sightsMissing = true;
      return [];
    }
  };

  const placeStop = (p: Place): Stop => {
    const id = `wiki-${p.pageId}`;
    placeNotes[id] = { description: p.description || "Notable place (from Wikipedia)", url: p.url };
    return {
      id,
      name: p.title,
      kind: p.kind,
      coordinate: toCoordinate(p),
      source_id: addSource(`wikipedia:${p.pageId}`),
    };
  };

  const uniquePlaces = (lists: Place[][]): Place[] => {
    const seen = new Map<number, Place>();
    for (const list of lists) for (const p of list) if (!seen.has(p.pageId)) seen.set(p.pageId, p);
    return [...seen.values()].filter((p) => !used.has(p.pageId));
  };

  const cityPool = async (center: LatLon): Promise<Place[]> => {
    const offsets: [number, number][] = [[0, 0], [0.07, 0], [0, 0.07]];
    const lists = await Promise.all(
      offsets.map(([dy, dx]) => placesAround({ lat: center.lat + dy, lon: center.lon + dx })),
    );
    return uniquePlaces(lists).filter((p) => haversineKm(p, center) <= 14);
  };

  const orderFrom = (start: LatLon, places: Place[]): Place[] => {
    const left = [...places];
    const out: Place[] = [];
    let at = start;
    while (left.length > 0) {
      left.sort((a, b) => haversineKm(at, a) - haversineKm(at, b));
      const next = left.shift() as Place;
      out.push(next);
      at = next;
    }
    return out;
  };

  const pickCluster = (pool: Place[], count: number, start: LatLon): Place[] => {
    const avail = pool.filter((p) => !used.has(p.pageId)).sort((a, b) => b.score - a.score);
    if (avail.length === 0 || count <= 0) return [];
    const seed = avail[0];
    const near = avail
      .slice(1, 30)
      .sort((a, b) => haversineKm(seed, a) - haversineKm(seed, b))
      .slice(0, count - 1);
    const picks = orderFrom(start, [seed, ...near]);
    for (const p of picks) used.add(p.pageId);
    return picks;
  };

  if (mode === "local") {
    const center = geo[0];
    const pool = await cityPool(center);
    const dayCount = req.days ?? 2;
    const days: ItineraryDay[] = [];
    for (let dayNumber = 1; dayNumber <= dayCount; dayNumber++) {
      const start = cityStop(
        `city-start-${dayNumber}`,
        center,
        "origin",
        `Explore ${center.name}`,
      );
      const picks = pickCluster(pool, 3, center);
      if (picks.length === 0) {
        const warning = sightsMissing
          ? `Sightseeing data could not be loaded for day ${dayNumber}.`
          : `No notable places were found nearby for day ${dayNumber}.`;
        warnings.push(warning);
        start.warnings = [warning];
      }
      const stops = [start, ...picks.map(placeStop)];
      const points = stops.map((stop) => ({
        lat: stop.coordinate.latitude,
        lon: stop.coordinate.longitude,
      }));
      let routed: RoutedLeg[] = [];
      if (points.length > 1) {
        try {
          routed = await routeLegs(points);
          if (routed.length !== points.length - 1) throw new Error("Route leg count mismatch");
        } catch {
          routed = points.slice(1).map((point, index) => {
            const km = haversineKm(points[index], point) * 1.3;
            return {
              distanceKm: km,
              durationMin: (km / 40) * 60 / TRAFFIC_FACTOR,
              geometry: [points[index], point],
            };
          });
          warnings.push(
            "Some local legs use straight-line estimates because routing was unavailable.",
          );
        }
      }
      const legs: Leg[] = routed.map((leg, index) => {
        const path = leg.geometry.length >= 2 ? decimate(leg.geometry, 80) : [points[index], points[index + 1]];
        return {
          from_stop_id: stops[index].id,
          to_stop_id: stops[index + 1].id,
          distance_km: Math.round(leg.distanceKm * 10) / 10,
          travel_minutes: Math.round(leg.durationMin * TRAFFIC_FACTOR),
          geometry: path.map(toCoordinate),
          source_id: addSource("osrm:route"),
        };
      });
      days.push({ day_number: dayNumber, stops, legs });
    }
    const costs: CostLine[] = [
      {
        label: "Local transport (estimate)",
        amountInr: dayCount * LOCAL_TRANSPORT_INR_PER_DAY,
        detail: `${dayCount} days × ${fmtInr(LOCAL_TRANSPORT_INR_PER_DAY)} for cabs and autos`,
      },
      {
        label: "Food (estimate)",
        amountInr: dayCount * req.travellers * FOOD_INR_PER_PERSON_DAY,
        detail: `${dayCount} days × ${req.travellers} × ${fmtInr(FOOD_INR_PER_PERSON_DAY)}`,
      },
    ];
    const totalInr = costs.reduce((sum, cost) => sum + cost.amountInr, 0);
    if (req.budgetInr !== null && totalInr > req.budgetInr) {
      warnings.push(`Estimated total ${fmtInr(totalInr)} is over your ${fmtInr(req.budgetInr)} budget.`);
    }
    warnings.push("Local transport and food costs are estimates, not live quotes.");
    const totalKm = days.flatMap((day) => day.legs).reduce((sum, leg) => sum + leg.distance_km, 0);
    const travelMinutes = days
      .flatMap((day) => day.legs)
      .reduce((sum, leg) => sum + leg.travel_minutes, 0);
    const maxDay = Math.max(
      ...days.map((day) => day.legs.reduce((sum, leg) => sum + leg.travel_minutes, 0)),
    );
    const itinerary: Itinerary = {
      id: `route-${Date.now().toString(36)}`,
      title: `${routeLabel} · ${dayCount}-day city plan`,
      days,
      tool_result_ids: [...sources],
      daily_driving_limit_minutes: Math.max(600, Math.ceil(maxDay / 30) * 30),
      budget_inr: req.budgetInr ?? totalInr,
      warnings,
    };
    const extras: TripExtras = {
      mode: "local",
      routeLabel,
      distanceKm: Math.round(totalKm),
      travelMinutes,
      travelDays: 0,
      days: dayCount,
      nights: 0,
      travellers: req.travellers,
      costs,
      totalInr,
      perPersonInr: Math.round(totalInr / req.travellers),
      assumptions: assumptionsFor(req, "local"),
      hotels: {},
      places: placeNotes,
      options: [],
      cityHotels: [],
    };
    yield { type: "done", result: { itinerary, extras, nightTowns: [], skipped } };
    return;
  }

  const modeOption = options.find((o) => o.mode === mode) ?? (options[0] as ModeOption);

  const routePlaces = async (path: LatLon[], count: number): Promise<Place[]> => {
    if (path.length < 2 || count <= 0) return [];
    const cum = cumulativeKm(path);
    const total = cum[cum.length - 1];
    const samples: LatLon[] = [];
    for (let km = Math.min(20, total / 2); km < total - 5; km += 80) samples.push(pointAtKm(path, cum, km));
    if (samples.length === 0) samples.push(pointAtKm(path, cum, total / 2));
    const pool = uniquePlaces(await Promise.all(samples.map(placesAround)));
    const sparse = decimate(path, 300);
    const detour = (p: Place) => Math.min(...sparse.map((q) => haversineKm(p, q)));
    const ranked = pool.filter((p) => detour(p) <= 8).sort((a, b) => b.score - a.score);
    const picks: Place[] = [];
    for (const p of ranked) {
      if (picks.length >= count) break;
      if (picks.every((q) => haversineKm(p, q) > 12)) picks.push(p);
    }
    for (const p of picks) used.add(p.pageId);
    return picks.sort((a, b) => nearestIndex(path, a) - nearestIndex(path, b));
  };

  // How many days each driving/travel leg takes, and how the remaining days are spread.
  const perLegTravelDays = infos.map((info) =>
    mode === "road" ? travelDaysFor(info.roadMinutes, req.driveHoursPerDay) : 1,
  );
  const travelDays = perLegTravelDays.reduce((a, b) => a + b, 0);
  const endsHome = geo.length > 2 && geo[0].id === geo[geo.length - 1].id;
  const stayWaypoints = geo.map((_, i) => i).filter((i) => i >= 1 && !(endsHome && i === geo.length - 1));
  const requested = req.days ?? travelDays + stayWaypoints.length;
  if (requested < travelDays) {
    warnings.push(`This route needs at least ${travelDays} days of travel, so I planned ${travelDays} instead of ${requested}.`);
  }
  const extraDays = Math.max(0, requested - travelDays);
  const alloc = new Map<number, number>();
  stayWaypoints.forEach((w, k) => {
    const base = Math.floor(extraDays / stayWaypoints.length);
    const remainder = k === stayWaypoints.length - 1 ? extraDays % stayWaypoints.length : 0;
    alloc.set(w, base + remainder);
  });

  // Overnight towns along each driving leg.
  const cityHotelCache = new Map<string, Hotel[]>();
  const hotelsNear = async (g: GeoPlace): Promise<Hotel[]> => {
    const hit = cityHotelCache.get(g.id);
    if (hit) return hit;
    const found = await findHotels(g);
    cityHotelCache.set(g.id, found);
    return found;
  };
  const nights: { town: GeoPlace; hotels: Hotel[] }[][] = [];
  if (mode === "road") {
    yield step("nights", "Choosing overnight stops with sights and hotels");
    for (let i = 0; i < legCount; i++) {
      const path = overview[i].geometry;
      const cum = cumulativeKm(path);
      const total = cum[cum.length - 1];
      const anchors: { town: GeoPlace; hotels: Hotel[] }[] = [];
      for (let j = 1; j < perLegTravelDays[i]; j++) {
        const target = (total * j) / perLegTravelDays[i];
        const candidates = [0, -0.07, 0.07].map((o) => ({
          offset: o,
          point: pointAtKm(path, cum, target + o * total),
        }));
        const scored = await Promise.all(
          candidates.map(async (c) => {
            const places = await placesAround(c.point);
            const top = places.map((p) => p.score).sort((a, b) => b - a).slice(0, 3);
            const value = top.reduce((s, v) => s + v, 0) - (Math.abs(c.offset) * total) / 20;
            return { ...c, value };
          }),
        );
        // Prefer the most interesting spot, but only settle on a town that has hotels.
        let chosen: { town: GeoPlace; hotels: Hotel[] } | null = null;
        for (const c of scored.sort((a, b) => b.value - a.value)) {
          const town = await reverseTown(c.point);
          const hotels = await hotelsNear(town);
          chosen ??= { town, hotels };
          if (hotels.length > 0) {
            chosen = { town, hotels };
            break;
          }
        }
        if (chosen) anchors.push(chosen);
      }
      nights.push(anchors);
    }
  }

  yield step("hotels", "Finding hotels where you'll stay");
  for (const w of stayWaypoints) await hotelsNear(geo[w]);

  yield step("places", "Picking places to visit along the way");
  let nightNo = 0;
  const nightTowns: string[] = [];
  const makeHotel = (hotels: Hotel[], town: GeoPlace): Stop => {
    nightNo += 1;
    const id = `stay-${nightNo}`;
    hotelMap[id] = hotels;
    const h = hotels[0];
    if (!h) {
      return {
        id,
        name: `Stay in ${town.name}`,
        kind: "stay",
        coordinate: toCoordinate(town),
        source_id: addSource(town.id),
        warnings: ["No hotel data found nearby. Search for a stay in this area."],
      };
    }
    return {
      id,
      name: h.name,
      kind: "stay",
      coordinate: { latitude: h.latitude, longitude: h.longitude },
      source_id: addSource(h.id),
      estimated_cost_inr: h.estPriceInr * rooms,
      cost_verified: false,
    };
  };
  const departFrom = (hotel: Stop): Stop => ({
    ...hotel,
    id: `depart-${hotel.id}`,
    name: `Leave ${hotel.name}`,
  });
  const point = (s: Stop): LatLon => ({ lat: s.coordinate.latitude, lon: s.coordinate.longitude });

  const drafts: Draft[] = [];
  let cursor: Stop = cityStop("origin", geo[0], "origin", `Start: ${geo[0].name}`);

  for (let i = 0; i < legCount; i++) {
    const to = geo[i + 1];
    const w = i + 1;
    const stayDays = alloc.get(w) ?? 0;
    const lastWaypoint = w === legCount;
    const isTripEnd = lastWaypoint && stayDays === 0;
    const toKind: StopType = endsHome && lastWaypoint ? "origin" : "destination";
    const path = overview[i].geometry;
    const days = perLegTravelDays[i];
    let from: Stop = cursor.kind === "stay" ? departFrom(cursor) : cursor;

    for (let j = 0; j < days; j++) {
      const arrival = j === days - 1;
      const items: Item[] = [{ stop: from }];

      if (mode === "road") {
        const endTown = arrival ? to : nights[i][j].town;
        const iStart = nearestIndex(path, point(from));
        const iEnd = arrival ? path.length - 1 : nearestIndex(path, endTown);
        const segment = path.slice(Math.min(iStart, iEnd), Math.max(iStart, iEnd) + 1);
        for (const p of await routePlaces(segment, 2)) items.push({ stop: placeStop(p) });
        if (arrival && isTripEnd) {
          items.push({ stop: cityStop(`dest-${w}`, to, toKind, `Arrive: ${to.name}`) });
          drafts.push({ items, travel: true, nightHotel: null });
        } else {
          const town = arrival ? to : nights[i][j].town;
          const hotels = arrival ? (cityHotelCache.get(to.id) ?? []) : nights[i][j].hotels;
          const near = arrival ? [] : pickCluster(await cityPool(town), 1, town);
          for (const p of near) items.push({ stop: placeStop(p) });
          const hotel = makeHotel(hotels, town);
          nightTowns.push(town.name);
          items.push({ stop: hotel });
          drafts.push({ items, travel: true, nightHotel: hotel });
          cursor = hotel;
          from = departFrom(hotel);
        }
      } else {
        const modeKm = modeOption.legs[i].distanceKm;
        const modeMin = modeOption.legs[i].minutes;
        items.push({
          stop: cityStop(`dest-${w}`, to, toKind, `Arrive: ${to.name}`),
          via: { km: modeKm, minutes: modeMin, source: `estimate:${mode}` },
        });
        addSource(`estimate:${mode}`);
        for (const p of pickCluster(await cityPool(to), 1, to)) items.push({ stop: placeStop(p) });
        if (isTripEnd) {
          drafts.push({ items, travel: true, nightHotel: null });
        } else {
          const hotel = makeHotel(cityHotelCache.get(to.id) ?? [], to);
          nightTowns.push(to.name);
          items.push({ stop: hotel });
          drafts.push({ items, travel: true, nightHotel: hotel });
          cursor = hotel;
          from = departFrom(hotel);
        }
      }
    }

    if (stayDays > 0) {
      const pool = await cityPool(to);
      for (let d = 1; d <= stayDays; d++) {
        const lastDay = lastWaypoint && d === stayDays;
        const start = departFrom(cursor);
        const items: Item[] = [{ stop: start }];
        const picks = pickCluster(pool, 3, point(start));
        for (const p of picks) items.push({ stop: placeStop(p) });
        if (picks.length === 0) {
          sightsMissing = true;
          start.warnings = ["No notable places found nearby. Explore locally."];
        }
        if (lastDay) {
          drafts.push({ items, travel: false, nightHotel: null });
        } else {
          const hotel = makeHotel(cityHotelCache.get(to.id) ?? [], to);
          nightTowns.push(to.name);
          items.push({ stop: hotel });
          drafts.push({ items, travel: false, nightHotel: hotel });
          cursor = hotel;
        }
      }
    }
  }

  if (sightsMissing) warnings.push("Some sightseeing data could not be loaded, so a few days may have fewer places.");

  yield step("legs", "Routing each day");
  const days: ItineraryDay[] = [];
  let fallbackUsed = false;
  const toLeg = (a: Stop, b: Stop, leg: RoutedLeg): Leg => {
    const geometry = decimate(leg.geometry, 80);
    return {
      from_stop_id: a.id,
      to_stop_id: b.id,
      distance_km: Math.round(leg.distanceKm * 10) / 10,
      travel_minutes: Math.round(leg.durationMin * TRAFFIC_FACTOR),
      geometry: (geometry.length >= 2 ? geometry : [point(a), point(b)]).map(toCoordinate),
      source_id: addSource("osrm:route"),
    };
  };
  const straight = (a: Stop, b: Stop): RoutedLeg => {
    fallbackUsed = true;
    const km = haversineKm(point(a), point(b)) * 1.3;
    return { distanceKm: km, durationMin: (km / 40) * 60 / TRAFFIC_FACTOR, geometry: [point(a), point(b)] };
  };

  for (const [index, draft] of drafts.entries()) {
    const legs: Leg[] = [];
    const items = draft.items;
    let i = 1;
    while (i < items.length) {
      const via = items[i].via;
      if (via) {
        legs.push({
          from_stop_id: items[i - 1].stop.id,
          to_stop_id: items[i].stop.id,
          distance_km: via.km,
          travel_minutes: via.minutes,
          geometry: [toCoordinate(point(items[i - 1].stop)), toCoordinate(point(items[i].stop))],
          source_id: via.source,
        });
        i += 1;
        continue;
      }
      let j = i;
      while (j < items.length && !items[j].via) j += 1;
      const run = items.slice(i - 1, j).map((it) => it.stop);
      let routed: RoutedLeg[];
      try {
        routed = await routeLegs(run.map(point));
        if (routed.length !== run.length - 1) throw new Error("mismatch");
      } catch {
        routed = run.slice(1).map((s, k) => straight(run[k], s));
      }
      routed.forEach((leg, k) => legs.push(toLeg(run[k], run[k + 1], leg)));
      i = j;
    }
    days.push({ day_number: index + 1, stops: items.map((it) => it.stop), legs });
  }
  if (fallbackUsed) warnings.push("Some legs use straight-line estimates because routing was unavailable.");

  // ---- Costs -------------------------------------------------------------------
  const allLegs = days.flatMap((d) => d.legs);
  const totalKm = allLegs.reduce((s, l) => s + l.distance_km, 0);
  const travelKm = drafts
    .map((d, k) => (d.travel ? days[k].legs.reduce((s, l) => s + l.distance_km, 0) : 0))
    .reduce((a, b) => a + b, 0);
  const nightsCount = drafts.filter((d) => d.nightHotel).length;
  const hotelTotal = drafts.reduce((sum, d) => {
    if (!d.nightHotel) return sum;
    const price = hotelMap[d.nightHotel.id]?.[0]?.estPriceInr ?? DEFAULT_ROOM_INR;
    return sum + price * rooms;
  }, 0);
  const dayCount = drafts.length;
  const costs: CostLine[] = [];
  if (mode === "road") {
    costs.push({
      label: "Fuel",
      amountInr: Math.round(fuelCost(totalKm, req)),
      detail: `${Math.round(totalKm)} km ÷ ${req.mileageKmpl} km/l × ₹${req.fuelPriceInr}/l`,
    });
    costs.push({
      label: "Tolls (estimate)",
      amountInr: Math.round(tollCost(travelKm)),
      detail: `${Math.round(travelKm)} km of inter-city driving × ₹${TOLL_INR_PER_KM}/km`,
    });
  } else {
    costs.push({
      label: `${mode === "train" ? "Train" : "Flight"} fares (estimate)`,
      amountInr: sumLegs(modeOption),
      detail: `${modeOption.label} for ${req.travellers} traveller${req.travellers > 1 ? "s" : ""}`,
    });
    costs.push({
      label: "Local transport (estimate)",
      amountInr: dayCount * LOCAL_TRANSPORT_INR_PER_DAY,
      detail: `${dayCount} days × ${fmtInr(LOCAL_TRANSPORT_INR_PER_DAY)} for cabs and autos`,
    });
  }
  costs.push({
    label: "Hotels (estimate)",
    amountInr: Math.round(hotelTotal),
    detail: `${nightsCount} night${nightsCount === 1 ? "" : "s"} × ${rooms} room${rooms > 1 ? "s" : ""}`,
  });
  costs.push({
    label: "Food (estimate)",
    amountInr: dayCount * req.travellers * FOOD_INR_PER_PERSON_DAY,
    detail: `${dayCount} days × ${req.travellers} × ${fmtInr(FOOD_INR_PER_PERSON_DAY)}`,
  });
  const totalInr = costs.reduce((s, c) => s + c.amountInr, 0);

  const maxDay = Math.max(...days.map((d) => d.legs.reduce((s, l) => s + l.travel_minutes, 0)));
  const longDay = days.findIndex(
    (d) => d.legs.reduce((s, l) => s + l.travel_minutes, 0) > req.driveHoursPerDay * 60 * 1.5,
  );
  if (mode === "road" && longDay >= 0) {
    warnings.push(`Day ${longDay + 1} has a long drive. Consider an extra night on the way.`);
  }
  if (req.budgetInr !== null && totalInr > req.budgetInr) {
    warnings.push(`Estimated total ${fmtInr(totalInr)} is over your ${fmtInr(req.budgetInr)} budget.`);
  }
  warnings.push("Costs and hotel prices are estimates, not live quotes.");

  const itinerary: Itinerary = {
    id: `route-${Date.now().toString(36)}`,
    title: `${routeLabel} by ${mode} · ${dayCount} days`,
    days,
    tool_result_ids: [...sources],
    daily_driving_limit_minutes: Math.max(600, Math.ceil(maxDay / 30) * 30),
    budget_inr: req.budgetInr ?? totalInr,
    warnings,
  };

  const extras: TripExtras = {
    mode,
    routeLabel,
    distanceKm: Math.round(infos.reduce((s, i) => s + i.roadKm, 0)),
    travelMinutes:
      mode === "road"
        ? Math.round(infos.reduce((s, i) => s + i.roadMinutes, 0))
        : modeOption.totalMinutes,
    travelDays,
    days: dayCount,
    nights: nightsCount,
    travellers: req.travellers,
    costs,
    totalInr,
    perPersonInr: Math.round(totalInr / req.travellers),
    assumptions: assumptionsFor(req, mode),
    hotels: hotelMap,
    places: placeNotes,
    options,
    cityHotels: [],
  };

  yield { type: "done", result: { itinerary, extras, nightTowns, skipped } };
}

function sumLegs(option: ModeOption): number {
  return option.legs.reduce((s, l) => s + l.costInr, 0);
}

function assumptionsFor(req: RouteRequest, mode: RouteRequest["mode"]): string[] {
  const rooms = roomsFor(req.travellers);
  const travel =
    mode === "local"
      ? [
          "This plan stays in one city; distances and times between sightseeing stops use OpenStreetMap road routing.",
          `Local transport is guessed at ₹${LOCAL_TRANSPORT_INR_PER_DAY} per day for cabs and autos.`,
        ]
      : mode === "road" || mode === null
      ? [
          "Distances come from OpenStreetMap road routing; drive times are increased by 20% for traffic and breaks.",
          `Driving is limited to about ${req.driveHoursPerDay} hours a day.`,
          `Fuel: ${req.mileageKmpl} km/l at ₹${req.fuelPriceInr}/l (say “mileage 18” or “petrol 105” to change).`,
          `Tolls are guessed at ₹${TOLL_INR_PER_KM}/km on inter-city driving.`,
        ]
      : [
          "Road distances from OpenStreetMap routing are used to estimate rail and flight distances.",
          "Train and flight fares and durations are estimates from distance. Check IRCTC or an airline app for real options.",
          `Local transport is guessed at ₹${LOCAL_TRANSPORT_INR_PER_DAY} per day for cabs and autos.`,
        ];
  return [
    ...travel,
    ...(mode === "local"
      ? []
      : [
          `Hotels come from OpenStreetMap near each stop. Room prices are guesses (₹${DEFAULT_ROOM_INR.toLocaleString("en-IN")} by default, or from the star rating).`,
        ]),
    `Food is ₹${FOOD_INR_PER_PERSON_DAY} per person per day. Entry fees are not included.`,
    "Places to visit are notable Wikipedia pages near the route. Opening hours are not checked.",
    `Costs are for ${req.travellers} traveller${req.travellers > 1 ? "s" : ""} (${rooms} room${rooms > 1 ? "s" : ""}). Say “4 people” to change.`,
  ];
}

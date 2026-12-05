import { haversineKm } from "../geo";
import type { LatLon } from "../geo";
import type { ModeLeg, ModeOption, RouteRequest, TravelMode } from "../types";

// All of these are rough planning assumptions, not live prices. They are surfaced in the UI.
export const TRAFFIC_FACTOR = 1.2;
export const TOLL_INR_PER_KM = 1.8;
export const FOOD_INR_PER_PERSON_DAY = 700;
export const LOCAL_TRANSPORT_INR_PER_DAY = 800;
export const DEFAULT_ROOM_INR = 2000;
const LOCAL_DRIVING_KM_PER_DAY = 40;
const RAIL_KM_FACTOR = 0.95;
const RAIL_KMH = 58;
const FLIGHT_KMH = 760;
const FLIGHT_OVERHEAD_MIN = 150;

const TRAIN_CLASSES = [
  { id: "train-3ac", label: "Train · 3AC", perKm: 1.3, base: 150 },
  { id: "train-sl", label: "Train · Sleeper", perKm: 0.5, base: 100 },
];

export const roomsFor = (travellers: number) => Math.ceil(travellers / 2);
export const fuelCost = (km: number, req: RouteRequest) => (km / req.mileageKmpl) * req.fuelPriceInr;
export const tollCost = (km: number) => km * TOLL_INR_PER_KM;

export interface LegInfo {
  from: string;
  to: string;
  roadKm: number;
  roadMinutes: number;
  start: LatLon;
  end: LatLon;
}

export const straightKm = (leg: LegInfo) => haversineKm(leg.start, leg.end);

export function travelDaysFor(minutes: number, hoursPerDay: number): number {
  return Math.max(1, Math.ceil(minutes / (hoursPerDay * 60)));
}

function trip(
  mode: TravelMode,
  legs: ModeLeg[],
  transportInr: number,
  req: RouteRequest,
  travelDays: number,
): { days: number; totalInr: number } {
  const days = Math.max(req.days ?? 0, travelDays + (req.days ? 0 : legs.length));
  const hotels = (days - 1) * roomsFor(req.travellers) * DEFAULT_ROOM_INR;
  const food = days * req.travellers * FOOD_INR_PER_PERSON_DAY;
  const local =
    mode === "road"
      ? fuelCost(days * LOCAL_DRIVING_KM_PER_DAY, req)
      : days * LOCAL_TRANSPORT_INR_PER_DAY;
  return { days, totalInr: Math.round(transportInr + hotels + food + local) };
}

/** Road vs train vs flight for the whole route, from real road distances plus simple estimates. */
export function compareModes(legs: LegInfo[], req: RouteRequest): ModeOption[] {
  const options: ModeOption[] = [];

  const roadLegs: ModeLeg[] = legs.map((l) => ({
    from: l.from,
    to: l.to,
    distanceKm: Math.round(l.roadKm),
    minutes: Math.round(l.roadMinutes),
    costInr: Math.round(fuelCost(l.roadKm, req) + tollCost(l.roadKm)),
  }));
  const roadTravelDays = legs.reduce(
    (n, l) => n + travelDaysFor(l.roadMinutes, req.driveHoursPerDay),
    0,
  );
  const roadTransport = roadLegs.reduce((s, l) => s + l.costInr, 0);
  options.push({
    id: "road",
    mode: "road",
    label: "Road · own car",
    legs: roadLegs,
    totalMinutes: roadLegs.reduce((s, l) => s + l.minutes, 0),
    totalCostInr: trip("road", roadLegs, roadTransport, req, roadTravelDays).totalInr,
    note: `Fuel at ${req.mileageKmpl} km/l and ₹${req.fuelPriceInr}/l plus estimated tolls, shared by everyone. Night halts needed.`,
  });

  for (const cls of TRAIN_CLASSES) {
    const trainLegs: ModeLeg[] = legs.map((l) => {
      const km = l.roadKm * RAIL_KM_FACTOR;
      return {
        from: l.from,
        to: l.to,
        distanceKm: Math.round(km),
        minutes: Math.round((km / RAIL_KMH) * 60 + 30),
        costInr: Math.round((km * cls.perKm + cls.base) * req.travellers),
      };
    });
    options.push({
      id: cls.id,
      mode: "train",
      label: cls.label,
      legs: trainLegs,
      totalMinutes: trainLegs.reduce((s, l) => s + l.minutes, 0),
      totalCostInr: trip("train", trainLegs, trainLegs.reduce((s, l) => s + l.costInr, 0), req, legs.length).totalInr,
      note: "Fare estimated from distance for all travellers. Check IRCTC for real trains, timings and availability.",
    });
  }

  const flightLegs: ModeLeg[] = legs.map((l) => {
    const km = straightKm(l);
    return {
      from: l.from,
      to: l.to,
      distanceKm: Math.round(km),
      minutes: Math.round((km / FLIGHT_KMH) * 60 + FLIGHT_OVERHEAD_MIN),
      costInr: Math.round(Math.max(2800, 2200 + 3 * km) * req.travellers),
    };
  });
  const shortHop = flightLegs.some((l) => l.distanceKm < 350);
  options.push({
    id: "flight",
    mode: "flight",
    label: "Flight · economy",
    legs: flightLegs,
    totalMinutes: flightLegs.reduce((s, l) => s + l.minutes, 0),
    totalCostInr: trip("flight", flightLegs, flightLegs.reduce((s, l) => s + l.costInr, 0), req, legs.length).totalInr,
    note: shortHop
      ? "Includes a short hop (under 350 km) where a flight is rarely worth it. Fares are estimates; direct flights may not exist."
      : "Fare estimated from distance, with about 2.5 h for airport transfer and check-in. Direct flights may not exist.",
  });

  return options;
}

import type { ApiArtifact, ApiMessage } from "./client";
import type { Artifact, ChatMessage } from "./components/MessageView";
import type {
  CostLine,
  Hotel,
  Itinerary,
  ModeOption,
  PlaceNote,
  RouteRequest,
  TravelMode,
  TripMode,
  TripExtras,
} from "./types";

// The API speaks snake_case; the UI's plan types are camelCase. These mappers are the one place
// that knows about both (see the field mapping appendix in docs/api-contracts.md).

interface ApiHotel {
  id: string;
  name: string;
  latitude: number;
  longitude: number;
  stars: number | null;
  est_price_inr: number;
  price_is_guess: boolean;
}

interface ApiExtras {
  mode: TripMode | null;
  route_label: string;
  distance_km: number;
  travel_minutes: number;
  travel_days: number;
  days: number;
  nights: number;
  travellers: number;
  costs: { label: string; amount_inr: number; detail: string }[];
  total_inr: number;
  per_person_inr: number;
  assumptions: string[];
  hotels: Record<string, ApiHotel[]>;
  places: Record<string, PlaceNote>;
  options: {
    id: string;
    mode: TravelMode;
    label: string;
    legs: { from: string; to: string; distance_km: number; minutes: number; cost_inr: number }[];
    total_minutes: number;
    total_cost_inr: number;
    note: string;
  }[];
  city_hotels: { city: string; hotels: ApiHotel[] }[];
}

interface ApiRequirements {
  waypoints: string[];
  mode: TripMode | null;
  days: number | null;
  travellers: number;
  mileage_kmpl: number;
  fuel_price_inr: number;
  drive_hours_per_day: number;
  budget_inr: number | null;
  round_trip: boolean;
}

const hotel = (h: ApiHotel): Hotel => ({
  id: h.id,
  name: h.name,
  latitude: h.latitude,
  longitude: h.longitude,
  stars: h.stars,
  estPriceInr: h.est_price_inr,
  priceIsGuess: h.price_is_guess,
});

export function toExtras(raw: Record<string, unknown>): TripExtras {
  const e = raw as unknown as ApiExtras;
  const mapHotels = (list: ApiHotel[]) => list.map(hotel);
  return {
    mode: e.mode,
    routeLabel: e.route_label,
    distanceKm: e.distance_km,
    travelMinutes: e.travel_minutes,
    travelDays: e.travel_days,
    days: e.days,
    nights: e.nights,
    travellers: e.travellers,
    costs: e.costs.map(
      (c): CostLine => ({ label: c.label, amountInr: c.amount_inr, detail: c.detail }),
    ),
    totalInr: e.total_inr,
    perPersonInr: e.per_person_inr,
    assumptions: e.assumptions,
    hotels: Object.fromEntries(Object.entries(e.hotels).map(([k, v]) => [k, mapHotels(v)])),
    places: e.places,
    options: e.options.map(
      (o): ModeOption => ({
        id: o.id,
        mode: o.mode,
        label: o.label,
        legs: o.legs.map((l) => ({
          from: l.from,
          to: l.to,
          distanceKm: l.distance_km,
          minutes: l.minutes,
          costInr: l.cost_inr,
        })),
        totalMinutes: o.total_minutes,
        totalCostInr: o.total_cost_inr,
        note: o.note,
      }),
    ),
    cityHotels: e.city_hotels.map((c) => ({ city: c.city, hotels: mapHotels(c.hotels) })),
  };
}

export function toRouteRequest(raw: Record<string, unknown>): RouteRequest {
  const r = raw as unknown as ApiRequirements;
  return {
    waypoints: r.waypoints,
    mode: r.mode,
    days: r.days,
    travellers: r.travellers,
    mileageKmpl: r.mileage_kmpl,
    fuelPriceInr: r.fuel_price_inr,
    driveHoursPerDay: r.drive_hours_per_day,
    budgetInr: r.budget_inr,
    roundTrip: r.round_trip,
  };
}

export interface LoadedArtifact {
  id: string;
  artifact: Artifact;
  request: RouteRequest;
}

/** A stored plan in the shape the panel and map expect. */
export function toArtifact(api: ApiArtifact): LoadedArtifact {
  return {
    id: api.id,
    artifact: {
      id: api.id,
      version: api.version,
      itinerary: api.itinerary as unknown as Itinerary,
      // Validation is part of the stored artifact; the server only stores plans that passed.
      validation: { state: "valid", requestId: null },
      extras: toExtras(api.extras),
    },
    request: toRouteRequest(api.requirements),
  };
}

export const artifactIdOf = (m: ApiMessage): string | undefined =>
  (m.artifact as { id?: string } | null)?.id;

/** A server message as a chat message. `artifacts` holds the full plans already fetched. */
export function toChatMessage(m: ApiMessage, artifacts: Map<string, LoadedArtifact>): ChatMessage {
  const artifactId = artifactIdOf(m);
  const expense = m.expense_card as { total?: number; count?: number } | null;
  const guide = m.guide_card as { id?: string; name?: string } | null;
  return {
    id: m.id,
    role: m.role,
    text: m.text,
    steps: m.steps.map((s) => ({ id: s.id, label: s.label })),
    done: m.status !== "streaming",
    runId: m.run_id ?? undefined,
    artifactId,
    artifact: artifactId ? artifacts.get(artifactId)?.artifact : undefined,
    expenseCard: expense?.count ? { total: expense.total ?? 0, count: expense.count } : undefined,
    guideCard: guide?.id ? { id: guide.id, name: guide.name ?? guide.id } : undefined,
  };
}

/**
 * Server messages are authoritative for the runs they own, so they replace the local copy of the
 * same message. Messages this browser doesn't have (written elsewhere) are added at the end;
 * messages only this browser has (expenses, guides) stay where they are.
 */
export function mergeMessages(local: ChatMessage[], server: ChatMessage[]): ChatMessage[] {
  const known = new Map(server.map((m) => [m.id, m]));
  const used = new Set<string>();
  const merged = local.map((m) => {
    const fresh = known.get(m.id);
    if (!fresh) return m;
    used.add(m.id);
    return { ...m, ...fresh, artifact: fresh.artifact ?? m.artifact };
  });
  return [...merged, ...server.filter((m) => !used.has(m.id))];
}

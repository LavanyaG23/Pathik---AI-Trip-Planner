import type { Coordinate, Itinerary, ItineraryDay, Leg, Stop, StopType, TripBrief } from "./types";

// Approximate hand-entered coordinates for a demo only. Real plans must source every
// coordinate from a geocoding/places tool (see claude.md, "Grounding").
const PLACES_SOURCE = "demo-places-1";
const ROUTE_SOURCE = "demo-route-1";

type Seed = Omit<Stop, "source_id" | "coordinate"> & { lat: number; lon: number };
type Extra = Partial<Omit<Stop, "source_id" | "coordinate">>;

const seed = (
  id: string,
  name: string,
  kind: StopType,
  lat: number,
  lon: number,
  extra: Extra = {},
): Seed => ({ id, name, kind, lat, lon, ...extra });

export type DestinationId = TripBrief["destination"];

interface Destination {
  name: string;
  keywords: RegExp;
  speedKmh: number;
  days: Seed[][];
}

export const DESTINATIONS: Record<DestinationId, Destination> = {
  varanasi: {
    name: "Varanasi",
    keywords: /\b(varanasi|banaras|benares|kashi)\b/i,
    speedKmh: 22,
    days: [
      [
        seed("kashi-vishwanath", "Kashi Vishwanath Temple", "temple", 25.3109, 83.0107, {
          estimated_cost_inr: 0,
          opening_hours: "03:00 – 23:00",
        }),
        seed("kachori-gali", "Kachori Gali breakfast", "food", 25.3112, 83.0103, {
          estimated_cost_inr: 150,
        }),
        seed("vishwanath-gali", "Banarasi silk, Vishwanath Gali", "shopping", 25.3105, 83.0105, {
          optional: true,
          estimated_cost_inr: 2500,
        }),
        seed("dashashwamedh", "Dashashwamedh Ghat", "sight", 25.3076, 83.0104, {
          estimated_cost_inr: 0,
        }),
        seed("ganga-aarti", "Ganga Aarti", "event", 25.3074, 83.0108, {
          opening_hours: "Around sunset (unverified)",
          warnings: ["Timing varies by season. Confirm locally."],
        }),
      ],
      [
        seed("sarnath-museum", "Sarnath Archaeological Museum", "sight", 25.3813, 83.0252, {
          estimated_cost_inr: 20,
          opening_hours: "09:00 – 17:00",
        }),
        seed("dhamek-stupa", "Dhamek Stupa", "sight", 25.3809, 83.0245, {
          estimated_cost_inr: 25,
        }),
        seed("mulagandha-kuti", "Mulagandha Kuti Vihar", "temple", 25.3815, 83.0261, {
          estimated_cost_inr: 0,
        }),
        seed("blue-lassi", "Blue Lassi", "food", 25.3098, 83.0106, { estimated_cost_inr: 120 }),
      ],
      [
        seed("assi-ghat", "Assi Ghat sunrise", "sight", 25.2886, 83.006, {
          estimated_cost_inr: 0,
        }),
        seed("sankat-mochan", "Sankat Mochan Hanuman Temple", "temple", 25.2801, 82.9995, {
          estimated_cost_inr: 0,
        }),
        seed("bhu-vishwanath", "New Vishwanath Temple, BHU", "temple", 25.2662, 82.9877, {
          estimated_cost_inr: 0,
        }),
        seed("ramnagar-fort", "Ramnagar Fort", "sight", 25.269, 83.029, {
          estimated_cost_inr: 50,
          opening_hours: "10:00 – 17:00",
        }),
        seed("thali-lunch", "Banarasi thali lunch", "food", 25.2851, 83.0052, {
          estimated_cost_inr: 350,
        }),
      ],
    ],
  },
  jaipur: {
    name: "Jaipur",
    keywords: /\b(jaipur|pink city)\b/i,
    speedKmh: 26,
    days: [
      [
        seed("hawa-mahal", "Hawa Mahal", "sight", 26.9239, 75.8267, {
          estimated_cost_inr: 50,
          opening_hours: "09:00 – 17:00",
        }),
        seed("city-palace", "City Palace", "sight", 26.9258, 75.8237, {
          estimated_cost_inr: 700,
          opening_hours: "09:30 – 17:00",
        }),
        seed("jantar-mantar", "Jantar Mantar", "sight", 26.9247, 75.8246, {
          estimated_cost_inr: 200,
        }),
        seed("lmb", "Laxmi Misthan Bhandar (LMB)", "food", 26.9189, 75.8262, {
          estimated_cost_inr: 400,
        }),
        seed("johari-bazaar", "Johari Bazaar jewellery & textiles", "shopping", 26.919, 75.8257, {
          optional: true,
          estimated_cost_inr: 3000,
        }),
      ],
      [
        seed("amber-fort", "Amber Fort", "sight", 26.9855, 75.8513, {
          estimated_cost_inr: 550,
          opening_hours: "08:00 – 17:30",
        }),
        seed("jal-mahal", "Jal Mahal viewpoint", "sight", 26.9534, 75.8462, {
          estimated_cost_inr: 0,
        }),
        seed("galta-ji", "Galta Ji Temple", "temple", 26.9185, 75.8625, {
          estimated_cost_inr: 0,
        }),
        seed("amber-light-show", "Amber Fort sound & light show", "event", 26.9855, 75.8513, {
          estimated_cost_inr: 200,
          opening_hours: "Evening (unverified)",
          warnings: ["Show times and days vary. Confirm before booking."],
        }),
      ],
      [
        seed("nahargarh", "Nahargarh Fort sunrise", "sight", 26.9373, 75.8155, {
          estimated_cost_inr: 200,
        }),
        seed("birla-mandir", "Birla Mandir", "temple", 26.892, 75.8157, {
          estimated_cost_inr: 0,
        }),
        seed("albert-hall", "Albert Hall Museum", "sight", 26.9117, 75.8195, {
          estimated_cost_inr: 150,
        }),
        seed("rawat-kachori", "Rawat Mishthan Bhandar kachori", "food", 26.9161, 75.8101, {
          estimated_cost_inr: 150,
        }),
        seed("bapu-bazaar", "Bapu Bazaar juttis & bandhani", "shopping", 26.9166, 75.8208, {
          optional: true,
          estimated_cost_inr: 1500,
        }),
      ],
    ],
  },
};

export const MAX_DEMO_DAYS = 3;

const ALWAYS_KEPT: StopType[] = ["origin", "destination", "stay", "transit"];

export function detectDestination(text: string): DestinationId | null {
  for (const id of Object.keys(DESTINATIONS) as DestinationId[]) {
    if (DESTINATIONS[id].keywords.test(text)) return id;
  }
  return null;
}

function haversineKm(a: Coordinate, b: Coordinate): number {
  const rad = Math.PI / 180;
  const dLat = (b.latitude - a.latitude) * rad;
  const dLon = (b.longitude - a.longitude) * rad;
  const h =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(a.latitude * rad) * Math.cos(b.latitude * rad) * Math.sin(dLon / 2) ** 2;
  return 2 * 6371 * Math.asin(Math.sqrt(h));
}

function makeLeg(from: Stop, to: Stop, speedKmh: number): Leg {
  const distance = haversineKm(from.coordinate, to.coordinate) * 1.35;
  return {
    from_stop_id: from.id,
    to_stop_id: to.id,
    distance_km: Math.round(distance * 10) / 10,
    // Straight-line distance with a road factor plus a fixed parking/walking buffer.
    travel_minutes: Math.round((distance / speedKmh) * 60) + 8,
    geometry: [from.coordinate, to.coordinate],
    source_id: ROUTE_SOURCE,
  };
}

export function buildDemoItinerary(brief: TripBrief): Itinerary {
  const destination = DESTINATIONS[brief.destination];
  const wanted = new Set<StopType>([...brief.interests, ...ALWAYS_KEPT]);
  const days: ItineraryDay[] = destination.days.slice(0, brief.days).map((seeds, index) => {
    const kept = seeds.filter((s) => wanted.has(s.kind));
    const chosen = kept.length > 0 ? kept : [seeds[0]];
    const stops: Stop[] = chosen.map(({ lat, lon, ...rest }) => ({
      ...rest,
      coordinate: { latitude: lat, longitude: lon },
      source_id: PLACES_SOURCE,
    }));
    const legs = stops.slice(1).map((stop, i) => makeLeg(stops[i], stop, destination.speedKmh));
    return { day_number: index + 1, stops, legs };
  });

  const warnings = ["Demo data: coordinates and costs are approximate and unverified."];
  const estimated = days
    .flatMap((d) => d.stops)
    .reduce((sum, s) => sum + (s.estimated_cost_inr ?? 0), 0);
  if (estimated > brief.budgetInr) {
    warnings.push(
      `Estimated spend ₹${Math.round(estimated).toLocaleString("en-IN")} exceeds your ₹${brief.budgetInr.toLocaleString("en-IN")} budget.`,
    );
  }

  return {
    id: `demo-${brief.destination}-${brief.days}d-${Date.now().toString(36)}`,
    title: `${destination.name} in ${brief.days} ${brief.days === 1 ? "day" : "days"}`,
    days,
    tool_result_ids: [PLACES_SOURCE, ROUTE_SOURCE],
    daily_driving_limit_minutes: 480,
    budget_inr: brief.budgetInr,
    warnings,
  };
}

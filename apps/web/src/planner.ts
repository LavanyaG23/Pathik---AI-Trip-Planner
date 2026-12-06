import { type ValidationResult, validateItinerary } from "./api";
import {
  DESTINATIONS,
  type DestinationId,
  MAX_DEMO_DAYS,
  buildDemoItinerary,
  detectDestination,
} from "./demo";
import { KINDS, formatInr } from "./kinds";
import { type CityGuide, findGuide, guideSummaryText, guidesInText } from "./guides";
import { parseBudget } from "./parsing";
import { parseRouteRequest } from "./route/parse";
import { type RoutePlan, planRoute } from "./route/plan";
import type { Itinerary, RouteRequest, StopType, TripBrief, TripExtras } from "./types";

export type PlannerEvent =
  | { type: "step"; id: string; label: string }
  | { type: "text"; delta: string }
  | { type: "brief"; brief: TripBrief }
  | { type: "route"; request: RouteRequest }
  | { type: "guide"; cityId: string; cityName: string }
  | {
      type: "itinerary";
      itinerary: Itinerary;
      validation: ValidationResult | null;
      extras?: TripExtras;
    };

export interface PlannerState {
  brief: TripBrief | null;
  route: RouteRequest | null;
}

export interface Planner {
  /** Streams events for one user message. Swap this for an SSE client when the API exists. */
  send(text: string, state: PlannerState): AsyncGenerator<PlannerEvent>;
}

const DEFAULT_INTERESTS: StopType[] = ["temple", "sight", "food"];
const DEFAULT_DAYS = 2;
const DEFAULT_BUDGET = 8000;

const INTEREST_WORDS: Record<string, StopType> = {
  temple: "temple",
  temples: "temple",
  spiritual: "temple",
  religious: "temple",
  sight: "sight",
  sights: "sight",
  sightseeing: "sight",
  ghat: "sight",
  ghats: "sight",
  fort: "sight",
  forts: "sight",
  history: "sight",
  heritage: "sight",
  museum: "sight",
  museums: "sight",
  food: "food",
  eat: "food",
  eating: "food",
  foodie: "food",
  restaurant: "food",
  restaurants: "food",
  event: "event",
  events: "event",
  aarti: "event",
  shopping: "shopping",
  shop: "shopping",
  market: "shopping",
  markets: "shopping",
  bazaar: "shopping",
};

const NEGATIONS = /\b(no|not|remove|skip|without|drop|exclude|don'?t|dont|less)\b/i;
const NUMBER_WORDS: Record<string, number> = { one: 1, a: 1, two: 2, three: 3, four: 4, five: 5 };

interface Parsed {
  destination: DestinationId | null;
  days: number | null;
  budgetInr: number | null;
  added: StopType[];
  removed: StopType[];
  only: boolean;
  clampedDays: boolean;
}

function parseDays(text: string): { days: number | null; clamped: boolean } {
  let value: number | null = null;
  const numeric = text.match(/(\d+)\s*-?\s*(?:days?|nights?)\b/i);
  const word = text.match(/\b(one|a|two|three|four|five)\s*-?\s*(?:days?|nights?)\b/i);
  if (numeric) value = Number(numeric[1]);
  else if (word) value = NUMBER_WORDS[word[1].toLowerCase()];
  else if (/\bweekend\b/i.test(text)) value = 2;
  if (value === null || value < 1) return { days: null, clamped: false };
  const days = Math.min(value, MAX_DEMO_DAYS);
  return { days, clamped: value > MAX_DEMO_DAYS };
}

export function parseMessage(text: string): Parsed {
  const added: StopType[] = [];
  const removed: StopType[] = [];
  // A negation applies to every interest in its clause ("skip temples and food").
  for (const clause of text.split(/[,.;!?]| but /i)) {
    const negative = NEGATIONS.test(clause);
    for (const word of clause.toLowerCase().match(/[a-z]+/g) ?? []) {
      const kind = INTEREST_WORDS[word];
      if (!kind) continue;
      const bucket = negative ? removed : added;
      if (!bucket.includes(kind)) bucket.push(kind);
    }
  }
  const { days, clamped } = parseDays(text);
  return {
    destination: detectDestination(text),
    days,
    budgetInr: parseBudget(text),
    added,
    removed,
    only: /\bonly\b/i.test(text),
    clampedDays: clamped,
  };
}

function mergeInterests(parsed: Parsed, previous: StopType[] | null): StopType[] {
  const base = previous ?? [];
  let next: StopType[];
  if (previous === null || parsed.only) {
    next = parsed.added.length > 0 ? [...parsed.added] : [...DEFAULT_INTERESTS];
  } else {
    next = [...new Set([...base, ...parsed.added])];
  }
  return next.filter((kind) => !parsed.removed.includes(kind));
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

async function* stream(text: string): AsyncGenerator<PlannerEvent> {
  for (const piece of text.match(/\S+\s*/g) ?? []) {
    yield { type: "text", delta: piece };
    await sleep(22);
  }
}

const joinKinds = (kinds: StopType[]) => {
  const labels = kinds.map((k) => KINDS[k].label.toLowerCase());
  return labels.length > 1
    ? `${labels.slice(0, -1).join(", ")} and ${labels[labels.length - 1]}`
    : labels.join("");
};

const HELP =
  "I can plan a road, train or flight trip between any two places (try “Plan a trip from Raipur to " +
  "Varanasi by road for 7 days”), or a city break in Varanasi or Jaipur (“3 days in Jaipur, temples " +
  "and food, budget ₹6000”).";

const joinList = (items: string[]) =>
  items.length > 1 ? `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}` : items.join("");

const hoursMin = (min: number) => {
  const h = Math.floor(min / 60);
  const m = Math.round(min % 60);
  return h === 0 ? `${m} min` : m === 0 ? `${h} h` : `${h} h ${m} min`;
};

function optionsText(req: RouteRequest, extras: TripExtras): string {
  const lines = [
    `Here's how ${extras.routeLabel} compares for ${req.travellers} traveller${req.travellers > 1 ? "s" : ""} (estimates, including hotels and food for the trip):`,
  ];
  for (const o of extras.options) {
    lines.push(`• ${o.label}: about ${hoursMin(o.totalMinutes)} travelling, trip total ${formatInr(o.totalCostInr)}`);
  }
  const cheapest = [...extras.options].sort((a, b) => a.totalCostInr - b.totalCostInr)[0];
  const fastest = [...extras.options].sort((a, b) => a.totalMinutes - b.totalMinutes)[0];
  lines.push(`Cheapest: ${cheapest.label}. Fastest: ${fastest.label}.`);
  const stays = extras.cityHotels
    .filter((c) => c.hotels.length > 0)
    .map((c) => `${c.city}: ${c.hotels.slice(0, 3).map((h) => h.name).join(", ")}`);
  if (stays.length > 0) lines.push(`Hotels to consider: ${stays.join(" · ")}.`);
  const hint = guideHint(extras.routeLabel.split(" → "));
  if (hint) lines.push(hint);
  lines.push("Tell me how you'd like to go, for example “go by road”, “by train” or “by flight”, and I'll build the day-by-day plan with stays. Road, train and flight times and fares are estimates, so check IRCTC or airline apps before booking.");
  return lines.join("\n");
}

function planText(req: RouteRequest, plan: RoutePlan, validation: ValidationResult | null, edited: boolean): string {
  const { extras, itinerary } = plan;
  const lines: string[] = [];
  const modeWord =
    extras.mode === "local"
      ? "city plan"
      : extras.mode === "road"
        ? "by road"
        : extras.mode === "train"
          ? "by train"
          : "by flight";
  lines.push(`${edited ? "Updated: " : ""}${extras.routeLabel} ${modeWord}, ${extras.days} days for ${req.travellers} traveller${req.travellers > 1 ? "s" : ""}.`);
  if (extras.mode === "local") {
    lines.push(`Local travel between stops is about ${hoursMin(extras.travelMinutes)} in total.`);
    for (const day of itinerary.days) {
      const visits = day.stops
        .filter((stop) => ["sight", "temple", "food", "event", "shopping"].includes(stop.kind))
        .map((stop) => stop.name);
      if (visits.length > 0) lines.push(`• Day ${day.day_number}: ${joinList(visits)}`);
    }
  } else if (extras.mode === "road") {
    lines.push(
      `Distance: ${extras.distanceKm} km, about ${hoursMin(extras.travelMinutes)} of driving (with a traffic allowance). At ${req.driveHoursPerDay} h a day that's ${extras.travelDays} day${extras.travelDays > 1 ? "s" : ""} on the road.`,
    );
  } else {
    lines.push(`Travel: about ${extras.distanceKm} km of road distance. By ${extras.mode} that's roughly ${hoursMin(extras.travelMinutes)} in total (estimated).`);
  }
  const nightLines: string[] = [];
  itinerary.days.slice(0, -1).forEach((day, i) => {
    const hotel = day.stops[day.stops.length - 1];
    if (hotel.kind !== "stay") return;
    const visits = day.stops.filter((s) => s.id.startsWith("wiki-")).map((s) => s.name);
    const town = plan.nightTowns[i];
    const stay = town ? `${town} (${hotel.name})` : hotel.name;
    nightLines.push(
      `• Day ${day.day_number}: ${visits.length ? `${joinList(visits)} → ` : ""}night in ${stay}`,
    );
  });
  if (nightLines.length > 0) {
    lines.push("Day by day:");
    lines.push(...nightLines.slice(0, 8));
    if (nightLines.length > 8) lines.push(`…and ${nightLines.length - 8} more nights in the panel.`);
  }
  lines.push(
    `Estimated cost: ${formatInr(extras.totalInr)} (${formatInr(extras.perPersonInr)} per person): ${extras.costs.map((c) => `${c.label.replace(/ \(estimate\)/, "").toLowerCase()} ${formatInr(c.amountInr)}`).join(", ")}.`,
  );
  if (extras.mode === "road") {
    lines.push(`I assumed ${req.mileageKmpl} km/l and petrol at ₹${req.fuelPriceInr}/l. Say “mileage 18” or “petrol 105” to change it.`);
  }
  if (plan.skipped.length > 0) lines.push(`I couldn't find ${plan.skipped.join(", ")}, so it's left out.`);
  if (validation?.state === "valid") lines.push("The itinerary passed the Pathik API's validation.");
  else if (validation?.state === "invalid") lines.push(`The API rejected it: ${validation.detail}`);
  else if (validation) lines.push("I couldn't reach the Pathik API, so it hasn't been validated.");
  const hint = guideHint(extras.routeLabel.split(" → "));
  if (hint) lines.push(hint);
  lines.push(
    extras.mode === "local"
      ? "Open the panel on the right for the map, local routes and costs. All costs are estimates."
      : "Open the panel on the right for the map, hotels and cost breakdown. All costs are estimates.",
  );
  return lines.join("\n");
}

async function* routeFlow(req: RouteRequest, edited: boolean): AsyncGenerator<PlannerEvent> {
  yield { type: "route", request: req };
  yield { type: "step", id: "parse_request", label: "Reading your request" };
  let plan: RoutePlan | null = null;
  try {
    for await (const event of planRoute(req)) {
      if (event.type === "step") yield event;
      else plan = event.result;
    }
  } catch (error) {
    const reason = error instanceof Error ? error.message : "Something went wrong.";
    yield* stream(`${reason} Check your connection and try again.`);
    return;
  }
  if (!plan) return;

  let validation: ValidationResult | null = null;
  if (req.mode !== null) {
    yield { type: "step", id: "validate", label: "Validating with the Pathik API" };
    validation = await validateItinerary(plan.itinerary);
  }
  yield { type: "itinerary", itinerary: plan.itinerary, validation, extras: plan.extras };
  yield* stream(
    req.mode === null ? optionsText(req, plan.extras) : planText(req, plan, validation, edited),
  );
}

const GUIDE_QUESTION =
  /\b(famous|known for|tell me about|culture|cultural|history|heritage|what to (eat|buy|shop)|where to (eat|shop)|best (food|shopping)|local (food|cuisine|specialit\w+)|specialit(y|ies)|city guide|guide to|festivals?|events? in)\b/i;
const PLAN_WORDS = /\b(plan|trip|itinerary|\d+\s*-?\s*days?|days? in|budget)\b/i;

const GENERIC_SUBJECT = /^(this|the|that|my|our|it|here|there|these|those)\b/i;

/** The place a question is about, when the text names one ("what is Delhi famous for"). */
function subjectOf(text: string): string | null {
  const patterns = [
    /what(?:'s| is| are)\s+([a-z][a-z .'-]*?)\s+(?:famous|known)/i,
    /\b(?:about|in|of)\s+([a-z][a-z .'-]*?)\s*(?:[?.!,]|$)/i,
  ];
  for (const pattern of patterns) {
    const match = text.match(pattern);
    const subject = match?.[1]?.trim();
    if (subject && !GENERIC_SUBJECT.test(subject)) return subject;
  }
  return null;
}

/** Which city guide a question is about: named in the text, else the current plan's city. */
function guideFor(text: string, state: PlannerState): CityGuide | null {
  if (!GUIDE_QUESTION.test(text) || PLAN_WORDS.test(text)) return null;
  const named = guidesInText(text)[0];
  if (named) return named;
  // A different place was named, so do not fall back to the current trip's city.
  if (subjectOf(text)) return null;
  if (state.brief) return findGuide(state.brief.destination);
  for (const place of [...(state.route?.waypoints ?? [])].reverse()) {
    const guide = findGuide(place);
    if (guide) return guide;
  }
  return null;
}

const guideHint = (names: string[]): string => {
  const guides = names.map(findGuide).filter((g): g is CityGuide => g !== null);
  const unique = [...new Set(guides.map((g) => g.city))];
  return unique.length > 0
    ? `Open the Guide tab to see what ${joinList(unique)} ${unique.length > 1 ? "are" : "is"} famous for: food, textiles, crafts, history and festivals.`
    : "";
};

/**
 * Whether the browser answers this message itself (city guides and the Varanasi/Jaipur demo
 * brief). Everything else, including route planning, goes to the server.
 */
export function isLocalIntent(text: string, state: PlannerState): boolean {
  let route = parseRouteRequest(text, state.route);
  const editsExisting = route !== null && route.waypoints === state.route?.waypoints;
  if (editsExisting && detectDestination(text) !== null) route = null;
  if (route) return false;
  if (GUIDE_QUESTION.test(text) && !PLAN_WORDS.test(text)) return true;
  return (parseMessage(text).destination ?? state.brief?.destination ?? null) !== null;
}

export const localPlanner: Planner = {
  async *send(text, state) {
    let route = parseRouteRequest(text, state.route);
    const editsExisting = route !== null && route.waypoints === state.route?.waypoints;
    // "3 days in Jaipur" after a route plan is a new city break, not a route edit.
    if (editsExisting && detectDestination(text) !== null) route = null;
    if (route) {
      yield* routeFlow(route, editsExisting);
      return;
    }

    if (GUIDE_QUESTION.test(text) && !PLAN_WORDS.test(text)) {
      const guide = guideFor(text, state);
      if (guide) {
        yield { type: "guide", cityId: guide.id, cityName: guide.city };
        yield* stream(guideSummaryText(guide));
      } else {
        yield* stream(
          "I only have city guides for Varanasi and Jaipur in this prototype. Ask me about one of those, or plan a trip and I'll show the guide for its cities.",
        );
      }
      return;
    }

    const brief = state.brief;
    const parsed = parseMessage(text);
    const destination = parsed.destination ?? brief?.destination ?? null;

    if (!destination) {
      yield* stream(`Happy to plan that. ${HELP}`);
      return;
    }

    const hasChange =
      parsed.destination !== null ||
      parsed.days !== null ||
      parsed.budgetInr !== null ||
      parsed.added.length > 0 ||
      parsed.removed.length > 0;
    if (brief && !hasChange) {
      yield* stream(`I couldn't tell what to change. ${HELP}`);
      return;
    }

    // Switching destination starts a fresh brief instead of editing the old one.
    const base = brief && destination === brief.destination ? brief : null;
    const next: TripBrief = {
      destination,
      days: parsed.days ?? base?.days ?? DEFAULT_DAYS,
      budgetInr: parsed.budgetInr ?? base?.budgetInr ?? DEFAULT_BUDGET,
      interests: mergeInterests(parsed, base?.interests ?? null),
    };

    const assumed: string[] = [];
    if (!base) {
      if (parsed.days === null) assumed.push(`${DEFAULT_DAYS} days`);
      if (parsed.budgetInr === null) assumed.push(`a ${formatInr(DEFAULT_BUDGET)} budget`);
    }

    yield { type: "brief", brief: next };
    const steps: [string, string][] = [
      ["parse_request", "Reading your request"],
      ["plan_route", "Routing between stops"],
      ["suggest_options", `Finding ${joinKinds(next.interests) || "places"}`],
      ["check_season_weather", "Checking season and weather"],
      ["assemble_itinerary", "Assembling the itinerary"],
    ];
    for (const [id, label] of steps) {
      yield { type: "step", id, label };
      await sleep(450);
    }

    const itinerary = buildDemoItinerary(next);
    yield { type: "step", id: "validate", label: "Validating with the Pathik API" };
    const validation = await validateItinerary(itinerary);
    yield { type: "itinerary", itinerary, validation };

    const name = DESTINATIONS[destination].name;
    const lead = base
      ? `Updated: ${itinerary.title}.`
      : `Here's your ${next.days}-day ${name} plan.`;
    const stopCount = itinerary.days.reduce((n, d) => n + d.stops.length, 0);
    const parts = [
      `${lead} ${stopCount} stops, focused on ${joinKinds(next.interests)}, with a budget of ${formatInr(next.budgetInr)}.`,
    ];
    if (assumed.length > 0) parts.push(`I assumed ${assumed.join(" and ")}. Tell me if that's off.`);
    if (parsed.clampedDays) parts.push(`The demo covers up to ${MAX_DEMO_DAYS} days.`);
    if (itinerary.warnings.some((w) => w.startsWith("Estimated spend"))) {
      parts.push("Heads up: the estimate is over your budget. You can drop shopping or events.");
    }
    if (validation.state === "valid") parts.push("The itinerary passed the Pathik API's validation.");
    else if (validation.state === "invalid") parts.push(`The API rejected it: ${validation.detail}`);
    else parts.push("I couldn't reach the Pathik API, so it hasn't been validated.");
    const hint = guideHint([name]);
    if (hint) parts.push(hint);
    parts.push("Open the panel on the right to explore the map. You can keep refining it here.");
    yield* stream(parts.join(" "));
  },
};

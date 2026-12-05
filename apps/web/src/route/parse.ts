import { parseBudget } from "../parsing";
import type { RouteRequest, TravelMode } from "../types";

export const DEFAULT_MILEAGE_KMPL = 15;
export const DEFAULT_PETROL_INR = 100;
const DEFAULT_DIESEL_INR = 90;
export const DEFAULT_DRIVE_HOURS = 6;

// Words that can follow a place name in a sentence but are not part of it.
const CUT =
  /\s+(?:by|for|in|with|including|include|also|must|using|within|under|budget|mileage|petrol|diesel|car|people|persons|travell?ers|days?|nights?|and|then|via|so|where|which|that|please)\b.*$|\s+\d.*$/i;
const NOT_A_PLACE = new Set([
  "also", "include", "including", "must", "visit", "see", "explore", "stops", "stop", "places",
  "the", "a", "my", "me", "it", "there", "some", "all", "few", "good", "options", "option", "best",
]);

const titleCase = (s: string) => s.replace(/\b\w/g, (c) => c.toUpperCase());

function cleanPlace(raw: string): string | null {
  const s = raw.replace(/[?!.,]+$/g, "").trim().replace(CUT, "").trim();
  if (!s) return null;
  const words = s.split(/\s+/);
  if (NOT_A_PLACE.has(words[0].toLowerCase()) || words.length > 3) return null;
  return titleCase(s);
}

function parseWaypoints(text: string): string[] {
  const match =
    text.match(/\bfrom\s+(.+?)\s+to\s+(.+)$/i) ??
    text.match(/\b(?:trip|travel|drive|journey|route|road ?trip)\s+(?:of\s+)?(.+?)\s+to\s+(.+)$/i);
  if (!match) return [];
  const origin = cleanPlace(match[1]);
  if (!origin) return [];
  const rest = match[2]
    .split(/\s*(?:,|\band\b|\bthen\b|\bback\s+to\b|\bto\b|\bvia\b|\bfollowed by\b)\s*/i)
    .map(cleanPlace)
    .filter((p): p is string => p !== null);
  const names = [origin, ...rest];
  return names.filter((n, i) => i === 0 || n.toLowerCase() !== names[i - 1].toLowerCase());
}

function parseMode(text: string): TravelMode | null {
  const modes = new Set<TravelMode>();
  if (/\b(road|car|drive|driving|self[- ]drive|road ?trip|mileage)\b/i.test(text)) modes.add("road");
  if (/\b(train|rail|railway|irctc)\b/i.test(text)) modes.add("train");
  if (/\b(flight|flights|fly|flying|plane|airplane)\b/i.test(text)) modes.add("flight");
  return modes.size === 1 ? [...modes][0] : null;
}

function parseTravellers(text: string): number | null {
  const direct = text.match(/(\d+)\s*(?:people|persons?|travell?ers|adults|pax|friends|members)\b/i);
  const group = text.match(/\b(?:family|group|party) of (\d+)\b/i);
  const n = direct ? Number(direct[1]) : group ? Number(group[1]) : null;
  if (n !== null) return Math.min(Math.max(n, 1), 20);
  if (/\bsolo\b|\bby myself\b|\balone\b/i.test(text)) return 1;
  if (/\bcouple\b/i.test(text)) return 2;
  return null;
}

function parseDays(text: string): number | null {
  const numeric = text.match(/(\d+)\s*-?\s*(?:days?|nights?)\b/i);
  if (numeric) return Math.min(Math.max(Number(numeric[1]), 1), 30);
  return /\bweekend\b/i.test(text) ? 2 : null;
}

/**
 * Reads "from A to B (and back to C) by road for N days ..." into a RouteRequest.
 * With a previous request, a message without places only updates its settings.
 */
export function parseRouteRequest(text: string, prev: RouteRequest | null): RouteRequest | null {
  const places = parseWaypoints(text);
  const mode = parseMode(text);
  const days = parseDays(text);
  const travellers = parseTravellers(text);
  const mileage =
    text.match(/(\d+(?:\.\d+)?)\s*(?:kmpl|km\s*\/\s*l|km per lit)/i) ??
    text.match(/mileage\D{0,8}(\d+(?:\.\d+)?)/i);
  const fuel = text.match(/(?:petrol|diesel|fuel)\D{0,15}(\d{2,3}(?:\.\d+)?)/i);
  const diesel = /\bdiesel\b/i.test(text);
  const hours = text.match(
    /(\d+(?:\.\d+)?)\s*(?:h|hrs?|hours?)\s*(?:of\s+)?(?:driving|drive)?\s*(?:per|a|each|\/)\s*day/i,
  );
  const budget = parseBudget(text);

  const hasSettings =
    mode !== null ||
    days !== null ||
    travellers !== null ||
    mileage !== null ||
    fuel !== null ||
    hours !== null ||
    budget !== null ||
    diesel;
  const isNew = places.length >= 2;
  if (!isNew && !(prev && hasSettings)) return null;

  const next: RouteRequest = isNew
    ? {
        waypoints: places,
        mode: null,
        days: null,
        travellers: prev?.travellers ?? 2,
        mileageKmpl: prev?.mileageKmpl ?? DEFAULT_MILEAGE_KMPL,
        fuelPriceInr: prev?.fuelPriceInr ?? DEFAULT_PETROL_INR,
        driveHoursPerDay: prev?.driveHoursPerDay ?? DEFAULT_DRIVE_HOURS,
        budgetInr: null,
        roundTrip: false,
      }
    : { ...(prev as RouteRequest) };

  if (mode) next.mode = mode;
  if (days !== null) next.days = days;
  if (travellers !== null) next.travellers = travellers;
  if (mileage) next.mileageKmpl = Math.min(Math.max(Number(mileage[1]), 5), 40);
  if (fuel) next.fuelPriceInr = Number(fuel[1]);
  else if (diesel && !prev) next.fuelPriceInr = DEFAULT_DIESEL_INR;
  if (hours) next.driveHoursPerDay = Math.min(Math.max(Number(hours[1]), 2), 12);
  if (budget !== null) next.budgetInr = budget;

  if (isNew) {
    const wantsReturn = /\b(round ?trip|return trip|come back|and back(?!\s+to)|return)\b/i.test(text);
    const first = next.waypoints[0];
    const last = next.waypoints[next.waypoints.length - 1];
    if (wantsReturn && last.toLowerCase() !== first.toLowerCase()) {
      next.waypoints = [...next.waypoints, first];
    }
    next.roundTrip = next.waypoints[next.waypoints.length - 1].toLowerCase() === first.toLowerCase();
  }
  return next;
}

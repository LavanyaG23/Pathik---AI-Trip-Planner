import type { Coordinate, Hotel, StopType } from "./types";

export interface LatLon {
  lat: number;
  lon: number;
}

export const toCoordinate = (p: LatLon): Coordinate => ({ latitude: p.lat, longitude: p.lon });

export function haversineKm(a: LatLon, b: LatLon): number {
  const rad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * rad;
  const dLon = (b.lon - a.lon) * rad;
  const h =
    Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLon / 2) ** 2;
  return 2 * 6371 * Math.asin(Math.sqrt(h));
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

async function fetchJson<T>(
  url: string,
  attempts = 2,
  backoffMs = 800,
  headers?: Record<string, string>,
): Promise<T> {
  let lastError: unknown;
  for (let i = 0; i < attempts; i++) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 25000);
    try {
      const res = await fetch(url, { signal: controller.signal, headers });
      if (res.ok) return (await res.json()) as T;
      lastError = new Error(`HTTP ${res.status}`);
    } catch (error) {
      lastError = error;
    } finally {
      clearTimeout(timer);
    }
    if (i < attempts - 1) await sleep(backoffMs * (i + 1));
  }
  throw lastError instanceof Error ? lastError : new Error("Request failed");
}

const cache = new Map<string, Promise<unknown>>();

function cached<T>(key: string, load: () => Promise<T>): Promise<T> {
  const hit = cache.get(key);
  if (hit) return hit as Promise<T>;
  const promise = load();
  cache.set(key, promise);
  promise.catch(() => cache.delete(key));
  return promise;
}

// Nominatim's usage policy allows at most one request per second.
let nominatimQueue: Promise<unknown> = Promise.resolve();
let lastNominatim = 0;

function nominatim<T>(endpoint: "search" | "reverse", params: Record<string, string>): Promise<T> {
  const query = new URLSearchParams({ format: "jsonv2", "accept-language": "en", ...params });
  const url = `https://nominatim.openstreetmap.org/${endpoint}?${query}`;
  return cached(url, () => {
    const run = nominatimQueue.then(async () => {
      const wait = lastNominatim + 1100 - Date.now();
      if (wait > 0) await sleep(wait);
      lastNominatim = Date.now();
      return fetchJson<T>(url);
    });
    nominatimQueue = run.catch(() => undefined);
    return run;
  });
}

// Wikimedia asks API clients to identify themselves; without this header they throttle us hard.
const WIKI_HEADERS = { "Api-User-Agent": "PathikTripPlanner/0.1 (open-source trip planning demo)" };
let wikiQueue: Promise<unknown> = Promise.resolve();
let lastWiki = 0;

function wikipedia<T>(url: string): Promise<T> {
  return cached(url, () => {
    const run = wikiQueue.then(async () => {
      const wait = lastWiki + 150 - Date.now();
      if (wait > 0) await sleep(wait);
      lastWiki = Date.now();
      return fetchJson<T>(url, 3, 1500, WIKI_HEADERS);
    });
    wikiQueue = run.catch(() => undefined);
    return run;
  });
}

export interface GeoPlace extends LatLon {
  id: string;
  name: string;
}

interface NominatimItem {
  lat: string;
  lon: string;
  name?: string;
  display_name: string;
  osm_type: string;
  osm_id: number;
  type?: string;
  extratags?: Record<string, string>;
  address?: Record<string, string>;
}

export async function geocode(query: string): Promise<GeoPlace | null> {
  const attempts: Record<string, string>[] = [{ countrycodes: "in" }, {}];
  for (const extra of attempts) {
    const items = await nominatim<NominatimItem[]>("search", { q: query, limit: "1", ...extra });
    const item = items[0];
    if (item) {
      return {
        id: `nominatim:${item.osm_type}${item.osm_id}`,
        name: item.name || item.display_name.split(",")[0],
        lat: Number(item.lat),
        lon: Number(item.lon),
      };
    }
  }
  return null;
}

export async function reverseTown(point: LatLon): Promise<GeoPlace> {
  const fallback: GeoPlace = { id: "nominatim:point", name: "Roadside stop", ...point };
  try {
    const item = await nominatim<NominatimItem>("reverse", {
      lat: String(point.lat),
      lon: String(point.lon),
      zoom: "10",
      addressdetails: "1",
    });
    if (!item?.lat) return fallback;
    const a = item.address ?? {};
    const raw =
      a.city || a.town || a.municipality || a.village || a.county || a.state_district || item.name;
    const name = raw?.replace(/\s+(tahsil|tehsil|taluk|taluka|block|district|division|mandal)$/i, "");
    return {
      id: `nominatim:${item.osm_type}${item.osm_id}`,
      name: name || fallback.name,
      lat: Number(item.lat),
      lon: Number(item.lon),
    };
  } catch {
    return fallback;
  }
}

const HOTEL_TYPES = new Set(["hotel", "guest_house", "motel", "resort"]);
// Hostels, hostels run by governments, student dorms and the like are not what travellers want.
const NOT_A_HOTEL =
  /\b(government|govt|boys|girls|students?|hostel|dormitory|school|college|university|ashram|trust|bhawan|sadan)\b/i;
const CHAIN =
  /\b(hilton|taj|marriott|hyatt|radisson|itc|oberoi|leela|ihg|holiday inn|novotel|sheraton|westin|vivanta|lemon tree|ramada|courtyard|fairfield|hampton|ibis|crowne)\b/i;
const STAR_PRICE: Record<number, number> = { 1: 1200, 2: 1500, 3: 2600, 4: 4800, 5: 8500 };
const DEFAULT_HOTEL_PRICE = 2000;
const TARGET_PRICE = 2500;

export async function findHotels(center: LatLon): Promise<Hotel[]> {
  for (const span of [0.1, 0.3]) {
    const viewbox = [center.lon - span, center.lat + span, center.lon + span, center.lat - span].join(",");
    let items: NominatimItem[];
    try {
      items = await nominatim<NominatimItem[]>("search", {
        q: "hotel",
        viewbox,
        bounded: "1",
        limit: "30",
        extratags: "1",
      });
    } catch {
      return [];
    }
    const seen = new Set<string>();
    const hotels: Hotel[] = [];
    for (const item of items) {
      const name = item.name?.trim().replace(/[,;.\s]+$/g, "");
      if (!name || !item.type || !HOTEL_TYPES.has(item.type) || NOT_A_HOTEL.test(name)) continue;
      if (seen.has(name.toLowerCase())) continue;
      seen.add(name.toLowerCase());
      const tagged = Number.parseInt(item.extratags?.stars ?? "", 10);
      const stars = Number.isFinite(tagged) && tagged >= 1 && tagged <= 5 ? tagged : CHAIN.test(name) ? 4 : null;
      hotels.push({
        id: `nominatim:${item.osm_type}${item.osm_id}`,
        name,
        latitude: Number(item.lat),
        longitude: Number(item.lon),
        stars,
        estPriceInr: stars ? STAR_PRICE[stars] : DEFAULT_HOTEL_PRICE,
        priceIsGuess: true,
      });
    }
    if (hotels.length > 0) {
      // Suggest mid-range options first; the rest are alternatives.
      hotels.sort(
        (a, b) =>
          Math.abs(a.estPriceInr - TARGET_PRICE) - Math.abs(b.estPriceInr - TARGET_PRICE) ||
          haversineKm(center, { lat: a.latitude, lon: a.longitude }) -
            haversineKm(center, { lat: b.latitude, lon: b.longitude }),
      );
      return hotels.slice(0, 4);
    }
  }
  return [];
}

export interface RoutedLeg {
  distanceKm: number;
  durationMin: number;
  geometry: LatLon[];
}

interface OsrmResponse {
  code: string;
  routes?: {
    distance: number;
    duration: number;
    geometry?: { coordinates: [number, number][] };
    legs: {
      distance: number;
      duration: number;
      steps?: { geometry: { coordinates: [number, number][] } }[];
    }[];
  }[];
}

const toPoints = (coords: [number, number][]): LatLon[] => coords.map(([lon, lat]) => ({ lat, lon }));
const pathOf = (points: LatLon[]) => points.map((p) => `${p.lon.toFixed(5)},${p.lat.toFixed(5)}`).join(";");

/** Real road route between two places, with the full road geometry. */
export function routeOverview(a: LatLon, b: LatLon): Promise<RoutedLeg> {
  const url = `https://router.project-osrm.org/route/v1/driving/${pathOf([a, b])}?overview=full&geometries=geojson`;
  return cached(url, async () => {
    const data = await fetchJson<OsrmResponse>(url);
    const route = data.routes?.[0];
    if (data.code !== "Ok" || !route?.geometry) throw new Error("No road route found");
    return {
      distanceKm: route.distance / 1000,
      durationMin: route.duration / 60,
      geometry: toPoints(route.geometry.coordinates),
    };
  });
}

/** Road legs through the given stops in order, with per-leg geometry. */
export function routeLegs(points: LatLon[]): Promise<RoutedLeg[]> {
  const url = `https://router.project-osrm.org/route/v1/driving/${pathOf(points)}?overview=false&steps=true&geometries=geojson`;
  return cached(url, async () => {
    const data = await fetchJson<OsrmResponse>(url);
    const route = data.routes?.[0];
    if (data.code !== "Ok" || !route) throw new Error("No road route found");
    return route.legs.map((leg) => ({
      distanceKm: leg.distance / 1000,
      durationMin: leg.duration / 60,
      geometry: toPoints((leg.steps ?? []).flatMap((s) => s.geometry.coordinates)),
    }));
  });
}

export function decimate(points: LatLon[], max: number): LatLon[] {
  if (points.length <= max) return points;
  const step = (points.length - 1) / (max - 1);
  const out: LatLon[] = [];
  for (let i = 0; i < max; i++) out.push(points[Math.round(i * step)]);
  return out;
}

export function cumulativeKm(points: LatLon[]): number[] {
  const cum = [0];
  for (let i = 1; i < points.length; i++) cum.push(cum[i - 1] + haversineKm(points[i - 1], points[i]));
  return cum;
}

export function pointAtKm(points: LatLon[], cum: number[], km: number): LatLon {
  const target = Math.max(0, Math.min(km, cum[cum.length - 1]));
  let lo = 0;
  let hi = cum.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (cum[mid] < target) lo = mid + 1;
    else hi = mid;
  }
  return points[lo];
}

/** Index of the polyline point closest to p. */
export function nearestIndex(points: LatLon[], p: LatLon): number {
  let best = 0;
  let bestDist = Number.POSITIVE_INFINITY;
  for (let i = 0; i < points.length; i++) {
    const d = haversineKm(points[i], p);
    if (d < bestDist) {
      bestDist = d;
      best = i;
    }
  }
  return best;
}

export interface Place extends LatLon {
  pageId: number;
  title: string;
  description: string;
  kind: StopType;
  score: number;
  url: string;
}

const REJECT =
  /\b(village|town|city|locality|neighbou?rhood|district|tehsil|taluk|panchayat|constituency|block|municipality|suburb|settlement|census|railway station|airport|school|college|institute|hospital|bank|company|stadium|cricket|film|politician|album|highway|road)\b/i;
const TEMPLE =
  /\b(temple|mandir|shrine|ashram|jyotirlinga|shakti ?peeth|pilgrimage|tirtha?)\b/i;
const HINDU_SITE =
  /\b(hindu(?:ism)?|mandir|jyotirlinga|shakti ?peeth|char ?dham|dhaa?m|tirtha?|vaishnav(?:ism)?|shaiv(?:ism)?|shakt(?:ism)?|shiva|shiv|vishnu|krishna|rama|ram|hanuman|durga|kali|lakshmi|ganesh|ganesha|jagannath|venkateswara|balaji|ayyappa|murugan|parvati|saraswati)\b/i;
const OTHER_FAITH =
  /\b(buddhist|buddhism|buddha|sikh|sikhism|jain|jainism|christian|christianity|church|cathedral|mosque|masjid|islam|muslim|dargah|synagogue|jewish|judaism|monastery|stupa|gurdwara)\b/i;
const RELIGIOUS_SITE =
  /\b(temple|shrine|place of worship|monastery|stupa|gurdwara|dargah|mosque|masjid|church|cathedral|synagogue|ashram|mandir)\b/i;
const SIGHT =
  /\b(fort|fortress|palace|museum|monument|tomb|ghat|waterfall|falls|lake|national park|sanctuary|wildlife|dam|cave|caves|garden|memorial|observatory|ruins|haveli|tower|gate|hill|viewpoint|archaeological|reservoir|zoo|stepwell|baoli|heritage|cenotaph|temple complex)\b/i;
const STRONG =
  /\b(fort|palace|museum|waterfall|national park|jyotirlinga|unesco|ghat|stepwell|tomb|sanctuary|caves)\b/i;

function classify(title: string, description: string): { kind: StopType; score: number } | null {
  const text = `${title} ${description}`;
  if (/\b(hotel|resort|restaurant|mall|lodge|station|airport|junction)\b/i.test(text)) return null;
  if (OTHER_FAITH.test(text) && RELIGIOUS_SITE.test(text)) return null;
  const temple = TEMPLE.test(text) && HINDU_SITE.test(text);
  if (REJECT.test(description) && !temple && !STRONG.test(text)) return null;
  const sight = SIGHT.test(text);
  if (!temple && !sight) return null;
  const score = 3 + (STRONG.test(text) ? 2 : 0) + (description ? 1 : 0);
  return { kind: temple && !SIGHT.test(description) ? "temple" : sight ? "sight" : "temple", score };
}

interface WikiResponse {
  query?: {
    pages?: Record<
      string,
      {
        pageid: number;
        title: string;
        description?: string;
        coordinates?: { lat: number; lon: number }[];
      }
    >;
  };
}

/** Notable attractions within ~10 km, from Wikipedia's geosearch. */
export async function nearbyPlaces(center: LatLon): Promise<Place[]> {
  const params = new URLSearchParams({
    action: "query",
    format: "json",
    origin: "*",
    generator: "geosearch",
    ggscoord: `${center.lat.toFixed(4)}|${center.lon.toFixed(4)}`,
    ggsradius: "10000",
    ggslimit: "40",
    prop: "coordinates|description",
    colimit: "40",
  });
  const data = await wikipedia<WikiResponse>(`https://en.wikipedia.org/w/api.php?${params}`);
  const places: Place[] = [];
  for (const page of Object.values(data.query?.pages ?? {})) {
    const coord = page.coordinates?.[0];
    if (!coord) continue;
    const description = page.description ?? "";
    const verdict = classify(page.title, description);
    if (!verdict) continue;
    places.push({
      pageId: page.pageid,
      title: page.title,
      description,
      lat: coord.lat,
      lon: coord.lon,
      kind: verdict.kind,
      score: verdict.score,
      url: `https://en.wikipedia.org/?curid=${page.pageid}`,
    });
  }
  return places;
}

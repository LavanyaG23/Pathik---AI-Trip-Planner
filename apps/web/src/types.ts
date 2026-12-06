// Mirrors apps/api/src/pathik/domain/itinerary.py
export type StopType =
  | "origin"
  | "destination"
  | "sight"
  | "temple"
  | "event"
  | "shopping"
  | "food"
  | "stay"
  | "transit";

export interface Coordinate {
  latitude: number;
  longitude: number;
}

export interface Stop {
  id: string;
  name: string;
  kind: StopType;
  coordinate: Coordinate;
  source_id: string;
  optional?: boolean;
  selected?: boolean;
  date?: string | null;
  estimated_cost_inr?: number | null;
  cost_verified?: boolean;
  opening_hours?: string | null;
  opening_hours_verified?: boolean;
  warnings?: string[];
}

export interface Leg {
  from_stop_id: string;
  to_stop_id: string;
  distance_km: number;
  travel_minutes: number;
  geometry: Coordinate[];
  source_id: string;
}

export interface ItineraryDay {
  day_number: number;
  date?: string | null;
  stops: Stop[];
  legs: Leg[];
}

export interface Itinerary {
  id: string;
  title: string;
  days: ItineraryDay[];
  tool_result_ids: string[];
  daily_driving_limit_minutes: number;
  budget_inr?: number | null;
  warnings: string[];
}

export interface Problem {
  title: string;
  status: number;
  detail: string;
  request_id: string;
}

export interface TripBrief {
  destination: "varanasi" | "jaipur";
  days: number;
  budgetInr: number;
  interests: StopType[];
}

export type TravelMode = "road" | "train" | "flight";
export type TripMode = TravelMode | "local";

/** A city plan or road/train/flight trip parsed from the user's message. */
export interface RouteRequest {
  waypoints: string[];
  /** null means the user hasn't chosen yet, so we compare all modes first. */
  mode: TripMode | null;
  days: number | null;
  travellers: number;
  mileageKmpl: number;
  fuelPriceInr: number;
  driveHoursPerDay: number;
  budgetInr: number | null;
  roundTrip: boolean;
}

export interface Hotel {
  id: string;
  name: string;
  latitude: number;
  longitude: number;
  stars: number | null;
  estPriceInr: number;
  priceIsGuess: boolean;
}

export interface PlaceNote {
  description: string;
  url: string;
}

export interface CostLine {
  label: string;
  amountInr: number;
  detail: string;
}

export interface ModeLeg {
  from: string;
  to: string;
  distanceKm: number;
  minutes: number;
  costInr: number;
}

export interface ModeOption {
  id: string;
  mode: TravelMode;
  label: string;
  legs: ModeLeg[];
  totalMinutes: number;
  totalCostInr: number;
  note: string;
}

/** Plan details that don't fit the strict backend Itinerary schema. */
export interface TripExtras {
  mode: TripMode | null;
  routeLabel: string;
  distanceKm: number;
  travelMinutes: number;
  travelDays: number;
  days: number;
  nights: number;
  travellers: number;
  costs: CostLine[];
  totalInr: number;
  perPersonInr: number;
  assumptions: string[];
  hotels: Record<string, Hotel[]>;
  places: Record<string, PlaceNote>;
  options: ModeOption[];
  cityHotels: { city: string; hotels: Hotel[] }[];
}

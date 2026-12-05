# API contracts

Request and response bodies for every endpoint in [api-inventory.md](api-inventory.md). The schemas
below are written in TypeScript notation for readability; the source of truth is the Pydantic models,
exported as OpenAPI.

## 0. Conventions

- Base path `/v1`. JSON is `snake_case`. Timestamps are RFC 3339 UTC strings. Money is INR (`*_inr`).
- Auth: `Authorization: Bearer <jwt>` on every `/v1` call except `POST /v1/auth/guest`.
- IDs are opaque strings with a type prefix: `chat_`, `msg_`, `run_`, `art_`, `exp_`, `usr_`.
- Models that already exist in the backend (`Coordinate`, `Stop`, `Leg`, `ItineraryDay`, `Itinerary`) are
  strict: unknown fields are rejected (`extra="forbid"`). Extra plan data lives in `TripExtras`.
- Errors use `application/problem+json`; see [section 4](#4-errors).
- Lists return `{ items, next_cursor }`; `next_cursor` is `null` on the last page.

## 1. Shared schemas

### 1.1 Itinerary (exists in `domain/itinerary.py`)

```ts
type StopType =
  | "origin" | "destination" | "sight" | "temple" | "event"
  | "shopping" | "food" | "stay" | "transit";

interface Coordinate { latitude: number; longitude: number }   // -90..90, -180..180

interface Stop {
  id: string;                     // 1..100 chars, unique within the itinerary
  name: string;                   // 1..200 chars
  kind: StopType;
  coordinate: Coordinate;
  source_id: string;              // must appear in Itinerary.tool_result_ids
  optional?: boolean;             // default false
  selected?: boolean;             // default true
  date?: string | null;
  estimated_cost_inr?: number | null;   // >= 0
  cost_verified?: boolean;        // default false
  opening_hours?: string | null;
  opening_hours_verified?: boolean;     // default false
  warnings?: string[];
}

interface Leg {
  from_stop_id: string;
  to_stop_id: string;
  distance_km: number;            // >= 0
  travel_minutes: number;         // integer >= 0
  geometry: Coordinate[];         // at least 2 points
  source_id: string;              // must appear in Itinerary.tool_result_ids
}

interface ItineraryDay {
  day_number: number;             // >= 1, sequential from 1
  date?: string | null;
  stops: Stop[];                  // at least 1
  legs: Leg[];                    // must connect each adjacent pair of stops, in order
}

interface Itinerary {
  id: string;
  title: string;                  // 1..200 chars
  days: ItineraryDay[];           // at least 1
  tool_result_ids: string[];      // every stop and leg source_id must be listed here
  daily_driving_limit_minutes: number;   // > 0; default 480
  budget_inr?: number | null;     // > 0
  warnings: string[];
}
```

Validation rules enforced by the model: sequential day numbers, no duplicate stop ids, legs follow stop
order, every `source_id` is a known tool result, and each day's summed `travel_minutes` stays within
`daily_driving_limit_minutes`.

### 1.2 Trip requirements (input to planning)

Replaces the UI's `RouteRequest` and demo `TripBrief`.

```ts
type TravelMode = "road" | "train" | "flight";

interface Requirements {
  waypoints: string[];                 // 2+ place names, in order; a repeated first place means round trip
  mode: TravelMode | null;             // null = compare modes first
  days: number | null;                 // 1..30; null = let the planner choose
  travellers: number;                  // 1..20, default 2
  mileage_kmpl: number;                // 5..40, default 15
  fuel_price_inr: number;              // per litre, default 100
  drive_hours_per_day: number;         // 2..12, default 6
  budget_inr: number | null;
  round_trip: boolean;
  interests: StopType[];               // optional bias for places; default []
}
```

### 1.3 Trip extras (everything that does not fit the strict `Itinerary`)

```ts
interface CostLine { label: string; amount_inr: number; detail: string }

interface Hotel {
  id: string;                          // provider id, also used as a source_id
  name: string;
  latitude: number;
  longitude: number;
  stars: number | null;                // 1..5
  est_price_inr: number;               // per room per night
  price_is_guess: boolean;             // true until a provider supplies a real rate
}

interface PlaceNote { description: string; url: string }

interface ModeLeg { from: string; to: string; distance_km: number; minutes: number; cost_inr: number }

interface ModeOption {
  id: string;                          // "road", "train-3ac", "train-sl", "flight"
  mode: TravelMode;
  label: string;
  legs: ModeLeg[];
  total_minutes: number;
  total_cost_inr: number;              // whole trip: transport, hotels, food, local travel
  note: string;
}

interface TripExtras {
  mode: TravelMode | null;             // null on an options-only artifact
  route_label: string;                 // "Raipur → Varanasi"
  distance_km: number;
  travel_minutes: number;
  travel_days: number;
  days: number;
  nights: number;
  travellers: number;
  costs: CostLine[];                   // empty on an options-only artifact
  total_inr: number;
  per_person_inr: number;
  assumptions: string[];               // shown verbatim in the Costs tab
  hotels: Record<string, Hotel[]>;     // keyed by stay stop id; first entry is the pick
  places: Record<string, PlaceNote>;   // keyed by stop id
  options: ModeOption[];
  city_hotels: { city: string; hotels: Hotel[] }[];
}
```

### 1.4 Artifact

An artifact is one immutable plan version produced in a chat.

```ts
interface ArtifactValidation {
  status: "valid" | "invalid" | "not_checked";   // "not_checked" for options-only overviews
  problems: string[];
  checked_at: string | null;
}

interface Artifact {
  id: string;                          // art_...
  chat_id: string;
  kind: "trip" | "options";
  version: number;                     // 1, 2, ... within the chat's current trip lineage
  parent_id: string | null;
  title: string;
  requirements: Requirements;
  itinerary: Itinerary;
  validation: ArtifactValidation;
  extras: TripExtras;
  provenance: {
    planner_version: string;
    prompt_versions: Record<string, string>;
    models: Record<string, string>;    // role -> configured model name
    tool_result_count: number;
  };
  created_at: string;
}

interface ArtifactSummary {            // what a message embeds
  id: string;
  kind: "trip" | "options";
  title: string;
  version: number;
  mode: TravelMode | null;
  days: number;
  stops: number;
  total_inr: number | null;
  budget_inr: number | null;
  created_at: string;
}
```

### 1.5 Messages, runs and chats

```ts
interface Step { id: string; label: string; status: "running" | "done" | "failed" }

interface Message {
  id: string;                          // msg_...
  chat_id: string;
  role: "user" | "assistant";
  text: string;
  status: "complete" | "streaming" | "failed" | "cancelled";
  steps: Step[];                       // empty for user messages
  artifact: ArtifactSummary | null;
  expense_card: { total_inr: number; count: number } | null;
  guide_card: { city_id: string; name: string } | null;   // set when the reply is about a city guide
  run_id: string | null;               // set on assistant messages
  feedback: "up" | "down" | null;
  created_at: string;
}

interface Chat {
  id: string;                          // chat_...
  title: string;                       // "New chat" until the first message, then derived (max 42 chars)
  created_at: string;
  updated_at: string;
  message_count: number;
  state: {
    active_artifact_id: string | null;
    budget_inr: number | null;
    expense_total_inr: number;
    expense_count: number;
  };
}

type RunStatus = "queued" | "running" | "awaiting_input" | "completed" | "failed" | "cancelled";

interface Run {
  id: string;                          // run_...
  chat_id: string;
  status: RunStatus;
  started_at: string;
  finished_at: string | null;
  last_seq: number;                    // highest event sequence number so far
  pending_interrupt: Interrupt | null;
  error: Problem | null;
  usage: { llm_calls: number; input_tokens: number; output_tokens: number; tool_calls: number };
}
```

### 1.6 Expenses and preferences

```ts
type ExpenseCategory = "food" | "transport" | "stay" | "tickets" | "shopping" | "other";

interface Expense {
  id: string;                          // exp_...
  chat_id: string;
  amount_inr: number;                  // > 0
  category: ExpenseCategory;
  note: string;                        // max 60 chars
  day: number | null;                  // trip day, when known
  source: "chat" | "manual";
  created_at: string;
}

interface ExpenseSummary {
  total_inr: number;
  count: number;
  budget_inr: number | null;
  remaining_inr: number | null;        // negative when over budget
  by_category: Partial<Record<ExpenseCategory, number>>;
  by_day: { day: number | null; actual_inr: number; planned_inr: number | null }[];
}

interface Preferences {
  travellers: number;
  mileage_kmpl: number;
  fuel_price_inr: number;
  drive_hours_per_day: number;
  hotel_budget_inr: number | null;     // per room per night
  home_city: string | null;
}
```

### 1.7 City guide

A guide is shared per city (not per user) and cached. Citations are first-class: every item points to
entries in `citations`. See [city-guide.md](city-guide.md) for how it is built and reviewed.

```ts
interface GuideCitation {
  id: string;                          // "c1", "c2", ... unique within the guide
  title: string;
  url: string;
  publisher: "wikipedia" | "wikivoyage" | "wikidata" | "gi_registry" | "curated" | "provider" | "web";
  license: string | null;              // for example "CC BY-SA 4.0"
  retrieved_at: string;
}

interface GuideItem {
  name: string;
  why: string;                         // short, in our own words
  area: string | null;                 // for places: neighbourhood or lane
  place_id: string | null;             // provider id for shops and restaurants
  coordinate: Coordinate | null;
  refs: string[];                      // citation ids; at least one
  rating: { value: number; count: number; source: string; as_of: string } | null;
  verified: boolean;                   // false until a provider or reviewer confirms current details
  last_checked_at: string | null;
}

interface GuideEvent {
  name: string;
  when: string;                        // human text, for example "Kartik Purnima, usually November"
  recurrence: "daily" | "annual_fixed" | "annual_lunar" | "one_off";
  date_start: string | null;           // set only when a calendar or provider supplied it
  date_end: string | null;
  in_trip_dates: boolean | null;       // null when no trip dates were given or the date is unknown
  note: string;
  refs: string[];
  verified: boolean;
}

interface CityGuide {
  id: string;                          // city id, for example "varanasi"
  city: string;
  region: string;                      // "Uttar Pradesh, India"
  aliases: string[];                   // ["varanasi", "banaras", "benares", "kashi"]
  status: "ready" | "limited" | "generating";
  summary: string;
  famous_for: {
    textiles: GuideItem[];
    food: GuideItem[];
    architecture: GuideItem[];
    jewellery_and_crafts: GuideItem[];
  };
  history_and_faith: GuideItem[];
  eat: GuideItem[];
  shop: GuideItem[];
  events: GuideEvent[];
  tips: string[];
  citations: GuideCitation[];
  review: { status: "reviewed" | "unreviewed"; reviewer: string | null; reviewed_at: string | null };
  generated_at: string;
  expires_at: string;
}
```

Rules enforced when a guide is stored: every item and event has at least one valid `refs` entry; shops and
restaurants carry a `place_id` or a curated entry; event dates are present only when a tool supplied them.
A section with no valid items is returned as an empty array, never padded.

## 2. Endpoints

### 2.1 Platform

#### `GET /healthz` (exists, public)

`200`
```json
{ "status": "ok" }
```

#### `GET /readyz` (exists, public)

`200` when the database answers, otherwise `503` with `"status": "unavailable"`. Redis is added to `checks`
when the API starts using it.
```json
{ "status": "ok", "checks": { "database": "ok" } }
```

### 2.2 Identity

#### `POST /v1/auth/guest` (P1, public)

Request body: none. `201`
```json
{
  "access_token": "eyJhbGciOi...",
  "token_type": "Bearer",
  "expires_in": 2592000,
  "user": { "id": "usr_9f2c", "kind": "guest", "name": "Guest", "email": null, "created_at": "2026-12-05T09:30:00Z" }
}
```
Guest tokens last 30 days. Calling the endpoint again with a still-valid guest token in the
`Authorization` header re-issues a fresh token for the **same** guest (`200`), so the UI refreshes it on
each visit without losing chats. Rate limited per IP. Guest rows are deleted after 30 days of inactivity.

#### `GET /v1/me` (P1)

`200`
```json
{ "id": "usr_41ab", "kind": "member", "name": "Asha Rao", "email": "asha@example.com", "created_at": "2026-11-20T08:01:00Z" }
```

#### `PATCH /v1/me` (P1)

```json
{ "name": "Asha R." }
```
`200` returns the updated user. Email changes go through the identity provider.

#### `POST /v1/me/claim-guest` (P1)

Moves chats, artifacts and expenses from a guest to the signed-in user. Idempotent.
```json
{ "guest_token": "eyJhbGciOi..." }
```
`200`
```json
{ "moved_chats": 3, "moved_expenses": 5 }
```
Errors: `401 invalid_guest_token`, `409 already_claimed`.

#### `DELETE /v1/me` (P1)

`204` with no body. Deletes the user, chats, messages, artifacts, expenses, preferences, feedback and
LangGraph checkpoints. Completes within 60 seconds; a deletion record (id and time only) is kept.

#### `GET /v1/me/preferences` and `PUT /v1/me/preferences` (P2)

`PUT` body is a full `Preferences`. `travellers`, `mileage_kmpl`, `fuel_price_inr` and `drive_hours_per_day` seed
every new trip (a message that states them still wins); `hotel_budget_inr` and `home_city` are stored for later use
and do not affect plans yet:
```json
{ "travellers": 2, "mileage_kmpl": 15, "fuel_price_inr": 100, "drive_hours_per_day": 6, "hotel_budget_inr": null, "home_city": "Raipur" }
```
`200` returns the stored object. Both return defaults when nothing is stored.

### 2.3 Chats

#### `POST /v1/chats` (P1)

Body optional: `{ "title": "Goa in monsoon" }`. `201` returns a `Chat`:
```json
{
  "id": "chat_7d1e",
  "title": "New chat",
  "created_at": "2026-12-05T09:31:00Z",
  "updated_at": "2026-12-05T09:31:00Z",
  "message_count": 0,
  "state": { "active_artifact_id": null, "budget_inr": null, "expense_total_inr": 0, "expense_count": 0 }
}
```

#### `GET /v1/chats` (P1)

Query: `q` (title search), `limit` (default 30), `cursor`. `200`
```json
{
  "items": [
    {
      "id": "chat_7d1e",
      "title": "Plan a trip from Raipur to Varanasi by road for…",
      "created_at": "2026-12-05T09:31:00Z",
      "updated_at": "2026-12-05T09:40:12Z",
      "message_count": 4,
      "state": { "active_artifact_id": "art_c3a1", "budget_inr": 27713, "expense_total_inr": 450, "expense_count": 1 }
    }
  ],
  "next_cursor": null
}
```
Chats with no messages and no expenses are never returned.

#### `GET /v1/chats/{chat_id}` (P1)

`200` returns one `Chat`. Errors: `404 chat_not_found` (also returned for another user's chat).

#### `PATCH /v1/chats/{chat_id}` (P1)

```json
{ "title": "Varanasi week" }
```
`200` returns the `Chat`. Title is trimmed and limited to 80 characters.

#### `DELETE /v1/chats/{chat_id}` (P1)

`204`. Cancels any active run, then deletes the chat with its messages, artifacts, expenses and checkpoints.

### 2.4 Messages and runs

#### `GET /v1/chats/{chat_id}/messages` (P1)

Query: `limit` (default 50), `before` (cursor for older messages). Items are returned oldest to newest.
`200`
```json
{
  "items": [
    {
      "id": "msg_01", "chat_id": "chat_7d1e", "role": "user",
      "text": "Plan a trip from Raipur to Varanasi by road for 7 days",
      "status": "complete", "steps": [], "artifact": null, "expense_card": null, "guide_card": null,
      "run_id": null, "feedback": null, "created_at": "2026-12-05T09:31:05Z"
    },
    {
      "id": "msg_02", "chat_id": "chat_7d1e", "role": "assistant",
      "text": "Raipur → Varanasi by road, 7 days for 2 travellers.\nDistance: 638 km, about 10 h 43 min of driving…",
      "status": "complete",
      "steps": [
        { "id": "geocode", "label": "Finding the places on the map", "status": "done" },
        { "id": "route", "label": "Calculating road distances and drive times", "status": "done" }
      ],
      "artifact": {
        "id": "art_c3a1", "kind": "trip", "title": "Raipur → Varanasi by road · 7 days",
        "version": 1, "mode": "road", "days": 7, "stops": 30, "total_inr": 27713,
        "budget_inr": 27713, "created_at": "2026-12-05T09:31:40Z"
      },
      "expense_card": null, "guide_card": null, "run_id": "run_55e0", "feedback": null,
      "created_at": "2026-12-05T09:31:06Z"
    }
  ],
  "prev_cursor": null
}
```

#### `POST /v1/chats/{chat_id}/messages` (P2)

Sends a user message and starts a run. Headers: `Idempotency-Key` (recommended).

Request
```json
{
  "text": "Plan a trip from Raipur to Varanasi by road for 7 days and also include must visit stops in between",
  "client_message_id": "7a5e4c1e-9d6b-4b1d-9a77-0a3f6c7e2d11",
  "action": null
}
```

`action` is for buttons that should not depend on text parsing. When present, `text` is still
required (it is shown in the thread) but the planner uses the structured value.

```ts
type Action =
  | { type: "select_mode"; mode: TravelMode; options_artifact_id: string }
  | { type: "set_preferences"; travellers?: number; mileage_kmpl?: number;
      fuel_price_inr?: number; drive_hours_per_day?: number; budget_inr?: number }
  | null;
```

Example for the Options tab button:
```json
{ "text": "go by train", "client_message_id": "…", "action": { "type": "select_mode", "mode": "train", "options_artifact_id": "art_81aa" } }
```

Response `202`
```json
{
  "run_id": "run_55e0",
  "user_message": { "id": "msg_01", "role": "user", "text": "Plan a trip from Raipur to Varanasi by road…", "status": "complete", "steps": [], "artifact": null, "expense_card": null, "guide_card": null, "run_id": null, "feedback": null, "chat_id": "chat_7d1e", "created_at": "2026-12-05T09:31:05Z" },
  "assistant_message_id": "msg_02",
  "events_url": "/v1/chats/chat_7d1e/runs/run_55e0/events"
}
```
Errors: `409 run_in_progress` (one active run per chat), `413 message_too_long`, `422 invalid_request`,
`429 rate_limited`, `402 budget_exhausted` (monthly or per-run planning limit reached).

#### `GET /v1/chats/{chat_id}/runs/{run_id}/events` (P2)

Server-Sent Events. Headers: `Accept: text/event-stream`, optional `Last-Event-ID: <seq>` to resume.
The server replays stored events after that sequence, then streams live. A `: keep-alive` comment is
sent every 15 seconds. The stream ends after `run.completed`, or stays open while a run is
`awaiting_input` (the client may close it and reopen after resuming).

Wire format:
```
id: 17
event: step
data: {"id":"nights","label":"Choosing overnight stops with sights and hotels","status":"running"}

```
Event types are in [section 3](#3-sse-event-catalogue). The browser's native `EventSource` cannot send
an `Authorization` header, so the UI uses `fetch` streaming with a reader (or a short-lived
`?stream_token=` issued by `POST .../runs/{run_id}/stream-token`).

#### `GET /v1/chats/{chat_id}/runs/{run_id}` (P2)

`200` returns a `Run`:
```json
{
  "id": "run_55e0", "chat_id": "chat_7d1e", "status": "awaiting_input",
  "started_at": "2026-12-05T09:31:06Z", "finished_at": null, "last_seq": 22,
  "pending_interrupt": {
    "id": "int_91", "type": "options",
    "payload": { "title": "Choose how to travel", "groups": [] }
  },
  "error": null,
  "usage": { "llm_calls": 2, "input_tokens": 3120, "output_tokens": 410, "tool_calls": 31 }
}
```

#### `POST /v1/chats/{chat_id}/runs/{run_id}/cancel` (P2)

No body. `202` with the `Run` (status `cancelled` once the graph stops). Idempotent.

#### `POST /v1/chats/{chat_id}/runs/{run_id}/stream-token` (P2, not implemented)

Only needed if the UI uses `EventSource`. The P2 UI streams with `fetch` and the bearer header instead, so this
endpoint is deferred. No body. `200`
```json
{ "stream_token": "st_2c9f...", "expires_in": 60 }
```
The token is single-use, scoped to this run, and passed as `?stream_token=` on the events URL. It is never
accepted by any other endpoint.

#### `POST /v1/chats/{chat_id}/runs/{run_id}/resume` (P3)

Answers the pending interrupt. The body's `type` must match `pending_interrupt.type`.

Clarification answers:
```json
{ "interrupt_id": "int_90", "type": "clarify", "answers": { "days": 7, "travellers": 4, "mode": "road" } }
```
Option selection:
```json
{ "interrupt_id": "int_91", "type": "options", "selected_option_ids": ["opt_rewa_fort", "opt_orchha_mahal"] }
```
Approval:
```json
{ "interrupt_id": "int_92", "type": "approval", "approved": true, "comment": null }
```
`202` returns the `Run` (status `running`). The client reopens the event stream with the last seen id.
Errors: `409 interrupt_mismatch`, `409 interrupt_expired`, `422 invalid_answers`.

#### `POST /v1/messages/{message_id}/feedback` (P5)

```json
{ "rating": "down", "reason": "wrong_stop", "comment": "Fort is closed on Mondays" }
```
`204`. `rating` is `up` or `down`; `reason` is optional (`wrong_stop`, `bad_cost`, `bad_route`, `other`).

### 2.5 Artifacts

#### `GET /v1/artifacts/{artifact_id}` (P2)

`200` returns an `Artifact` (section 1.4). Large because of leg geometry (about 80 KB for a week-long
trip); responses are gzip-compressed and cacheable (`ETag`, immutable per id). Abbreviated example:

```json
{
  "id": "art_c3a1", "chat_id": "chat_7d1e", "kind": "trip", "version": 1, "parent_id": null,
  "title": "Raipur → Varanasi by road · 7 days",
  "requirements": {
    "waypoints": ["Raipur", "Varanasi"], "mode": "road", "days": 7, "travellers": 2,
    "mileage_kmpl": 15, "fuel_price_inr": 100, "drive_hours_per_day": 6,
    "budget_inr": null, "round_trip": false, "interests": []
  },
  "itinerary": {
    "id": "route-m1x9", "title": "Raipur → Varanasi by road · 7 days",
    "days": [
      {
        "day_number": 1,
        "stops": [
          { "id": "origin", "name": "Start: Raipur", "kind": "origin",
            "coordinate": { "latitude": 21.2379, "longitude": 81.6337 }, "source_id": "nominatim:node123" },
          { "id": "wiki-5521", "name": "Dhumnath Temple", "kind": "temple",
            "coordinate": { "latitude": 22.85, "longitude": 82.45 }, "source_id": "wikipedia:5521" },
          { "id": "stay-1", "name": "gupta hotel", "kind": "stay",
            "coordinate": { "latitude": 22.9, "longitude": 82.1 }, "source_id": "nominatim:node987",
            "estimated_cost_inr": 2000, "cost_verified": false }
        ],
        "legs": [
          { "from_stop_id": "origin", "to_stop_id": "wiki-5521", "distance_km": 221.9, "travel_minutes": 209,
            "geometry": [ { "latitude": 21.2379, "longitude": 81.6337 }, { "latitude": 22.85, "longitude": 82.45 } ],
            "source_id": "osrm:route" },
          { "from_stop_id": "wiki-5521", "to_stop_id": "stay-1", "distance_km": 109.6, "travel_minutes": 99,
            "geometry": [ { "latitude": 22.85, "longitude": 82.45 }, { "latitude": 22.9, "longitude": 82.1 } ],
            "source_id": "osrm:route" }
        ]
      }
    ],
    "tool_result_ids": ["nominatim:node123", "nominatim:node987", "wikipedia:5521", "osrm:route"],
    "daily_driving_limit_minutes": 600,
    "budget_inr": 27713,
    "warnings": ["Costs and hotel prices are estimates, not live quotes."]
  },
  "validation": { "status": "valid", "problems": [], "checked_at": "2026-12-05T09:31:40Z" },
  "extras": {
    "mode": "road", "route_label": "Raipur → Varanasi", "distance_km": 638, "travel_minutes": 643,
    "travel_days": 2, "days": 7, "nights": 6, "travellers": 2,
    "costs": [
      { "label": "Fuel", "amount_inr": 4739, "detail": "711 km ÷ 15 km/l × ₹100/l" },
      { "label": "Tolls (estimate)", "amount_inr": 1174, "detail": "652 km of inter-city driving × ₹1.8/km" },
      { "label": "Hotels (estimate)", "amount_inr": 12000, "detail": "6 nights × 1 room" },
      { "label": "Food (estimate)", "amount_inr": 9800, "detail": "7 days × 2 × ₹700" }
    ],
    "total_inr": 27713, "per_person_inr": 13857,
    "assumptions": ["Distances come from road routing; drive times are increased by 20% for traffic and breaks."],
    "hotels": {
      "stay-1": [ { "id": "nominatim:node987", "name": "gupta hotel", "latitude": 22.9, "longitude": 82.1,
                    "stars": null, "est_price_inr": 2000, "price_is_guess": true } ]
    },
    "places": { "wiki-5521": { "description": "Hindu temple in Chhattisgarh, India", "url": "https://en.wikipedia.org/?curid=5521" } },
    "options": [],
    "city_hotels": []
  },
  "provenance": { "planner_version": "2026.12.0", "prompt_versions": { "parse_request": "v1", "narrate": "v1" },
                  "models": { "fast": "configured-fast-model", "planner": "configured-planner-model" }, "tool_result_count": 41 },
  "created_at": "2026-12-05T09:31:40Z"
}
```
Errors: `404 artifact_not_found`.

#### `GET /v1/chats/{chat_id}/artifacts` (P2)

Query: `limit`, `cursor`. `200` returns `{ "items": ArtifactSummary[], "next_cursor": null }`, newest first.

#### `PATCH /v1/artifacts/{artifact_id}` (P4)

Applies manual edits, re-routes the affected days, re-prices, re-validates, and stores a **new
version**; the original stays unchanged. `base_version` guards against editing a stale version.

```json
{
  "base_version": 1,
  "operations": [
    { "op": "remove_stop", "stop_id": "wiki-5521" },
    { "op": "move_stop", "stop_id": "wiki-8810", "to_day": 3, "position": 1 },
    { "op": "add_place", "day": 4, "source_id": "wikipedia:30211" },
    { "op": "swap_hotel", "stop_id": "stay-2", "hotel_id": "nominatim:node654" },
    { "op": "set_days", "days": 6 }
  ]
}
```
`200`
```json
{ "artifact": { "id": "art_d77f", "version": 2, "parent_id": "art_c3a1", "…": "full Artifact" },
  "changes": [ { "op": "remove_stop", "applied": true }, { "op": "move_stop", "applied": true } ],
  "warnings": ["Day 3 now has 7 h of driving."] }
```
Errors: `409 stale_version`, `422 invalid_operation` (with `errors[]` per operation),
`422 itinerary_invalid` (domain rule failed; no version stored).

#### `POST /v1/itineraries/validate` (exists)

Request body is an `Itinerary`.

`200`
```json
{ "valid": true, "itinerary_id": "route-m1x9" }
```
`422` `application/problem+json` when any rule fails:
```json
{ "type": "about:blank", "title": "Invalid Request", "status": 422,
  "detail": "The request does not match the required schema.", "request_id": "5b0f2e0e-0b6f-4a3d-8f2b-0c9d6c1e5a77" }
```
P1 extends this response with `code` and `errors[]` (see section 4) so the UI can show which rule failed.

#### `GET /v1/artifacts/{artifact_id}/export?format=pdf` (P6)

`200` with `Content-Type: application/pdf` and `Content-Disposition: attachment; filename="trip.pdf"`.

### 2.6 Expenses

#### `GET /v1/chats/{chat_id}/expenses` (P1)

`200`
```json
{
  "items": [
    { "id": "exp_a1", "chat_id": "chat_7d1e", "amount_inr": 450, "category": "food",
      "note": "Lunch at LMB", "day": 1, "source": "chat", "created_at": "2026-12-06T07:12:00Z" }
  ],
  "summary": {
    "total_inr": 450, "count": 1, "budget_inr": 27713, "remaining_inr": 27263,
    "by_category": { "food": 450 },
    "by_day": [ { "day": 1, "actual_inr": 450, "planned_inr": 3950 } ]
  }
}
```
Not paginated (a trip has tens of rows); capped at 1,000.

#### `POST /v1/chats/{chat_id}/expenses` (P1)

Headers: `Idempotency-Key`. Request
```json
{
  "items": [
    { "amount_inr": 200, "category": "transport", "note": "Auto", "day": 2 },
    { "amount_inr": 150, "note": "Chai", "day": 2 }
  ]
}
```
`category` is optional; the server classifies from the note when absent (rules first, LLM fallback later).
A repeat of the same `Idempotency-Key` and body returns the original response with an `Idempotent-Replay: true`
header; the same key with a different body is `409 idempotency_conflict`. A chat holds at most 1,000 expenses
(configurable); going over is a `422`. Items created together keep the order they were sent in.
`201`
```json
{ "items": [ { "id": "exp_a2", "chat_id": "chat_7d1e", "amount_inr": 200, "category": "transport",
               "note": "Auto", "day": 2, "source": "manual", "created_at": "2026-12-06T08:00:00Z" },
             { "id": "exp_a3", "chat_id": "chat_7d1e", "amount_inr": 150, "category": "food",
               "note": "Chai", "day": 2, "source": "manual", "created_at": "2026-12-06T08:00:00Z" } ],
  "summary": { "total_inr": 800, "count": 3, "budget_inr": 27713, "remaining_inr": 26913,
               "by_category": { "food": 600, "transport": 200 }, "by_day": [] } }
```
Errors: `422 invalid_request` (amount must be greater than 0 and at most 10,000,000).

#### `PATCH /v1/chats/{chat_id}/expenses/{expense_id}` (P4)

Any subset of `amount_inr`, `category`, `note`, `day`. `200` returns `{ item, summary }`.

#### `DELETE /v1/chats/{chat_id}/expenses/{expense_id}` (P1)

`200` returns the fresh summary so the tab updates without a second call:
```json
{ "summary": { "total_inr": 650, "count": 2, "budget_inr": 27713, "remaining_inr": 27063, "by_category": {}, "by_day": [] } }
```
Errors: `404 expense_not_found`.

### 2.7 Reference data

#### `GET /v1/geo/places?q=Varan&limit=5` (P6)

`200`
```json
{ "items": [ { "id": "nominatim:relation1", "name": "Varanasi", "region": "Uttar Pradesh, India",
               "latitude": 25.3176, "longitude": 82.9739 } ] }
```

### 2.8 City guides

#### `GET /v1/cities` (P4)

Search the cities that have a guide. Query: `q` (matches names and aliases), `limit` (default 10).
`200`
```json
{
  "items": [
    { "id": "varanasi", "name": "Varanasi", "region": "Uttar Pradesh, India",
      "aliases": ["banaras", "benares", "kashi"], "guide_status": "ready", "review_status": "reviewed" }
  ]
}
```
`guide_status` is `ready`, `limited` or `none` (a limited guide can be generated on request).

#### `GET /v1/cities/{city_id}/guide` (P4)

Query: `start` and `end` (trip dates, optional, used only for the events section), `lang` (default `en`).
`200` returns a `CityGuide`. Abbreviated example:

```json
{
  "id": "varanasi", "city": "Varanasi", "region": "Uttar Pradesh, India",
  "aliases": ["varanasi", "banaras", "benares", "kashi"], "status": "ready",
  "summary": "Varanasi, also called Kashi or Banaras, is one of India's most sacred cities…",
  "famous_for": {
    "textiles": [
      { "name": "Banarasi silk sarees and brocade",
        "why": "Fine silk woven with gold or silver zari thread. Genuine pieces carry Geographical Indication protection.",
        "area": null, "place_id": null, "coordinate": null, "refs": ["c2", "c8"],
        "rating": null, "verified": false, "last_checked_at": null }
    ],
    "food": [], "architecture": [], "jewellery_and_crafts": []
  },
  "history_and_faith": [
    { "name": "A city sacred to Hindus",
      "why": "Kashi is celebrated in Puranic literature. The Kashi Khanda, traditionally associated with the Skanda Purana, praises the city.",
      "area": null, "place_id": null, "coordinate": null, "refs": ["c6"],
      "rating": null, "verified": false, "last_checked_at": null }
  ],
  "eat": [
    { "name": "Kashi Chat Bhandar", "why": "A long-running chaat shop, known for tamatar chaat.",
      "area": "Godowlia", "place_id": "provider:place:abc123",
      "coordinate": { "latitude": 25.3095, "longitude": 83.0104 }, "refs": ["c15"],
      "rating": { "value": 4.4, "count": 8200, "source": "places-provider", "as_of": "2026-12-01" },
      "verified": true, "last_checked_at": "2026-12-01T06:00:00Z" }
  ],
  "shop": [],
  "events": [
    { "name": "Dev Deepawali", "when": "Kartik Purnima, usually November", "recurrence": "annual_lunar",
      "date_start": "2026-11-24", "date_end": "2026-11-24", "in_trip_dates": false,
      "note": "The ghats are lit with thousands of lamps. The date follows the lunar calendar.",
      "refs": ["c13"], "verified": true }
  ],
  "tips": ["Look for a silk mark or GI tag and buy from established showrooms."],
  "citations": [
    { "id": "c2", "title": "Banarasi sari (Wikipedia)", "url": "https://en.wikipedia.org/wiki/Banarasi_sari",
      "publisher": "wikipedia", "license": "CC BY-SA 4.0", "retrieved_at": "2026-11-20T00:00:00Z" }
  ],
  "review": { "status": "reviewed", "reviewer": "city-reviewer-01", "reviewed_at": "2026-11-28T10:00:00Z" },
  "generated_at": "2026-12-01T06:00:00Z", "expires_at": "2026-12-31T06:00:00Z"
}
```
The example values for ratings and dates illustrate the shape only. Real values always come from a provider
or calendar tool.

`202` for a city without a prepared guide while one is generated:
```json
{ "status": "generating", "retry_after_seconds": 5 }
```
Errors: `404 city_not_found`.

#### `GET /v1/chats/{chat_id}/guides` (P4)

The guides relevant to the chat's active trip, one entry per city on the route, in route order.
`200`
```json
{
  "items": [
    { "city_id": "varanasi", "city": "Varanasi", "status": "ready", "review_status": "reviewed" },
    { "city_id": "jaipur", "city": "Jaipur", "status": "limited", "review_status": "unreviewed" }
  ]
}
```
The UI uses this to decide whether to show the Guide tab and which cities to list.

#### `POST /v1/cities/{city_id}/guide/feedback` (built)

Report a problem with a guide item. Limited per user per day (`RATE_LIMIT_GUIDE_REPORTS_PER_DAY`).
```json
{ "item_name": "Blue Lassi", "issue": "closed", "comment": "Shop has shut down", "citation_id": null }
```
`issue` is `wrong`, `closed`, `offensive`, `outdated` or `other`. `204`. Errors: `404 city_not_found`, `422`, `429`.
Reports are stored in `guide_reports` (kept, with the reporter unlinked, if the account is deleted). Reviewers list open
reports with `python -m pathik.guide_pipeline reports` and close them with `resolve`; taking an item down is a
republish or `unpublish` of the guide.

## 3. SSE event catalogue

**Implemented:** `run.started`, `step`, `text.delta`, `artifact`, `warning`, `error`, `run.completed`,
`interrupt.clarify`, `expense.logged` and `guide`. A paused run ends with `run.completed` whose status is
`awaiting_input`, and `POST .../resume` continues the same run (new events keep counting up, so reopen the stream
with the last event id). `expense.logged` carries `show: true` when the user asked to see their expenses. The
`interrupt.options` and `interrupt.approval` events are not built. A `step` is sent as `running` when it starts and
as `done` when the next one starts (or the run ends); `text.delta`
carries one line of the reply at a time. `warning` with `code: "planning_failed"` carries a user-facing reason such
as an unknown place (the run still completes, with that reason as the reply). The interrupt, `expense.logged` and
`guide` events arrive in P3 and P4. Events are stored in `run_events`, so any event can be replayed with
`Last-Event-ID`. A run whose process died is closed by the recovery sweeper with an `error` event
(`run_interrupted`) followed by `run.completed` with status `failed`.

Each event's `data` is a JSON object. `id` is a per-run integer sequence that increases by one.

| Event | When | Payload |
| --- | --- | --- |
| `run.started` | First event | `{ "run_id", "assistant_message_id" }` |
| `step` | A pipeline step starts or ends | `{ "id", "label", "status": "running" \| "done" \| "failed" }` |
| `text.delta` | A chunk of the assistant's reply | `{ "message_id", "delta" }` |
| `artifact` | A trip or options artifact is ready | `{ "artifact": ArtifactSummary }`; the UI fetches the full artifact |
| `interrupt.clarify` | Required details are missing (max 2 rounds) | See below |
| `interrupt.options` | The user must choose (travel mode, suggested stops) | See below |
| `interrupt.approval` | The plan needs approval before saving | `{ "interrupt_id", "artifact_id" }` |
| `expense.logged` | Expenses were added, removed or restored | `{ "expense_ids": string[], "summary": ExpenseSummary }` |
| `guide` | The reply is about a city guide (a guide question, or a guide became ready) | `{ "city_id", "name", "status": "ready" \| "limited" \| "generating" }`; the UI shows a guide card and fetches the guide |
| `warning` | A provider failed or data is partial | `{ "code", "message" }` |
| `error` | The run failed | `{ "problem": Problem }` |
| `run.completed` | Last event | `{ "status": "completed" \| "failed" \| "cancelled" \| "awaiting_input", "message_id" }` |

Step ids used by the UI today, in order: `parse_request`, `geocode`, `route`, `compare`, `nights`,
`hotels`, `places`, `legs`, `validate`.

`interrupt.clarify`
```json
{
  "interrupt_id": "int_90",
  "round": 1,
  "title": "A few details to plan this trip",
  "questions": [
    { "id": "days", "label": "How many days?", "kind": "number", "required": true, "default": 7 },
    { "id": "mode", "label": "How would you like to travel?", "kind": "choice", "required": true,
      "options": [ { "value": "road", "label": "Road (own car)" }, { "value": "train", "label": "Train" },
                   { "value": "flight", "label": "Flight" } ] },
    { "id": "travellers", "label": "How many travellers?", "kind": "number", "required": false, "default": 2 }
  ]
}
```
`kind` is one of `text`, `number`, `choice`, `multi_choice`, `boolean`, `date_range`.

`interrupt.options`
```json
{
  "interrupt_id": "int_91",
  "title": "Stops along the way",
  "min_select": 0,
  "max_select": 4,
  "groups": [
    { "id": "route_sights", "title": "Worth a detour on day 2", "options": [
      { "id": "opt_rihand", "label": "Rihand Dam", "detail": "Reservoir, 12 min detour",
        "detour_minutes": 12, "cost_inr": null, "verified": true, "source_id": "wikipedia:7712" } ] }
  ]
}
```
`verified: false` marks anything the tools could not confirm (event dates, opening hours), so the UI
labels it as unverified. Nothing unverified is presented as fact.

## 4. Errors

All errors are `application/problem+json`. The existing fields stay; `code` and `errors` are added in P1.

```ts
interface Problem {
  type: string;                 // "about:blank" or a documentation URL
  title: string;
  status: number;
  detail: string;
  request_id: string;           // same value as the x-request-id response header
  code: string;                 // stable machine-readable code (table below)
  errors?: { field: string; message: string; rule?: string }[];
  retry_after_seconds?: number; // on 429 and 503
}
```

Example, an itinerary that breaks a domain rule:
```json
{
  "type": "about:blank", "title": "Invalid Request", "status": 422,
  "detail": "The request does not match the required schema.",
  "request_id": "5b0f2e0e-0b6f-4a3d-8f2b-0c9d6c1e5a77",
  "code": "itinerary_invalid",
  "errors": [ { "field": "days[1]", "message": "day 2 exceeds the daily driving limit (640 > 600 minutes)", "rule": "daily_driving_limit" } ]
}
```

| `code` | Status | Meaning |
| --- | --- | --- |
| `unauthenticated` | 401 | Missing or invalid token |
| `forbidden` | 403 | Valid token, not allowed |
| `chat_not_found`, `artifact_not_found`, `expense_not_found`, `run_not_found`, `city_not_found` | 404 | Missing, or owned by someone else |
| `run_in_progress` | 409 | The chat already has an active run |
| `stale_version` | 409 | `base_version` is not the latest |
| `interrupt_mismatch`, `interrupt_expired` | 409 | Resume does not match the pending interrupt |
| `already_claimed` | 409 | Guest data was already moved |
| `message_too_long`, `payload_too_large` | 413 | Over the size limits |
| `invalid_request`, `invalid_answers`, `invalid_operation`, `itinerary_invalid` | 422 | Schema or domain validation failed |
| `budget_exhausted` | 402 | Per-run or monthly planning limit reached; the reply tells the user what was completed |
| `rate_limited` | 429 | Too many requests: `Retry-After` and `retry_after_seconds` say when to try again, and `RateLimit-Limit`, `RateLimit-Remaining`, `RateLimit-Reset` describe the budget that applied |
| `idempotency_conflict` | 409 | An `Idempotency-Key` was reused with a different request body |
| `method_not_allowed`, `not_found` | 405, 404 | Unknown method or route |
| `provider_unavailable` | 503 | A required provider is down and no fallback exists (most failures degrade to a `warning` instead) |
| `internal_error` | 500 | Unexpected; the `request_id` links to logs and traces |

## Appendix A: UI field mapping

The prototype UI uses `camelCase` for plan extras. When it moves to generated API types
(see [build-plan.md](build-plan.md#ui-migration-checklist)), rename as follows.

| Prototype UI (`TripExtras`) | API |
| --- | --- |
| `routeLabel` | `route_label` |
| `distanceKm` | `distance_km` |
| `travelMinutes` | `travel_minutes` |
| `travelDays` | `travel_days` |
| `totalInr` | `total_inr` |
| `perPersonInr` | `per_person_inr` |
| `cityHotels` | `city_hotels` |
| `CostLine.amountInr` | `amount_inr` |
| `Hotel.estPriceInr` | `est_price_inr` |
| `Hotel.priceIsGuess` | `price_is_guess` |
| `ModeOption.totalMinutes` / `totalCostInr` | `total_minutes` / `total_cost_inr` |
| `ModeLeg.distanceKm` / `costInr` | `distance_km` / `cost_inr` |
| `RouteRequest.mileageKmpl` / `fuelPriceInr` / `driveHoursPerDay` / `budgetInr` / `roundTrip` | `mileage_kmpl` / `fuel_price_inr` / `drive_hours_per_day` / `budget_inr` / `round_trip` |
| `Expense.amount` / `createdAt` | `amount_inr` / `created_at` |
| `ValidationResult.state` (`valid`, `invalid`, `unreachable`) | `validation.status` (`valid`, `invalid`, `not_checked`); the UI's "unreachable" is a client-side network state |
| `ChatRecord.updatedAt` / `createdAt` | `updated_at` / `created_at` |
| `ChatMessage.expenseCard.total` | `expense_card.total_inr` |
| `ChatMessage.guideCard.id` / `.name` | `guide_card.city_id` / `.name` |
| Prototype `CityGuide.sources[]` (`{ title, url }`) | `citations[]` (`{ id, title, url, publisher, license, retrieved_at }`) |
| Prototype `GuideItem.refs: number[]` (1-based index into `sources`) | `refs: string[]` (citation ids such as `"c2"`) |
| Prototype `GuideEvent.when` only | `when` plus `recurrence`, `date_start`, `date_end`, `in_trip_dates`, `verified` |
| Prototype guide has no `review`, `status`, `region` | `review`, `status`, `region`, `generated_at`, `expires_at` are added by the backend |

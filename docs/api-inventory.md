# API inventory

Every API the UI needs, grouped by area. Request and response bodies are in
[api-contracts.md](api-contracts.md). Phases are defined in [build-plan.md](build-plan.md).

All paths are under `/v1` except the ops endpoints. All `/v1` endpoints require a bearer token
unless marked **public**.

**Implemented so far (P1 and P2, in `apps/api`):** `GET /healthz`, `GET /readyz`, `POST /v1/auth/guest`,
`GET`/`PATCH`/`DELETE /v1/me`, `POST /v1/me/claim-guest`, `GET`/`PUT /v1/me/preferences`, `POST`/`GET /v1/chats`,
`GET`/`PATCH`/`DELETE /v1/chats/{id}`, `GET`/`POST /v1/chats/{id}/messages`,
`GET /v1/chats/{id}/runs/{run_id}`, `POST .../cancel`, `POST .../resume`, `GET .../events` (SSE),
`GET /v1/chats/{id}/artifacts`, `GET`/`PATCH /v1/artifacts/{id}`,
`GET /v1/cities`, `GET /v1/cities/{id}/guide`, `GET /v1/chats/{id}/guides`,
`GET`/`POST /v1/chats/{id}/expenses`, `PATCH`/`DELETE /v1/chats/{id}/expenses/{expense_id}` and
`POST /v1/itineraries/validate`. Rows below still show their original phase; everything not listed here is
not built yet.

## 1. Endpoints

### Platform

| Method and path | Purpose | Used by | Status |
| --- | --- | --- | --- |
| `GET /healthz` | Liveness probe | Header "API online / offline" pill (polls every 15 s) | Exists |
| `GET /readyz` | Readiness: database and Redis reachable | Deploy health check, ops | P1 |
| `GET /metrics` | Prometheus metrics (internal network only) | Ops | P5 |

### Identity and account

| Method and path | Purpose | Used by | Status |
| --- | --- | --- | --- |
| `POST /v1/auth/guest` (**public**) | Issue an anonymous token so guests can chat and save | First load, "Guest" state | P1 |
| `GET /v1/me` | Current user (name, email, kind: `guest` or `member`) | Sidebar footer | P1 |
| `PATCH /v1/me` | Update display name | Profile | P1 |
| `POST /v1/me/claim-guest` | Move a guest's chats into the signed-in account | Sign-in from guest | P1 |
| `DELETE /v1/me` | Delete the account and all data | Privacy, `claude.md` requirement | P1 |
| `GET /v1/me/preferences` | Defaults: travellers, mileage, fuel price, drive hours | Planner defaults | P2 |
| `PUT /v1/me/preferences` | Replace the defaults | Settings | P2 |

Sign-in itself (password, social, magic link) is delegated to an identity provider (see
[backend-architecture.md](backend-architecture.md#8-authentication-and-multi-tenancy)), so there is no
`/login` or `/password` endpoint in this API. The UI's "Sign in" dialog becomes a redirect to the provider.

### Chats and history (sidebar)

| Method and path | Purpose | Used by | Status |
| --- | --- | --- | --- |
| `POST /v1/chats` | Create an empty chat | "New chat" | P1 |
| `GET /v1/chats` | List chats, newest first; `q` searches titles | History list and search box | P1 |
| `GET /v1/chats/{chat_id}` | Chat metadata plus latest state (active trip, budget, expense total) | Opening a chat | P1 |
| `PATCH /v1/chats/{chat_id}` | Rename | History item rename | P1 |
| `DELETE /v1/chats/{chat_id}` | Delete chat, messages, artifacts, expenses | History item delete | P1 |

### Messages and runs (the conversation)

| Method and path | Purpose | Used by | Status |
| --- | --- | --- | --- |
| `GET /v1/chats/{chat_id}/messages` | Page through messages (oldest to newest) | Thread view on open | P1 |
| `POST /v1/chats/{chat_id}/messages` | Send a message or a structured action. Returns `202` and a `run_id` | Composer, suggestion chips, "Plan by train" button | P2 |
| `GET /v1/chats/{chat_id}/runs/{run_id}/events` | SSE stream of progress, text, artifacts, interrupts | Live reply (steps, streamed text, panel opening) | P2 |
| `GET /v1/chats/{chat_id}/runs/{run_id}` | Run status without streaming | Reconnect after refresh, polling fallback | P2 |
| `POST /v1/chats/{chat_id}/runs/{run_id}/cancel` | Stop a running plan | Switching chats, a stop button | P2 |
| `POST /v1/chats/{chat_id}/runs/{run_id}/stream-token` | Issue a 60-second token for the event stream URL | Only if the UI uses `EventSource` instead of `fetch` streaming | P2 |
| `POST /v1/chats/{chat_id}/runs/{run_id}/resume` | Answer an interrupt: clarification, option choice, approval | Question forms, options picker, approve button | P3 |
| `POST /v1/messages/{message_id}/feedback` | Thumbs up or down with a reason | Message actions, eval data | P5 |

### Trip artifacts (right panel)

| Method and path | Purpose | Used by | Status |
| --- | --- | --- | --- |
| `GET /v1/artifacts/{artifact_id}` | Full trip: itinerary, validation, costs, hotels, place notes, options | Opening the map and itinerary panel | P2 |
| `GET /v1/chats/{chat_id}/artifacts` | Versions in a chat, newest first | Trip cards in the thread | P2 |
| `PATCH /v1/artifacts/{artifact_id}` | Manual edit (reorder, remove, add a stop, swap a hotel). Re-routes and returns a new version | Drag to reorder, "swap hotel" | P4 |
| `POST /v1/itineraries/validate` | Validate a raw itinerary against the domain rules | "Validated by Pathik API" badge during the prototype; later internal | Exists |
| `GET /v1/artifacts/{artifact_id}/export` | Download as PDF (`?format=pdf`) | Export button | P6 |

### Expenses (Expenses tab and chat logging)

| Method and path | Purpose | Used by | Status |
| --- | --- | --- | --- |
| `GET /v1/chats/{chat_id}/expenses` | List expenses with the summary (total, by category, by day, budget left) | Expenses tab | P1 |
| `POST /v1/chats/{chat_id}/expenses` | Add one or more expenses directly | Quick add, tests | P1 |
| `PATCH /v1/chats/{chat_id}/expenses/{expense_id}` | Fix amount, category, note, day | Edit a transaction | P4 |
| `DELETE /v1/chats/{chat_id}/expenses/{expense_id}` | Remove an expense | Trash icon per transaction | P1 |

Natural-language logging ("spent 450 on lunch at LMB") does not need its own endpoint. It goes through
`POST .../messages`, the planner recognises the intent, calls the same expense service, and emits an
`expense.logged` event.

### City guides (Guide tab and chat answers)

| Method and path | Purpose | Used by | Status |
| --- | --- | --- | --- |
| `GET /v1/chats/{chat_id}/guides` | Which cities on the active trip have a guide, and their status | Decides whether the Guide tab shows | P4 |
| `GET /v1/cities/{city_id}/guide` | The full guide: famous for, history and faith, where to eat and shop, events, tips, citations. `start` and `end` limit events to the trip dates | Guide tab, guide card in chat | P4 |
| `GET /v1/cities` | Search cities that have a guide (names and aliases) | Chat answers for "what is X famous for", future city picker | P4 |
| `POST /v1/cities/{city_id}/guide/feedback` | Report a wrong, closed or outdated item | "Report an issue" on a guide item | Exists (reports go to the `guide_reports` table; reviewers read them with the pipeline's `reports` command) |

Guide questions asked in chat ("What is Varanasi famous for?") go through `POST .../messages`; the planner
answers from the guide and emits a `guide` event. Reviewer and publishing tools are not part of the HTTP API:
they are the command line in `pathik.guide_pipeline` (see [city-guide.md](city-guide.md#12-the-pipeline-as-built)).

### Reference data (optional)

| Method and path | Purpose | Used by | Status |
| --- | --- | --- | --- |
| `GET /v1/geo/places?q=` | Place autocomplete | Destination chips, a future trip form | P6 |

## 2. UI feature to API map

| UI feature | Calls | Notes |
| --- | --- | --- |
| App load | `GET /v1/me` (or `POST /v1/auth/guest`), `GET /v1/chats`, `GET /healthz` | The sidebar renders from the list; the active chat opens lazily |
| New chat | `POST /v1/chats` | Created lazily on the first message to avoid empty rows |
| Open a chat | `GET /v1/chats/{id}`, `GET /v1/chats/{id}/messages` | Artifacts load when a card is clicked |
| Search chats | `GET /v1/chats?q=` | Debounce 250 ms |
| Delete chat | `DELETE /v1/chats/{id}` | After the confirm dialog |
| Send a message | `POST .../messages` then `GET .../runs/{run_id}/events` | Steps, text and artifacts all arrive on the stream |
| Click a suggestion chip | Same as send a message | Chip text is sent verbatim |
| "Plan by train" in Options | `POST .../messages` with `action: select_mode` | Structured, so no text parsing is needed |
| Open the map panel | `GET /v1/artifacts/{id}` | Includes geometry, hotels and notes |
| Day tabs, stop selection | none | Client-only state |
| Costs tab | none | Data comes with the artifact |
| Options tab | none | Data comes with the artifact |
| Expenses tab | `GET /v1/chats/{id}/expenses`, `DELETE .../{expense_id}` | Also refreshed on `expense.logged` |
| Log an expense in chat | `POST .../messages` | Event `expense.logged` updates the tab |
| Ask "What is Varanasi famous for?" | `POST .../messages`, then `GET /v1/cities/{id}/guide` | The `guide` event adds a card and opens the Guide tab |
| Open the Guide tab on a trip | `GET /v1/chats/{id}/guides`, `GET /v1/cities/{id}/guide?start&end` | Trip dates filter the events section |
| Switch cities in the Guide tab | `GET /v1/cities/{id}/guide` | Cached per city |
| Report a wrong guide item | `POST /v1/cities/{id}/guide/feedback` | |
| "Mileage 18", "4 people", "petrol 105" | `POST .../messages` | Becomes a planning edit; may also persist to preferences |
| Sign in | Redirect to the identity provider, then `POST /v1/me/claim-guest` | Moves guest chats |
| Sign out | Clear tokens | No API call needed |
| Refresh during planning | `GET .../runs/{run_id}` then `GET .../events` with `Last-Event-ID` | Run id kept in `sessionStorage` |
| Map tiles | none | The browser loads OpenStreetMap tiles directly |

## 3. What stays client-side

Panel and sidebar state, selected day and stop, the map itself, search filtering of the already loaded
list, and the composer. Nothing that costs money or calls a provider runs in the browser once the
backend exists; the browser stops calling Nominatim, OSRM and Wikipedia.

## 4. Cross-cutting rules

| Topic | Rule |
| --- | --- |
| Auth | `Authorization: Bearer <jwt>`. Guests get a short-lived anonymous JWT. All rows are scoped to the token's subject. |
| Errors | RFC 7807 `application/problem+json` with `type`, `title`, `status`, `detail`, `request_id`, and `code`. Validation errors add `errors[]`. |
| Request id | `x-request-id` is accepted and echoed (already implemented); it is propagated into logs and traces. |
| Idempotency | `POST .../messages` and `POST .../expenses` accept `Idempotency-Key`. A repeat returns the original response. |
| Pagination | Cursor based: `limit` (default 30, max 100) and `cursor`. Responses carry `next_cursor`. |
| Rate limits | **Exists.** Counters per client address (all routes except health checks; stricter for creating guest accounts) and per user (all authenticated routes; stricter for `POST .../messages` and `.../resume`, per minute and per day). Responses carry `RateLimit-Limit`, `RateLimit-Remaining` and `RateLimit-Reset` (the tightest budget that applied); over a limit the answer is `429 rate_limited` with `Retry-After` and `retry_after_seconds`. Redis shares the counters between instances; without it each instance counts alone. A Redis outage falls back to in-process counters instead of failing requests. |
| Versioning | URL prefix `/v1`. Additive changes only within a version. |
| CORS | Allow-list of UI origins; `x-request-id` and `Last-Event-ID` exposed or allowed. |
| Limits | Message text max 4,000 characters; JSON body max 256 KB; at most one active run per chat. |
| Time | RFC 3339 UTC timestamps. |
| Contract tests | The OpenAPI schema is exported in CI; generated TypeScript types must match the checked-in file. |

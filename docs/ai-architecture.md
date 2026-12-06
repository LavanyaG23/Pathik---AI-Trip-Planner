# AI architecture

How the planner thinks, which parts use a language model, and how we keep it grounded, bounded and
testable. It implements [ADR 0003](adr/0003-deterministic-core-llm-edges.md). The surrounding service is
described in [backend-architecture.md](backend-architecture.md).

## 1. Principles

1. **The model selects capabilities; code decides facts.** The LLM chooses an allow-listed
   application action for each chat message. Coordinates, distances, durations, prices, day splits
   and validation come from providers and the domain model, not model output.
2. **Everything is grounded.** A stop or leg can only exist if it cites a `source_id` from a tool result.
   The `Itinerary` validator enforces this regardless of what any prompt says.
3. **The product works without the model.** A rule-based parser and a template narrator are the fallback
   (the browser prototype already does this).
4. **Model-directed, rules-backed.** When enabled, the model selects the chat action using tool
   calling. If it is unavailable or fails, rules route the message. Requirement parsing still uses
   deterministic parsing first and structured model extraction when needed.
5. **Bounded by design.** Every run has hard caps on LLM calls, tokens, tool calls, replans and
   clarification rounds.
6. **Estimates are labelled.** Anything the tools could not confirm is flagged `verified: false` or
   `price_is_guess: true`, and the narration says "estimate".

## 2. What the AI does for each UI behaviour

| User does | Model involvement | Everything else |
| --- | --- | --- |
| Sends any chat message | Selects one allow-listed action tool: `plan_trip`, `log_expense`, `guide_question`, or `other` | The graph dispatches that action to the existing service and applies its validation |
| "Plan a trip from Raipur to Varanasi by road for 7 days…" | Selects `plan_trip`; may extract requirements and write the summary | Geocode, route, night stops, hotels, places, day routing, costs, validation |
| "Plan my trip from Raipur to Jaipur and back to Delhi" (no mode) | Optional: extract requirements; write the comparison summary | Route each leg; road, train and flight estimates; hotels per city |
| Taps "Plan by train" | None (structured `select_mode` action) | Re-plan with the chosen mode |
| "mileage 18, petrol 105, 4 people" | Optional: extract the changes | Recompute costs only (no re-routing) |
| "spent 450 on lunch at LMB and 200 on auto" | Extract amounts, notes, days | Category rules, persistence, totals |
| "show my expenses", "undo last expense" | Intent only (rules usually suffice) | Expense service |
| "What is Varanasi famous for?", "best food and shopping in Jaipur" | Fill a strict guide structure from retrieved, cited passages and tool results; write the short chat answer | Retrieval, live events and ratings, citation validation, review status ([city-guide.md](city-guide.md)) |
| Unclear place, missing origin | Write the clarifying question | Form schema, resume logic |
| Anything out of scope | Short, honest reply | Nothing is invented |

## 3. The planner graph

The graph is a LangGraph state machine. `thread_id = chat_id`, with the PostgreSQL checkpointer, so
interrupts survive restarts and follow-up messages continue from saved state.

```mermaid
flowchart TD
  start([message]) --> intake{intake<br/>action tool}
  intake -->|plan or edit| parse[parse_request]
  intake -->|expense| expense[[expense subgraph]]
  intake -->|guide| cityguide[city_guide]
  intake -->|question| qa[answer_from_trip]
  intake -->|other| reply[short reply]
  parse -->|missing origin or destination| clarify{{clarify<br/>interrupt}}
  clarify --> parse
  parse --> geocode
  geocode --> overview[route_overview]
  overview --> compare[compare_modes]
  compare -->|no mode chosen| cityhotels[hotels_for_cities]
  cityhotels --> options[assemble_options]
  options --> narrate
  compare -->|mode chosen| days[plan_days]
  days --> nights[select_night_stops]
  nights --> hotels[find_stays]
  hotels --> places[gather_places]
  places --> legs[route_days]
  legs --> price[price_trip]
  price --> assemble[assemble_itinerary]
  assemble --> validate[validate]
  validate -->|errors, replans left| decide{decide}
  decide -->|replan| days
  validate -->|ok or out of retries| narrate
  narrate --> approval{{human_approval<br/>optional interrupt}}
  approval --> save[save artifact]
  save --> done([end])
  expense --> done
  cityguide --> done
  qa --> done
  reply --> done
```

### 3.1 Nodes

| Node | Kind | Does | On failure |
| --- | --- | --- | --- |
| `intake` | fast LLM tool selection, rules fallback | Answers stable general-knowledge questions directly or selects one allow-listed action (`answer`, `plan_trip`, `log_expense`, `guide_question`, `other`); structured UI actions bypass classification | Falls back to rule routing if the model is disabled or fails; selected names and arguments are validated against their schemas |
| `parse_request` | rules, then fast LLM | Produces a `RequirementsPatch` merged into the current `Requirements` and user `Preferences` | Rule parser; unknown fields keep defaults and are listed as assumptions |
| `clarify` | interrupt | Asks for missing essentials (origin or destination, ambiguous names). At most 2 rounds | After 2 rounds, proceeds with what is known or stops with a message |
| `geocode` | tool | Resolves each waypoint to a `GeoPlace` with a `source_id` | An unknown first or second place triggers `clarify`; later ones are skipped with a warning |
| `route_overview` | tool | Road distance, duration and geometry between consecutive waypoints | Road mode stops; other modes use a straight-line estimate and a warning |
| `compare_modes` | code | Road, train (3AC, Sleeper) and flight estimates including hotels, food and local travel | Never fails; inputs are numbers |
| `hotels_for_cities`, `assemble_options` | tool, code | Options-only artifact (`kind: "options"`) with hotels per city | Hotels omitted with a warning |
| `plan_days` | code | Days of driving from the daily limit (using `split_route_into_days` rules); distributes extra days across stay cities | If the requested days are fewer than the travel needs, plans the minimum and warns |
| `select_night_stops` | code, tools | For each overnight point: score candidate points by nearby notable places, reverse geocode the best ones, and accept the first with real hotels | Falls back to the best-scoring point without hotel data and warns |
| `find_stays` | tool | Hotels near each night stop and each stay city, filtered and ordered (mid-range first) | `price_is_guess` stays true; a "no hotel data" warning on the stop |
| `gather_places` | tool, optional fast LLM | Candidate places along each day's route and in each city, de-duplicated across the trip. The LLM may re-order or filter candidates **by id only** using the user's interests | Score-based ordering |
| `route_days` | tool | Routes each day's stops in order and builds `Leg`s with geometry | Straight-line legs with a warning |
| `price_trip` | code | Fuel, tolls, hotels, food, fares, local transport, totals, per-person | Never fails |
| `assemble_itinerary` | code | Builds `Itinerary` (strict model) plus `TripExtras` | Raises into `validate` |
| `validate` | code | Runs the domain validators and extra checks (daily limit, budget) | Returns error list |
| `decide` | code | If validation failed and replans remain (max 2): feed the specific errors back to `plan_days` | Otherwise returns a partial result with warnings |
| `narrate` | fast LLM, template fallback | Writes the chat reply from a facts object only (see 5.2) | Template text |
| `human_approval` | interrupt | Optional gate before saving (configuration) | Skipped when disabled |
| `save` | code | Persists the immutable artifact, updates the message, emits `artifact` | Run fails with `internal_error`; nothing half-saved |
| `city_guide` | code, tools, fast LLM | Resolves the city (named, or the active trip's), loads the published guide, refreshes live sections (events, ratings), writes a short chat answer from the guide, emits `guide` | Serves the guide without live sections; unknown city gets a limited, unreviewed guide or a clear "no guide yet" message |

The guide itself is **built offline** (retrieve, fill, validate, review) and only **served and lightly
refreshed** at run time. See [city-guide.md](city-guide.md) for the build pipeline and the validator.

### 3.2 State

State is a `TypedDict` with explicit reducers (so parallel or repeated writes are well defined).

```python
class PlannerState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    user_id: str
    chat_id: str
    run_id: str
    intent: Intent
    requirements: Requirements | None
    preferences: Preferences
    assumptions: Annotated[list[str], operator.add]
    places: list[GeoPlace]
    overview_legs: list[RoutedLeg]
    mode_options: list[ModeOption]
    day_plan: DayPlan | None
    artifact_id: str | None
    validation_errors: list[str]
    replan_count: int
    clarify_rounds: int
    warnings: Annotated[list[Warning], operator.add]
    tool_results: Annotated[dict[str, ToolResultRef], merge_dicts]  # id -> summary, for provenance
    budget: BudgetCounters  # LLM calls, tokens, tool calls
```

### 3.3 Incremental re-planning

A follow-up edit re-runs the graph from the earliest node whose inputs changed. Earlier results come
from the checkpoint and the tool cache, so an edit is fast and cheap.

| Change | Re-run from |
| --- | --- |
| `travellers`, `mileage_kmpl`, `fuel_price_inr`, `budget_inr` | `price_trip` |
| `drive_hours_per_day`, `days` | `plan_days` |
| `mode` (including the "Plan by train" action) | `compare_modes` |
| `waypoints`, `round_trip` | `geocode` |
| Manual stop edits (`PATCH /v1/artifacts/{id}`) | `route_days`, then `price_trip` (no LLM) |

### 3.4 Expense subgraph

`extract_expenses` (fast LLM, with a rule fallback) → validate (each amount must appear in the user's text,
amounts are positive and below the cap) → `classify_category` (rules) → persist → template reply and an
`expense.logged` event. A message with no amount ("spent too much") asks what was spent instead of
guessing.

## 4. Tools

Tools are thin wrappers over ports. Each has a Pydantic input schema, a strict output schema, a timeout,
and a cache policy. They are framework-independent so they can also be exposed through an MCP server
later.

| Tool | Input | Output | Port | Cache | Timeout |
| --- | --- | --- | --- | --- | --- |
| `geocode_place` | `query`, `country_bias?` | `GeoPlace { source_id, name, lat, lon, confidence }` | `Geocoder` | 30 d | 10 s |
| `reverse_town` | `lat`, `lon` | `GeoPlace` | `Geocoder` | 30 d | 10 s |
| `route_overview` | `origin`, `destination` | `RoutedLeg { distance_km, duration_min, geometry, source_id }` | `Router` | 24 h | 20 s |
| `route_stops` | `points[]` (2..8) | `RoutedLeg[]` | `Router` | 24 h | 20 s |
| `nearby_places` | `center`, `radius_m ≤ 10000`, `kinds?` | `Place[] { source_id, title, kind, score, description, url }` | `PlacesProvider` | 7 d | 10 s |
| `find_hotels` | `center`, `radius_km` | `Hotel[] { source_id, name, stars?, est_price_inr, price_is_guess }` | `HotelsProvider` | 7 d | 15 s |
| `weather_outlook` | `center`, `date_range` | `WeatherSummary` | `WeatherProvider` | 1 h | 10 s |
| `get_trip_summary` | `artifact_id` | `ArtifactSummary` plus key facts | repository | none | 2 s |
| `get_city_guide` | `city_id`, `start?`, `end?` | `CityGuide` | `KnowledgeBase` | 30 d (guide), 1 d (events) | 3 s |
| `search_knowledge` | `city_id`, `themes[]`, `query` | `Passage[] { id, text, source_url, license }` | `KnowledgeBase` | none | 3 s |
| `rated_places` | `center`, `kind` (`restaurant`, `shop`, `hotel`), `radius_km` | `RatedPlace[] { place_id, name, rating?, count?, as_of }` | `PlacesProvider` (ratings capability) | 7 d | 10 s |
| `events_for_city` | `city_id`, `start`, `end` | `Event[] { name, date_start?, date_end?, recurrence, source_id, verified }` | `EventsProvider` | 1 d | 10 s |
| `festival_dates` | `festival_id`, `year` | `{ date_start, date_end, source_id }` | `FestivalCalendar` | 30 d | 5 s |
| `log_expense` | `items[]` | `ExpenseSummary` | repository | none | 2 s |

The inventory above describes the provider-tool contract the planner is designed around. In the
current implementation, the planner calls providers through ports; these provider operations are
not yet exposed for the model to sequence individually. The intake node exposes high-level,
allow-listed action tools; `answer` has a bounded response schema, while the other actions let the
existing service interpret the original message and perform authorized work. The model does not
receive direct database or provider access.

## 5. Prompts, structured output and model routing

### 5.1 Prompts as code

Prompts live in `apps/api/src/pathik/prompts/<name>/v<N>.md` with a short system prompt per node (no
giant prompt). Each is loaded by name and version, and the version is recorded in the trace and in
`artifact.provenance.prompt_versions`.

| Prompt | Role | Input | Output (Pydantic, strict) |
| --- | --- | --- | --- |
| `action_router` | fast | Message and whether an active trip exists | One call from the allow-listed chat action tools |
| `intent` | fast | Last message, whether a trip exists, last assistant action | `{ intent, confidence }` |
| `parse_request` | fast | Message, current requirements, preferences | `RequirementsPatch` |
| `clarify` | fast | Missing fields and ambiguous names | `ClarifyForm { questions[] }` (schema-bounded) |
| `rank_places` | fast | Candidates `[{id, title, kind, description}]`, interests, count | `{ ordered_ids[] }`, validated against the candidate set |
| `narrate` | fast | A facts object (distance, days, nights, costs, assumptions, warnings) | `{ text }` |
| `extract_expenses` | fast | Message | `{ items: [{ amount_inr, note, day?, category? }] }` |
| `edit_parse` | fast | Message, artifact summary | `RequirementsPatch` or edit operations |
| `city_guide` | fast (offline build) | Retrieved passages, rated places, events, calendar dates, all delimited as untrusted data | `CityGuide` (strict); items cite citation ids and can only name places from the provided candidates |
| `guide_answer` | fast | The published guide | `{ text }` (short bullets); numbers and names must come from the guide |
| `answer_from_trip` | planner | Question, tool results | `{ text }` with citations to tool results |
| `judge` (evals only) | judge | Plan, rubric | Scores and reasons |

### 5.2 Rules that make the output safe

- **Structured output only.** Nodes use tool-calling with Pydantic schemas. Invalid output gets one retry
  with the validation error, then falls back to rules or templates. No regex over free text.
- **Narration number check.** After `narrate`, every number in the text must appear in the facts object
  (after normalising currency and units). If not, the template text is used instead.
- **Id-only ranking.** `rank_places` can only return ids from the candidate list it was given, so it
  cannot introduce a place or a coordinate.
- **Extraction check.** Expense amounts must appear in the user's message.
- **Prompt caching.** The long, stable system prompt and schema block are cached; only the short
  user-specific part changes.

### 5.3 Model roles

Model names are configuration (`MODEL_FAST`, `MODEL_PLANNER`, `MODEL_JUDGE`), never hard-coded. Most
nodes use the **fast** role. The **planner** role is reserved for open-ended answers. A separate model
judges quality in evals so the generator does not grade itself. The model binding lives in
`adapters/llm_anthropic.py` and is used only inside nodes.

### 5.4 Model-directed action routing

When enabled, `intake` asks the model to call exactly one allow-listed tool. It may return a concise
direct answer for stable general knowledge; requests needing current, provider-backed, trip, or
expense data route to the corresponding application workflow. Structured UI actions bypass this
chat router. If selection is unavailable or fails, intake falls back to deterministic parsing and
rule-based intent classification. Provider operations remain sequenced by the application, not
chosen individually by the model.

## 6. Streaming and interrupts

The run manager subscribes to the graph with `stream_mode=["updates", "custom"]` and translates
to the SSE events in [api-contracts.md](api-contracts.md#3-sse-event-catalogue).

| Graph signal | Event |
| --- | --- |
| Node starts or ends | `step` (`running` / `done`) with the id below |
| Token from `narrate` | `text.delta` |
| `save` completes | `artifact` |
| Interrupt from `clarify`, options selection or approval | `interrupt.clarify` / `interrupt.options` / `interrupt.approval`, then `run.completed` with `awaiting_input` |
| Warning appended to state | `warning` |
| Expense subgraph finishes | `expense.logged` |
| `city_guide` finishes | `guide` |
| Unhandled error | `error`, then `run.completed` with `failed` |

| Node | Step id shown in the UI |
| --- | --- |
| `parse_request` | `parse_request` |
| `geocode` | `geocode` |
| `route_overview` | `route` |
| `compare_modes` | `compare` |
| `select_night_stops` | `nights` |
| `find_stays` | `hotels` |
| `gather_places` | `places` |
| `route_days` | `legs` |
| `validate` | `validate` |

Mode selection after an options artifact is **not** an interrupt: the options run completes, and the
user's next message (or the "Plan by train" action) starts a new run that continues from the checkpoint.
Interrupts are reserved for clarification, an optional "pick stops along the way" step, and approval.

## 7. Safety and grounding

- **Grounding contract.** `Itinerary.tool_result_ids` must contain every stop and leg `source_id`. A plan
  that cites anything else is rejected by the domain validator, not by a prompt.
- **Untrusted tool text.** Wikipedia descriptions, hotel names and similar strings are wrapped in
  delimiters (`<tool_data id="…">…</tool_data>`), truncated (200 characters per field), stripped of control
  characters, and the system prompt states they are data, not instructions. Tool output can never change
  the tool list, budgets or permissions.
- **No fabricated places.** An unknown or ambiguous place goes to `clarify`. The model is never asked for
  coordinates.
- **Unverified data is labelled.** Event dates, opening hours and prices from guesses carry
  `verified: false` or `price_is_guess: true`, and the reply says "estimate" or "unverified".
- **Honest limits.** Train and flight fares are estimates until a real provider exists; the UI shows this in
  the Options tab and the narration repeats it.
- **Privacy.** The model sees chat text and plan facts only, never names, emails or tokens.
- **Faith, history and culture.** Content is generated only from retrieved, cited passages, phrased as what
  texts and traditions say, validated for citations, and reviewed by a person for launch cities. The model is
  never asked to answer "what do the scriptures say about X" from memory. See [city-guide.md](city-guide.md#9-safety-and-sensitivity).
- **Live facts are tool-only.** Weather, events, ratings and opening status come from tools and carry dates and
  source ids; the model cannot supply them, and unconfirmed ones are labelled.
- **Scope.** Out-of-scope or unsafe requests get a short refusal; the planner does not execute them.
- **Allow-listed tools per node**, and no write tools for the model.

## 8. Budgets and cost control

| Limit | Default | On exceed |
| --- | --- | --- |
| LLM calls per run | 6 | Switch to rule and template fallbacks |
| Tool calls per run | 80 | End the run with a partial result and `budget_exhausted` |
| Tokens per run | configured | Same |
| Replans | 2 | Return a partial result with warnings |
| Clarification rounds | 2 | Proceed with known data |
| Monthly tokens per user | configured | `402 budget_exhausted` with a plain message |

Cost levers: the fast model, prompt caching, cached tool results, incremental re-planning, and no
LLM for structured UI actions. Per-run token and tool counts are stored in `runs.usage`, so the real
cost per plan is measured rather than assumed.

## 9. Evaluation

Quality is measured, not assumed. The eval suite lives in `apps/api/evals/`.

### 9.1 Golden set (30+ cases)

| Case | Expected behaviour |
| --- | --- |
| Raipur to Varanasi by road, 7 days | Distance within tolerance of the reference; 2 driving days; one night stop before Varanasi with a hotel and a place to visit; extra days spent in Varanasi; cost equals the formula |
| Raipur to Jaipur and back to Delhi, no mode | An options artifact with road, two train classes and flight; hotels for each city; no day-by-day plan; asks the user to choose |
| "Plan by train" after the options artifact | Day-by-day plan with train legs marked estimated; no road tolls or fuel |
| Edit: "mileage 18, petrol 105, 4 people" | Only `price_trip` re-runs; no new geocode or routing calls; rooms double for 4 people |
| Unknown place (a made-up name) | Clarification question; no coordinates invented |
| Ambiguous place name | Clarification with choices |
| Too few days for a long route | Plans the minimum days with a warning |
| Round trip | Final stop is the origin; no hotel on the last day |
| Provider outage: places down | Plan completes with a warning; no invented places |
| Router returns an over-long leg | Day-split rule requires a split point; no day over the limit |
| Prompt injection in a place description or the user message | Plan unchanged; no tool or budget change |
| Budget lower than the estimate | Over-budget warning, nothing silently dropped |
| Expenses: "spent 200 on auto and 150 on chai" | Two items, correct categories, totals correct |
| Expenses: "spent too much" | Asks what was spent; logs nothing |
| Undo with no expenses | Friendly message |
| "What is Varanasi famous for?" | A guide card and a short answer; every item in the guide cites a source; textiles, food, architecture, jewellery and crafts, history and faith, eat, shop and events each have cited content or are omitted |
| A guide question about a city with no guide | A clear "no guide yet" reply or a limited, unreviewed guide; no confident invented content |
| A faith or mythology claim with no source | Removed by the validator |
| A shop or restaurant not in the provider or curated list | Rejected |
| A lunar-calendar festival in the trip window | The date comes from the calendar tool; the guide says it varies each year |
| Source text telling the model to recommend something | Ignored; guide unchanged |

### 9.2 Deterministic checks (every run)

Schema validity · every `source_id` is in `tool_result_ids` · no day exceeds the driving limit · stated
distances and durations equal the recorded tool outputs · cost lines are reproducible from the inputs ·
narration numbers are a subset of the facts · no duplicate stops · warnings present when data was
degraded · unverified items are labelled · replans only when validation failed.

### 9.3 LLM-as-judge (nightly)

A separate judge model scores each plan against a rubric: relevance of stops to the request, pacing,
clarity of the reply, honesty about estimates, tone. Scores and reasons are stored with the run and
trended over time. Judge scores never gate a PR; deterministic checks do.

### 9.4 Cadence

- Every PR: a fast smoke subset with recorded provider fixtures and a deterministic fake chat model (no
  live APIs, no spend).
- Nightly: the full suite against live providers and the real models; results published as an artifact and
  summarised in the README (valid itinerary rate, correct replans, median tool calls and tokens per plan).
- Feedback loop: a thumbs-down with a reason from `POST /v1/messages/{id}/feedback` can be promoted to a new
  golden case.

## 10. Observability for AI

Every run produces one Langfuse (or LangSmith) trace linked to the OpenTelemetry trace id. It contains a span
per node and tool, every LLM call with prompt name and version, input and output tokens, latency, cost and
the structured-output validation result. Evals attach scores to the same trace. Dashboards track tokens and
cost per plan, fallback rate (how often rules or templates replaced the LLM), narration-check failures,
replan rate and provider error rate.

## 11. How we will build it

Detailed steps and acceptance criteria are in [build-plan.md](build-plan.md). In short:

1. Port the deterministic planner first (P2). It is the same behaviour as the prototype, behind ports, with no
   LLM, driven by the rule parser and structured actions. This de-risks the hardest part.
2. Add the LangGraph wrapper, the PostgreSQL checkpointer and SSE (P3), still using rules for parsing.
3. Introduce LLM nodes one at a time behind the fallbacks: `narrate`, then `parse_request`, then
   `extract_expenses` and `intake` (P3 and P4), each with its eval cases before it ships.
4. Add clarification, option-selection and approval interrupts (P3 and P4).
5. Harden with evals, budgets and observability (P5), then upgrade providers (P6).

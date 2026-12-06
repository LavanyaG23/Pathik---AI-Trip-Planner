# Build plan

How we get from the current foundation and browser prototype to a backend and AI layer that serve the UI.
Phases are ordered so each one ships something usable and de-risks the next. Sizes are relative
(S, M, L), not dates.

Related: [api-inventory.md](api-inventory.md) · [api-contracts.md](api-contracts.md) ·
[backend-architecture.md](backend-architecture.md) · [ai-architecture.md](ai-architecture.md)

## Overview

| Phase | Theme | Size | Outcome |
| --- | --- | --- | --- |
| P0 | Foundation and prototype (done) | n/a | Domain model, validate endpoint, UI with in-browser planning |
| P1 | Platform | L | Database, auth, chats, expenses, contracts, CI. UI stores data on the server |
| P2 | Deterministic planner and streaming | L | Real planning on the backend with no LLM; runs, SSE, artifacts. UI stops calling providers |
| P3 | Graph and first LLM nodes | M | LangGraph with checkpoints, clarification, narration, parsing with fallbacks |
| P4 | Edits, expenses by language, preferences | M | Manual and conversational edits, LLM expense extraction, option-selection and approval |
| P5 | Hardening | M | Evals, budgets, security, observability, load test, production deploy |
| P6 | Providers and extras | M to L | Real hotel, rail and flight data, weather, PDF export, autocomplete |

## P0: Foundation and prototype (done)

- Strict itinerary domain model, route day-splitting rules, ports, `GET /healthz`,
  `POST /v1/itineraries/validate`, request-id middleware, RFC 7807 errors, Compose with PostgreSQL and Redis.
- Web app: chat, sidebar with history and local profile, map and itinerary panel, Costs, Options and
  Expenses tabs, route planning in the browser, local storage.
- The prototype is the **behavioural reference**: its logic is ported, not redesigned.

## P1: Platform (L)

**Goal:** the UI keeps its current behaviour, but chats, expenses and identity live on the server.

Backend
- Settings via `pydantic-settings`; structured logging; `/readyz`.
- SQLAlchemy 2 async, Alembic baseline migration for `users`, `preferences`, `chats`, `messages`,
  `expenses`, `idempotency_keys`, `deletion_log`.
- Auth: member JWT verification through JWKS; guest tokens; `GET/PATCH/DELETE /v1/me`;
  `POST /v1/auth/guest`; `POST /v1/me/claim-guest`.
- Chats CRUD and message listing; expenses CRUD with summaries (port `expenses.py` rules).
- Problem responses gain `code` and `errors[]`; the validate endpoint returns rule-level errors.
- Rate limiting and idempotency middleware.
- Export `openapi.json` in CI; generate the TypeScript client types.

UI
- Replace `storage.ts` and `auth.ts` with an API client; guest bootstrap; sidebar reads `GET /v1/chats`.
- Expenses tab reads and deletes through the API. The client-side parser still creates expenses via
  `POST .../expenses`.
- Planning is still the in-browser `localPlanner`; artifacts are stored in a message `artifact` blob until P2.
  (A temporary `POST /v1/chats/{id}/messages` that only stores messages is acceptable.)

Tests: repository tests on real PostgreSQL (testcontainers), auth tests (expired, wrong audience, wrong
issuer), tenant isolation tests (another user's id returns `404`), idempotency tests, contract-drift CI.

**Done when:** a guest can create chats, see history after a refresh and on another browser tab, log and delete
expenses, sign in and claim guest chats, and delete their account; CI is green.

**Status (backend):** built and tested in `apps/api` (92 tests, mypy strict, ruff clean, about 88% coverage).
Done: settings, structured logging, `/readyz`, problem responses with `code` and `errors[]`, SQLAlchemy async
models with an Alembic baseline (checked in sync with the models), guest tokens and member-token verification
(JWKS or static key), `/v1/me` and claim-guest, chats CRUD with search and cursor paging, message listing,
expenses CRUD with exact paise totals, idempotency keys, CORS, and tenant isolation tests.
Remaining for P1: rate limiting (needs Redis), the OpenAPI export and generated TypeScript types with the
CI drift check, running the suite against real PostgreSQL (testcontainers; the baseline migration has so far
only been checked on SQLite and rendered as PostgreSQL SQL), and the UI migration (client, guest bootstrap,
sidebar and expenses on the API). Note: `POST /v1/chats/{id}/messages` is P2; until then nothing writes
messages through the API.

## P2: Deterministic planner and streaming (L)

**Goal:** the backend produces the same plans the prototype does, with no model, and streams progress.

Backend
- Ports: add `HotelsProvider`, `EventBus`, `RunStore`. Adapters for Nominatim, OSRM, Wikipedia
  (still public services, now server-side) with caching, limiter, retries, circuit breaker, and the
  required identification headers.
- Services: `plan_trip`, `night_stops`, `compare_modes`, `costs` (port from `route/*.ts`), using
  `split_route_into_days` and the strict `Itinerary`. Rule parser ported from `route/parse.ts`.
- Artifacts table and `GET /v1/artifacts/{id}`, `GET /v1/chats/{id}/artifacts`.
- Run manager: `runs` and `run_events`, Redis stream, `POST .../messages` (text and `select_mode` /
  `set_preferences` actions), `GET .../events` with `Last-Event-ID`, `GET .../runs/{id}`, `cancel`,
  heartbeat and recovery sweeper, one-run-per-chat rule.
- Preferences endpoints.

UI
- `HttpPlanner` implements the existing `Planner` interface using `fetch` streaming of SSE; events map to the
  current `PlannerEvent` types.
- Open a trip with `GET /v1/artifacts/{id}`; persist the active run id in `sessionStorage` and resume after a
  refresh.
- Delete `geo.ts` and the provider logic from the browser; keep `route/*` only as test fixtures.
- Switch `TripExtras` and related types to the generated snake_case types (see the checklist below).
- Keep the local planner behind a development flag so the UI can still run without the backend.

Tests: golden plans (Raipur to Varanasi, Raipur to Jaipur to Delhi) against recorded provider fixtures,
property tests for day splitting and costs, SSE replay and cancel tests, adapter contract tests, one nightly
live provider check each.

**Done when:** both example prompts from the UI work end to end against the backend with the browser making no
calls to Nominatim, OSRM or Wikipedia; a refresh during planning resumes the stream; the output passes the
validator; the deterministic eval checks pass.

**Where P3 and P4 stand (they are specified in the sections below):** the conversation now runs as a LangGraph
graph, and the UI sends every message to the server (the browser planner remains only as an offline fallback).

P3, done:
- `application/graph.py` (intake → parse_request → clarify (interrupt) → plan_trip → narrate → respond, plus the
  expense, guide and reply branches), checkpointed under `thread_id = chat_id` (SQLite file beside the database in
  development, PostgreSQL when `DATABASE_URL` is PostgreSQL, in-memory for tests; `CHECKPOINTER` overrides).
- `interrupt.clarify` and `POST .../runs/{id}/resume` (`interrupt_mismatch`, `interrupt_expired`,
  `invalid_answers`); a paused run is `awaiting_input` and survives a restart; a new message abandons the question.
  The UI renders the form and continues the same run.
- Language port and Anthropic binding (`application/llm.py`, `adapters/llm_anthropic.py`): forced tool use for
  structured output, one retry with the validation error, a cached system prompt, per-run call budget, usage on the
  run, and prompt versions and models recorded in `artifact.provenance`. Prompts live in `pathik/prompts/<name>/vN.md`
  (`intent`, `parse_request`, `narrate`, `extract_expenses`).
- LLM-first action routing: every free-text message is sent to the allow-listed action selector when the
  model is enabled; stable questions may be answered directly, while data-dependent requests select an
  application action. Deterministic route parsing remains the fallback if the model is disabled or fails.
  `narrate` may reword the template reply but is rejected (template used) if it introduces any number.
  Everything works with the model disabled (`LLM_ENABLED=false` or no `ANTHROPIC_API_KEY`).
- Tests use a scripted fake model. **The live Anthropic adapter has not been exercised**; set `ANTHROPIC_API_KEY`
  (and, if needed, `MODEL_FAST` and `MODEL_PLANNER`) to try it.

P3, not done: Langfuse wiring (OpenTelemetry tracing was added in P5), the `validate` → `decide` replan loop (the strict model makes a
rule-breaking plan an error rather than something to repair), the `gather_places` re-ranking model call, and
`approval` interrupts.

P4, done:
- `PATCH /v1/artifacts/{id}` with `remove_stop`, `move_stop`, `add_place`, `swap_hotel` and `set_days`: new
  version, `stale_version`, only changed legs re-routed, fuel and hotels re-priced, strict re-validation, chat
  messages point to the current version and the old one stays readable. No model is involved.
- Expenses by language on the server (rules port, model fallback whose amounts must appear in the message),
  `expense.logged` events, `expense_card`, and `PATCH /v1/chats/{id}/expenses/{id}`.
- Guides API (`GET /v1/cities`, `/v1/cities/{id}/guide`, `/v1/chats/{id}/guides`), the `guide` intent and event, and
  a citation validator that drops every item without a source. Varanasi and Jaipur are served as **unreviewed
  drafts**; the validator removes 13 unsourced items from each (the eateries and shops), so those sections are empty
  until sources exist.
- UI: edit buttons (remove a place, use another hotel), inline expense editing, the Guide tab reading the API.

P4, guide pipeline (built after the rest of P4):
- `python -m pathik.guide_pipeline`: ingest Wikipedia and Wikivoyage into themed, licensed passages; draft with the
  model; deterministic checks (name must appear in the cited passage, eat and shop only from Wikivoyage listings,
  unsupported superlatives, length, copied wording, event months); a review tool that shows each claim beside its
  source text, with decisions tied to the exact wording; publish as reviewed or as a limited, unreviewed guide.
  Published guides replace the prototype for that city. Reader reports (`POST /v1/cities/{id}/guide/feedback`) go to
  a `guide_reports` table, and the Guide tab has a "Report an issue" form. See
  [city-guide.md](city-guide.md#12-the-pipeline-as-built).
- **Needs a person and a key:** the pipeline has run live only as far as `ingest` (137 passages for Varanasi). Drafting
  needs `ANTHROPIC_API_KEY` and has only been tested with a scripted model, and **no guide has been reviewed**, so
  every city is still unreviewed.

P4, not done: the ten reviewed launch guides, passage embeddings and search, the Geographical Indications source,
live events and ratings, the
`edit_parse` model, `interrupt.options` and approval, drag-to-reorder and add-place in the UI, and optimistic
updates.

**Status (P2):** the deterministic planner and the run machinery are built and verified; the browser makes no
geo-service calls for trip planning.

Done:
- Domain port of `parse.ts`, `costs.ts`, `plan.ts` and the place and hotel rules (`domain/route_request.py`,
  `costs.py`, `place_rules.py`, `application/route_planner.py`), checked by the strict `Itinerary` model.
- Ports and adapters for Nominatim, OSRM and Wikipedia with an identifying `User-Agent`, a minimum gap between
  requests, retries with backoff and `Retry-After`, an LRU/TTL cache that merges identical in-flight calls, and a
  circuit breaker. `PROVIDER_SYSTEM_CERTS=true` trusts the OS certificate store on networks that inspect HTTPS.
- `artifacts`, `runs`, `run_events` and `user_preferences` tables (migration `0002`), `POST /v1/chats/{id}/messages`
  (with `select_mode` and `set_preferences` actions and `Idempotency-Key`), run status and cancel, SSE with
  `Last-Event-ID` replay and keep-alives, `GET /v1/artifacts/{id}`, `GET /v1/chats/{id}/artifacts`, preferences
  endpoints, one-run-per-chat, a heartbeat and a recovery sweeper.
- UI: route planning goes through the server and follows the SSE stream; plans are fetched with
  `GET /v1/artifacts/{id}`; a chat opened from history, or in another browser, is rebuilt from
  `GET /v1/chats/{id}/messages`, and a run still in progress is followed again from its first event after a refresh.
- Tests: golden-shape plans on fake providers (including every degraded path), adapter tests on a mock HTTP
  transport, SSE replay, cancel, recovery, tenant isolation and idempotency tests. `apps/api/scripts/live_plan.py`
  plans one trip against the real services as a manual check.

Not done, and why:
- **Redis:** the event log is the `run_events` table and streams are woken by an in-process bus, so this works with
  one API process. A Redis pub/sub bus and cache behind the same interfaces is needed before running several.
- **Stream tokens** (`POST .../stream-token`): not needed while the UI streams with `fetch` and a bearer header.
- **Rate limiting:** built in P5 (see below). `budget_exhausted` (a per-user monthly token budget) is still not built.
- **Client-side intents:** none any more while the API is reachable: the server handles expenses and guide
  questions, and the browser only falls back to its own planner offline.
- Cancelling from the UI (the endpoint exists), the Varanasi/Jaipur demo brief on the server, and recorded-fixture
  golden tests against real provider responses.

## P3: Graph and first LLM nodes (M)

**Goal:** wrap the planner in LangGraph and add language capabilities behind fallbacks.

Backend
- Graph state, nodes and builder per [ai-architecture.md](ai-architecture.md); PostgreSQL checkpointer with
  `thread_id = chat_id`.
- Stream mapping from graph events to SSE; `clarify` interrupt and `POST .../resume`.
- LLM binding (`adapters/llm_anthropic.py`), prompt loader with versions, prompt caching, structured output
  with one retry then fallback.
- LLM nodes, one at a time, each with eval cases first: `narrate` (with the number check), then
  `parse_request`.
- Budget counters per run; Langfuse and OpenTelemetry wiring.
- A deterministic fake chat model for tests and CI.

UI
- Render clarification forms from `interrupt.clarify`; resume with `POST .../resume`.
- Show a "continues when you answer" state for `awaiting_input`.

**Done when:** free-form phrasing ("take me from Raipur to Banaras, 4 of us, in my own car") produces the same
structured plan as the rule path; with the LLM disabled the product still works; the narration check rejects
an injected wrong number in tests; traces show prompt versions and tokens.

## P4: Edits, language-driven expenses, preferences (M)

Backend
- `PATCH /v1/artifacts/{id}` with the operation set; versioning and `stale_version`; re-route and re-price
  only the affected days; no LLM involved.
- `edit_parse` and incremental re-planning table (see the AI doc, section 3.3).
- `intake` classifier and `extract_expenses` with rule fallback; `expense.logged` events.
- `interrupt.options` for "pick stops along the way" and optional `interrupt.approval`.
- `PATCH` for expenses; preferences feed `parse_request` defaults.
- **City guides (stage B in [city-guide.md](city-guide.md#11-rollout)):** `cities`, `guide_passages`,
  `city_guides` and `guide_reports` tables; ingestion job for Wikipedia, Wikivoyage and the GI list; the
  citation validator; `GET /v1/cities`, `GET /v1/cities/{id}/guide`, `GET /v1/chats/{id}/guides`; the
  `guide_question` intent, `city_guide` node and `guide` event; an internal reviewer tool; 10 reviewed
  launch cities (starting with Varanasi and Jaipur, whose prototype content becomes the first drafts).

UI
- Drag to reorder, remove and add stops, swap hotel (calls `PATCH`), with optimistic updates and conflict
  handling.
- Options-selection and approval UIs.
- Edit a transaction in the Expenses tab.
- Guide tab reads the API instead of `guides.ts`: citations, review status, events inside the trip dates, limited
  and generating states, and a "report an issue" action (feedback endpoint lands in P5).

**Done when:** an edit such as "mileage 18, 4 people" re-runs only pricing and takes under a second of
compute; manual edits create a new version and keep the old one viewable; every new capability has golden
cases; the ten launch guides are reviewed, every item cites a source, and the validator drops unsourced items
in tests.

## P5: Hardening (M)

**Status (minimum for a first deployment), done:**
- **CI** (`.github/workflows/ci.yml`): ruff, mypy and the test suite with a coverage floor; the web type check and
  build, and a check that the generated TypeScript types match the OpenAPI contract; migrations up, down and up
  again on PostgreSQL, then the API started against PostgreSQL and Redis and probed; a container image build with a
  vulnerability scan; weekly and per-change dependency advisories (`pip-audit`, `npm audit`). The workflow was
  written and its commands were run locally, but **it has not run on GitHub**, and the PostgreSQL job has never run
  anywhere: expect to fix something on the first run. It lives in this folder, so move `.github/` to the repository
  root if the repository starts one level up.
- **Rate limiting** (`application/ratelimit.py`, `adapters/ratelimit.py`, `api/ratelimit.py`): a sliding-window
  counter per client address and per user, with stricter budgets for guest sign-up, for messages (per minute and per
  day) and for guide reports; `RateLimit-*` headers and `429 rate_limited` with `Retry-After`. Redis shares the
  counters when `REDIS_URL` is set (tested against `fakeredis`, not a real Redis server); otherwise each instance
  counts alone. If Redis fails, requests are counted in process instead of failing. Set `TRUSTED_PROXY_HOPS` behind
  a proxy.
- **Tracing** (`core/tracing.py`): OpenTelemetry spans for each request, SQL statement and outgoing HTTP call,
  plus `pathik.run` (with status and token counts), `graph.<node>`, `llm.structured` (prompt name and version,
  tokens) and `provider.<name>`. Nothing is exported until `OTEL_EXPORTER_OTLP_ENDPOINT` is set (or
  `OTEL_TRACES_CONSOLE=true`). Log lines carry `trace_id` and `span_id`, and request spans carry the request id.
  Not done: dashboards and alerts (there is no collector or backend chosen), metrics, Langfuse.

**Not done:** the evaluation suite and nightly judge, the feedback endpoint for messages, security headers and an
SSRF allow-list review, secret scanning, a load test, a runbook, the production deployment and rollback rehearsal,
retention jobs, and limits on concurrent streams.

**Original scope:**

- Full eval suite (deterministic every run, judge nightly), published results, feedback endpoint feeding new
  cases.
- Security pass: rate limits, headers, CORS, SSRF allow-list review, dependency and image scanning, secrets
  scanning, prompt-injection cases in the suite.
- Observability: dashboards, alerts, `docs/runbook.md`.
- Load test: concurrent SSE streams, run recovery after a restart, provider outage drills.
- Production deployment on Render: release-step migrations, staging smoke test (health plus one plan with fake
  providers and fake LLM), manual promotion, rollback rehearsal.
- Retention jobs: prune `run_events`, expire guests, enforce limits.

**Done when:** the runbook covers every alert; a restart during a run is recoverable; the nightly suite is green
for a week; deletion (`DELETE /v1/me`) is verified end to end.

## P6: Providers and extras (M to L)

- Replace public services with self-hosted or keyed ones (see the providers table in the backend doc); pick each
  after checking terms, quotas and licences.
- Real hotel rates (set `price_is_guess = false` only when a provider supplies a rate); train and flight data
  from licensed sources; weather outlook and seasonal warnings; toll data where available.
- City guide stage C and D: a places provider with ratings (top-rated hotels, famous places to eat and shop), an
  events provider, a festival-calendar source for lunar-date festivals, on-demand limited guides for other cities,
  more reviewed cities, and more languages. Provider choices are open decisions in
  [city-guide.md](city-guide.md#12-open-decisions).
- PDF export, place autocomplete, multi-language input, MCP server exposing the tools (stretch).

## UI migration checklist

Do these during P1 and P2, in order. Each step leaves the app working.

1. Add `openapi-typescript` and generate `apps/web/src/api/schema.d.ts` from the exported OpenAPI; CI fails if it
   is stale.
2. Add `src/api/client.ts` (fetch wrapper: bearer token, problem+json parsing, `Idempotency-Key`, retry on
   `429` with `Retry-After`).
3. Replace `auth.ts`: guest bootstrap (`POST /v1/auth/guest`), member sign-in through the identity provider,
   `claim-guest` after sign-in. Remove the local profile dialog or reuse it as a redirect trigger.
4. Replace `storage.ts` with API-backed state. Keep an in-memory cache and optimistic updates for sidebar
   actions (create, rename, delete).
5. Load a chat on open (`GET /v1/chats/{id}`, messages page); load artifacts lazily when a card is opened.
6. Replace the expenses state with the REST endpoints; refresh from `expense.logged` events and from each
   mutation's returned summary.
7. Implement `HttpPlanner` (fetch-based SSE reader with `Last-Event-ID`, cancel on chat switch, resume after
   refresh using the stored run id).
8. Rename plan fields to the API's `snake_case` (mapping in
   [api-contracts.md](api-contracts.md#appendix-a-ui-field-mapping)).
9. Add the UI states the backend introduces: `awaiting_input`, `budget_exhausted`, `rate_limited`,
   `provider_unavailable`, stale version conflicts.
10. Remove browser provider code (`geo.ts`, `route/plan.ts`, `route/costs.ts`) once the HTTP path is proven; keep
    them as test fixtures for parity checks.
11. In P4, replace `guides.ts` with `GET /v1/cities/{id}/guide` and `GET /v1/chats/{id}/guides`. Map the prototype
    guide fields (`sources` to `citations`, numeric `refs` to citation ids; see Appendix A of the contracts), keep
    `GuideView` and the chat guide card, and show review status and "limited" or "generating" states.

## Cross-cutting definition of done

- Domain and service code has unit and property tests; adapters have recorded contract tests.
- New endpoints appear in OpenAPI with examples; the generated TypeScript types are committed.
- New AI behaviour ships with eval cases and a fallback.
- Docs stay in sync: the inventory, contracts and ADRs are updated in the same pull request.
- `ruff`, `mypy --strict`, the test suite and the contract-drift check pass in CI.

## Dependencies to add (versions chosen at implementation time)

`sqlalchemy[asyncio]`, `asyncpg`, `alembic`, `redis`, `httpx`, `tenacity`, `aiolimiter`, `structlog`,
`opentelemetry-*`, `pyjwt[crypto]`, `langgraph`, `langgraph-checkpoint-postgres`, `langchain-anthropic`,
`langfuse`. Dev: `pytest-asyncio`, `hypothesis`, `respx`, `testcontainers`, `pip-audit`, `bandit`. For guides: the
`pgvector` PostgreSQL extension and its Python client, plus an embedding model (configured, not hard-coded).

## Risks and mitigations

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Free provider terms or quotas block production use | Plans fail or the service is blocked | Self-host or buy keyed access in P6; the adapters and caches isolate the change; request-level caching reduces volume now |
| No open source for real train and flight fares | Options stay estimates | Label estimates everywhere; evaluate licensed data as a business decision; never present a guess as a quote |
| Cultural, religious or historical errors in guides | Loss of trust, offence | Citations required, attributed wording, human review of launch cities, report-an-issue flow, fast unpublish |
| Ratings or events data not licensable for display | Guide lacks live sections | Curated lists without ratings as the fallback; provider choice decided before stage C |
| Hotel prices unavailable | Cost totals are rough | `price_is_guess` flag, visible assumptions, user hotel budget preference |
| Wikipedia favours famous places | Plans miss local gems | Add OpenTripMap or curated lists; let the user pick stops (P4) |
| LLM cost or latency grows | Slow or expensive runs | Fast model, prompt and provider-result caching, budgets, incremental re-planning, measured cost per run |
| Prompt injection through tool text | Wrong stops or leaked behaviour | Delimited, truncated tool text; id-only ranking; number check; no write tools for the model; injection eval cases |
| SSE is cut by an intermediary | Lost progress | Persisted events, `Last-Event-ID` resume, keep-alives, polling fallback via `GET .../runs/{id}` |
| Large artifacts slow the UI | Heavy payloads | gzip, ETags, fetch on demand, option to move geometry to a side table |
| Scope creep before the core is proven | Delays | Phases are ordered by risk; P2 exit criteria must pass before P3 starts |

## First pull requests

1. `core/config.py`, logging, `/readyz`, error `code` field, and OpenAPI export with the drift check.
2. Alembic baseline and the `users`, `chats`, `messages` repositories with testcontainers tests.
3. Auth: JWKS verification, guest tokens, `GET /v1/me`.
4. Chats and messages endpoints with tenant-isolation tests.
5. Expenses domain, repository and endpoints.
6. UI: generated types and the API client; guest bootstrap; sidebar on the API.

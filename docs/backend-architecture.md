# Backend architecture

How the FastAPI service is structured, what it stores, how a planning run executes and streams, and
how it is secured, observed and deployed. It follows the layering rules in `claude.md` and the
decisions in [ADR 0002](adr/0002-chat-first-api.md) and [ADR 0003](adr/0003-deterministic-core-llm-edges.md).
The AI layer is in [ai-architecture.md](ai-architecture.md).

## 1. Goals and non-goals

**Goals**

- Serve every endpoint in [api-inventory.md](api-inventory.md), with the contracts in
  [api-contracts.md](api-contracts.md).
- Produce plans whose every fact traces to a tool result, and that the domain model has validated.
- Survive a browser refresh, a dropped connection, or a server restart in the middle of planning.
- Degrade gracefully: a provider outage yields a partial plan with a visible warning, not an error.
- Keep provider choices swappable without touching domain or application code.

**Non-goals (for now)**

- Booking or payments. Pathik plans and estimates; it does not sell tickets or rooms.
- Real-time collaboration on one chat.
- Native mobile clients (the API does not preclude them).

## 2. System context

```mermaid
flowchart LR
  user([Traveller]) --> web[Web app<br/>React + Vite]
  web -->|REST + SSE| api[Pathik API<br/>FastAPI]
  web -->|sign in| idp[(Identity provider)]
  api -->|verify JWT via JWKS| idp
  api --> pg[(PostgreSQL 16)]
  api --> redis[(Redis 7)]
  api -->|tool calls| prov[Geo providers<br/>geocode, routing, places,<br/>hotels, fares, weather]
  api -->|structured calls| llm[LLM API]
  api -->|traces| obs[OpenTelemetry + Langfuse]
  web -.->|map tiles| tiles[(OSM tile server)]
```

The browser never calls a data provider or the LLM. It talks only to the API (and loads map tiles).

## 3. Runtime view

One deployable API service, plus managed PostgreSQL and Redis (see ADR 0001). The API process hosts:

- the HTTP layer (routers, auth, middleware),
- the **run manager** that executes planner graphs as background `asyncio` tasks, and
- provider adapters with shared `httpx` clients.

```mermaid
flowchart TB
  subgraph api[API process]
    http[Routers + middleware] --> uc[Application services]
    uc --> graph[Planner graph<br/>LangGraph]
    uc --> repo[Repositories]
    graph --> tools[Tools<br/>thin wrappers over ports]
    tools --> adapters[Provider adapters<br/>cache, limiter, retry]
    rm[Run manager<br/>tasks, events, cancel] --> graph
    http --> rm
  end
  repo --> pg[(PostgreSQL)]
  adapters --> redis[(Redis cache)]
  rm --> redis
  rm --> pg
```

A separate worker process is not needed at first: runs are I/O bound. The run manager is written
against ports (`EventBus`, `RunStore`), so moving it to a worker later is a deployment change.

## 4. Layers and package layout

Rules: `domain` imports nothing from other layers or frameworks. `application` depends on ports, never
on concrete adapters. Adapters are wired in one composition root with FastAPI dependency injection.

```
apps/api/src/pathik/
  domain/                      # pure Python, no I/O
    itinerary.py               # exists: Stop, Leg, ItineraryDay, Itinerary and their validators
    planning_rules.py          # exists: split_route_into_days
    requirements.py            # Requirements, Preferences, defaults and bounds
    costs.py                   # fuel, toll, hotel, food, fare and total arithmetic
    expenses.py                # categories, classification rules, summaries
  application/
    ports.py                   # exists (Geocoder, Router, PlacesProvider); add HotelsProvider,
                               # FaresProvider, WeatherProvider, EventsProvider, FestivalCalendar,
                               # KnowledgeBase, EventBus, Clock, IdGenerator
    services/
      plan_trip.py             # deterministic planner: route, night stops, days, costs
      compare_modes.py         # road / train / flight comparison
      night_stops.py           # candidate scoring and hotel check
      guides.py                # city guides: retrieve, assemble, validate, serve (see city-guide.md)
      chats.py  expenses.py  artifacts.py  preferences.py
    graph/                     # LangGraph: state.py, nodes/, builder.py (see ai-architecture.md)
    runs/                      # manager.py, events.py, recovery.py
  adapters/
    providers/                 # nominatim.py, osrm.py, wikipedia.py, ... one file per provider
    cache_redis.py  limiter.py
    repo_postgres/             # SQLAlchemy models and repositories
    llm_anthropic.py           # model binding used by graph nodes only
    auth_jwt.py                # JWKS verification and guest token issuing
  api/
    routers/                   # health, me, chats, messages, runs, artifacts, expenses, feedback
    deps.py  errors.py  sse.py  middleware.py
  core/                        # config.py, logging.py, telemetry.py, errors.py
  prompts/                     # versioned prompt files (see ai-architecture.md)
```

### 4.1 Porting map from the prototype

The UI prototype is the working reference for behaviour. Each piece moves as follows.

| Prototype (`apps/web/src`) | Backend home | Notes |
| --- | --- | --- |
| `geo.ts` geocode, reverse, hotels, Wikipedia, OSRM | `adapters/providers/*` behind ports | Add cache, rate limits, retries, and a stable `source_id` per result |
| `route/plan.ts` night anchors, day building, leg routing | `application/services/plan_trip.py`, `night_stops.py` | Uses `split_route_into_days` for the daily limit; the candidate scoring and hotel check carry over |
| `route/costs.ts` | `domain/costs.py`, `services/compare_modes.py` | Pure functions, property-tested |
| `route/parse.ts` | `application/parsing.py` | Becomes the **fallback** parser when the LLM is unavailable |
| `expenses.ts` | `domain/expenses.py` | Same categories and keyword rules; the LLM extracts, rules classify |
| `planner.ts` reply text | `graph/nodes/narrate.py` plus a template fallback | Template text is the offline fallback |
| `guides.ts` hand-written Varanasi and Jaipur guides | `services/guides.py` over the knowledge base | Same shape (`CityGuide`), but built from cited passages and reviewed ([city-guide.md](city-guide.md)) |
| `storage.ts`, `auth.ts` | `adapters/repo_postgres`, `auth_jwt.py` | `localStorage` stores are replaced by the API |

## 5. Data model (PostgreSQL)

SQLAlchemy 2 async with asyncpg; Alembic migrations run as a release step. All primary keys are
prefixed text ids (`chat_…`). Every user-owned table carries `user_id` or joins to one.

| Table | Key columns | Notes |
| --- | --- | --- |
| `users` | `id`, `kind` (`guest`/`member`), `external_subject` (unique, nullable), `name`, `email`, `created_at`, `last_seen_at` | `external_subject` is the identity provider's `sub` |
| `preferences` | `user_id` (pk), `data` jsonb, `updated_at` | Validated against `Preferences` |
| `chats` | `id`, `user_id`, `title`, `active_artifact_id`, `budget_paise`, `created_at`, `updated_at` | Index `(user_id, updated_at)`; title search is a case-insensitive `LIKE` for now (`pg_trgm` later) |
| `messages` | `id`, `chat_id`, `role`, `text`, `status`, `steps` jsonb, `artifact_id`, `expense_card` jsonb, `run_id`, `feedback`, `created_at` | Index `(chat_id, created_at)` |
| `runs` | `id`, `chat_id`, `message_id`, `status`, `started_at`, `finished_at`, `last_seq`, `pending_interrupt` jsonb, `usage` jsonb, `error` jsonb, `heartbeat_at` | Partial unique index: one active run per chat |
| `run_events` | `run_id`, `seq`, `type`, `data` jsonb, `created_at` | Primary key `(run_id, seq)`; pruned after 14 days |
| `artifacts` | `id`, `chat_id`, `parent_id`, `kind`, `version`, `title`, `requirements` jsonb, `itinerary` jsonb, `validation` jsonb, `extras` jsonb, `provenance` jsonb, `created_at` | Immutable; edits create a new row. A week-long trip is about 100 KB (leg geometry dominates) |
| `expenses` | `id`, `chat_id`, `amount_paise` bigint, `category`, `note`, `day`, `source`, `created_at` | Money is stored as integer paise (the API converts to rupees), so totals are exact and portable across SQLite and PostgreSQL. Index `(chat_id, created_at)` |
| `feedback` | `message_id`, `user_id`, `rating`, `reason`, `comment`, `created_at` | Feeds the eval set |
| `idempotency_keys` | `key`, `user_id`, `route`, `request_hash`, `response_status`, `response_body`, `created_at` | 24 h TTL |
| `cities` | `id`, `name`, `region`, `aliases` text[], `lat`, `lon`, `guide_status` | Shared reference data; `pg_trgm` index on names and aliases |
| `guide_passages` | `id`, `city_id`, `theme`, `text`, `source_url`, `publisher`, `license`, `retrieved_at`, `embedding` vector | pgvector index; theme is one of overview, textiles, food, architecture, jewellery_crafts, history, faith, shopping, events, tips |
| `city_guides` | `city_id`, `language`, `status`, `body` jsonb (`CityGuide`), `review_status`, `reviewer`, `reviewed_at`, `generated_at`, `expires_at` | One published row per city and language; previous versions kept for audit |
| `guide_reports` | `id`, `city_id`, `item_name`, `issue`, `comment`, `user_id`, `created_at`, `resolved_at` | Feeds the reviewer queue |
| `deletion_log` | `user_id`, `deleted_at` | Only id and time, for audit |
| LangGraph checkpoint tables | managed by `langgraph-checkpoint-postgres` | `thread_id = chat_id`; deleted with the chat |

Design choices:

- **Artifacts are immutable** so a message always shows exactly what the user saw, and edits form a
  version chain via `parent_id`.
- **JSONB for the plan body** because the schema is owned by Pydantic models; relational columns are
  kept only for what is queried (`kind`, `version`, `chat_id`).
- **Geometry stays in the artifact.** If size becomes a problem, move leg geometry to a compressed
  side table keyed by artifact id without changing the API.
- **Soft limits:** 40 chats per guest, 1,000 expenses per chat, artifacts kept for the life of the chat.

## 6. Run execution and streaming

A **run** is one execution of the planner graph for one user message.

```mermaid
sequenceDiagram
  participant UI
  participant API as API router
  participant RM as Run manager
  participant G as Planner graph
  participant DB as PostgreSQL
  participant R as Redis stream

  UI->>API: POST /chats/{id}/messages
  API->>DB: insert user + assistant message, run (queued)
  API->>RM: start(run)
  API-->>UI: 202 {run_id, events_url}
  UI->>API: GET /runs/{run_id}/events
  RM->>G: invoke(thread_id=chat_id)
  loop each step
    G->>RM: event (step, text, artifact...)
    RM->>DB: insert run_events (seq)
    RM->>R: XADD run:{id}
    R-->>API: tail
    API-->>UI: SSE event
  end
  G->>DB: save artifact, update message
  RM->>DB: run completed
  API-->>UI: run.completed
```

Rules:

1. **Persist first, then publish.** Each event gets the next `seq`, is written to `run_events`, then
   pushed to the Redis stream. A client that reconnects with `Last-Event-ID` is served from
   PostgreSQL for `seq > id`, then switched to the live stream. No event is lost or duplicated.
2. **One active run per chat** (partial unique index). A second message returns `409 run_in_progress`.
3. **Cancel** sets a flag in Redis and cancels the `asyncio` task at the next await point. Partial
   results are kept, the message is marked `cancelled`, and the `run.completed` event says so.
4. **Interrupts** (clarify, options, approval) end the stream step with `run.completed` status
   `awaiting_input`. The graph state is in the LangGraph checkpoint, so the run survives a restart.
   `POST .../resume` continues from the checkpoint.
5. **Heartbeat and recovery.** A running task updates `heartbeat_at` every 10 s. At startup and every
   minute a sweeper marks runs with a stale heartbeat as `failed` (`run_interrupted`) so the chat is
   unblocked. The user can resend the message; completed tool results are cached, so it is fast.
6. **Back-pressure and limits.** A semaphore caps concurrent runs per instance; per user, at most 3
   running at once. Over the cap the API returns `429`.
7. **Keep-alive.** A comment line is written every 15 s so intermediaries do not close idle streams.
   Check the hosting platform's idle timeout during deployment (ADR 0001 target is Render).
8. **Budgets.** Each run has hard caps on LLM calls, tokens and tool calls. Hitting a cap ends the run
   with `budget_exhausted`, saving whatever was completed and telling the user in plain language.

## 7. Providers and resilience

Tools are thin wrappers over ports; adapters hold everything provider-specific. The prototype uses free
public services directly from the browser. **Those are acceptable for development only.** Their usage
policies restrict heavy or commercial use, so production needs self-hosted or keyed services. Check
each provider's current terms, quotas and licence before adopting it.

| Capability | Prototype today | Production target (to evaluate) | Fallback when down |
| --- | --- | --- | --- |
| Geocode and reverse | Nominatim public server (1 request/s) | Self-hosted Nominatim or Photon, or a commercial geocoder | Cached result, then ask the user to rephrase |
| Road routing | OSRM public demo | Self-hosted OSRM or Valhalla with an India extract, or OpenRouteService / a commercial router | Straight-line estimate with a visible warning (road mode refuses to plan) |
| Places to visit | Wikipedia geosearch (descriptions, notability) | Wikipedia plus OpenTripMap or a self-hosted Overpass | Fewer places, with a warning |
| Hotels | OpenStreetMap hotel names; prices guessed from stars | A hotels or places provider that returns rates; partner APIs need approval | Names only, `price_is_guess = true` |
| Train options | Distance-based estimate | A licensed rail data source. There is no open official fares API, so treat this as a vendor decision | Estimate, labelled |
| Flight options | Distance-based estimate | A flight search API (for example a self-service GDS API); availability and terms change | Estimate, labelled |
| Weather | Not used | Open-Meteo or a commercial feed (check licence) | Skip the weather check, add a warning |
| Places with ratings (top-rated hotels, famous restaurants and shops) | Not used | A places or reviews provider that returns ratings and review counts under a licence that allows display. Never scrape review sites | Show names from curated lists without ratings |
| Events | Not used | An events provider, or a search tool whose results are cited and kept `verified: false` | Omit the events section, or show only recurring events from the curated calendar |
| Festival dates (lunar calendar) | Typical month in text only | A festival-calendar source or library that computes dates per year | Show "date varies" with no exact date |
| Craft protection (GI) and cultural text | Hand-written prototype guides | Knowledge base from Wikipedia, Wikivoyage, the GI list and reviewed curated notes (see [city-guide.md](city-guide.md)) | A limited guide marked unreviewed |
| Tolls | A flat per-km estimate | Toll data from the routing provider where available | Estimate, labelled |
| Fuel price | User preference with a default | Optional price feed | Default, labelled |

Adapter standards (all adapters):

- **Timeouts** on every call (connect 3 s, total 10–25 s depending on provider) and a shared
  `httpx.AsyncClient` with connection limits.
- **Retries** with `tenacity`: exponential backoff with jitter, only for idempotent calls and for
  `429`/`5xx`/timeouts, honouring `Retry-After`. Always send the provider's required identification
  (for example the `Api-User-Agent` header Wikimedia asks for; the prototype was throttled until it did).
- **Rate limiting** with `aiolimiter` (Nominatim at 1 request/s) and a Redis token bucket when more than
  one instance shares a quota.
- **Circuit breaker** per provider: open after repeated failures, probe after a cool-down; an open
  breaker makes the tool fail fast so the plan degrades instead of stalling.
- **Caching** in Redis (below), plus request coalescing so concurrent identical calls make one request.
- **Allow-listed hosts** only (SSRF safety). URLs are built from config, never from user input.
- **Stable `source_id`** for every result (`provider:kind:id`), which is what plans cite.

| Cache key | TTL | Notes |
| --- | --- | --- |
| `geocode:{provider}:{hash(query)}` | 30 days | Negative results cached for 1 hour |
| `route:{provider}:{hash(coords)}` | 24 hours | Geometry stored compressed |
| `places:{geohash5}` | 7 days | One entry per 5-character geohash cell |
| `hotels:{geohash5}` | 7 days | |
| `weather:{geohash4}:{date}` | 1 hour | |
| `guide:{city_id}:{lang}` | 30 days | Published guide body; invalidated on publish |
| `events:{city_id}:{start}:{end}` | 1 day | Live events and calendar dates |
| `ratings:{provider}:{place_id}` | 7 days | Ratings and open status; always stored with the fetch date |
| `rl:{scope}:{id}` | window | Rate-limit counters |
| `run:{run_id}:events` | 1 hour | Redis stream, trimmed by length |
| `chat:{chat_id}:active_run` | run lifetime | Lock for the one-run rule |

## 8. Authentication and multi-tenancy

- **Members** sign in through a managed identity provider (Clerk, Auth0, or self-hosted Keycloak; the
  choice is a product decision, not an architecture one). The UI redirects to it and receives a JWT.
  The API verifies the signature through the provider's JWKS (cached), the issuer, the audience and
  the expiry. `sub` maps to `users.external_subject`; the user row is created on first sight.
- **Guests** get an API-issued JWT (`kind=guest`, 30 days) from `POST /v1/auth/guest`, signed with a
  server secret. `POST /v1/me/claim-guest` moves a guest's data to the member after sign-in.
- The API holds **no passwords**. There is no `/login` endpoint.
- **Tenant isolation:** every repository method takes the user id and filters on it, and another user's
  resource always returns `404`. As defence in depth, PostgreSQL row-level security is enabled with
  `SET LOCAL app.user_id` per request.
- **Stream tokens** are single-use, 60-second, run-scoped, and accepted only by the events endpoint.

## 9. Security

| Area | Control |
| --- | --- |
| Input | Pydantic validation, length limits (message 4,000 chars), body limit 256 KB, strict enums |
| Abuse | Per-user and per-IP limits (Redis), tighter on `POST .../messages` and `POST /v1/auth/guest`; per-run and monthly LLM budgets |
| Transport | HTTPS only, HSTS, CORS allow-list, security headers, request id on every response |
| Outbound | Allow-listed provider hosts, timeouts everywhere, no user-controlled URLs |
| Prompt injection | Tool output is delimited and treated as data; it cannot change tools, budgets or permissions ([ai-architecture.md](ai-architecture.md#7-safety-and-grounding)) |
| Secrets | Environment or secret manager only; `.env.example` committed, `.env` ignored; Gitleaks in CI |
| Data | Encryption at rest from the managed database; deletion via `DELETE /v1/me`; logs avoid message bodies and PII |
| Supply chain | `pip-audit`, `bandit`, Trivy on images, Dependabot |
| Errors | RFC 7807 problems that never include stack traces or provider internals |

## 10. Observability

- **Logs:** structured JSON via `structlog` with `request_id`, `user_id` (hashed), `chat_id`, `run_id`,
  node, tool, latency, cache hit, tokens. Message text is not logged.
- **Traces:** OpenTelemetry spans per request, run, graph node and tool call. Langfuse (or LangSmith)
  records every LLM call with prompt version, tokens and cost, linked to the trace id.
- **Metrics:** request latency, run duration and success rate, time to first event, tool error rate
  per provider, cache hit rate, replan rate, tokens and cost per run, active runs, SSE connections.
- **Alerts** (to be written into `docs/runbook.md`): provider breaker open, run failure rate, p95 time
  to first event, token spend spikes, database or Redis unreadiness.
- **Health:** `/healthz` for liveness, `/readyz` for PostgreSQL and Redis.

## 11. Configuration

Settings come from `pydantic-settings`. Model names and limits are configuration, never hard-coded.

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL`, `REDIS_URL` | Data stores |
| `CORS_ORIGINS` | Allowed UI origins |
| `AUTH_ISSUER`, `AUTH_AUDIENCE`, `AUTH_JWKS_URL` | Member token verification |
| `GUEST_JWT_SECRET`, `GUEST_TOKEN_DAYS` | Guest token signing |
| `ANTHROPIC_API_KEY`, `MODEL_PLANNER`, `MODEL_FAST` | LLM access and role-to-model mapping |
| `NOMINATIM_URL`, `OSRM_URL`, `WIKIPEDIA_API_URL`, `HOTELS_PROVIDER`, `FARES_PROVIDER`, `WEATHER_PROVIDER` | Provider endpoints and selection |
| `RATINGS_PROVIDER`, `EVENTS_PROVIDER`, `CALENDAR_PROVIDER`, `EMBEDDING_MODEL`, `GUIDE_TTL_DAYS` | City guide inputs (see [city-guide.md](city-guide.md)) |
| `PROVIDER_KEYS__*` | Per-provider API keys |
| `RUN_MAX_LLM_CALLS`, `RUN_MAX_TOOL_CALLS`, `RUN_MAX_TOKENS`, `USER_MONTHLY_TOKEN_BUDGET` | Budgets |
| `RATE_LIMIT_ENABLED`, `RATE_LIMIT_IP_PER_MINUTE`, `RATE_LIMIT_USER_PER_MINUTE`, `RATE_LIMIT_MESSAGES_PER_MINUTE`, `RATE_LIMIT_MESSAGES_PER_DAY`, `RATE_LIMIT_GUEST_SIGNUPS_PER_HOUR`, `RATE_LIMIT_GUIDE_REPORTS_PER_DAY`, `TRUSTED_PROXY_HOPS` | Rate limits (built). `REDIS_URL` shares the counters between instances. Set `TRUSTED_PROXY_HOPS` to the number of reverse proxies in front of the API (1 on Render) so the client address is read from `X-Forwarded-For`; leave it 0 otherwise, or a caller could pick its own address |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS`, `OTEL_SERVICE_NAME`, `OTEL_SAMPLE_RATIO`, `OTEL_TRACES_CONSOLE` | Tracing (built; off until an endpoint is set) |
| `LANGFUSE_*` | Model-call telemetry (not built) |
| `GUIDES_PUBLISHED_DIR`, `WIKIVOYAGE_URL` | City guide pipeline: where published guides are read from, and the Wikivoyage endpoint |
| `ENVIRONMENT`, `LOG_LEVEL` | Runtime |

## 12. Deployment

Per [ADR 0001](adr/0001-deployment-target.md): Render web service for the API container, managed
PostgreSQL and Redis. The container stays portable.

- **Image:** multi-stage build with `uv sync --frozen --no-dev`, slim base, non-root user, health check
  on `/healthz`, tagged with the git SHA.
- **Release:** `alembic upgrade head` runs as a release step before traffic shifts; migrations must be
  backward compatible for one release (expand, then contract) to allow zero-downtime rollout.
- **Environments:** staging deploys automatically from `main`, runs a smoke test (health plus one plan
  with fake providers and a fake LLM), then production is promoted by manual approval.
- **Web app:** built with Vite and served as static files (CDN or Render static site); API reachable at
  a stable origin, with CORS configured.
- **Scaling:** stateless API instances behind the platform load balancer. Because events are in
  PostgreSQL and Redis, any instance can serve any run's stream. Scale on CPU and open connections.
- **Rollback:** redeploy the previous image; the expand/contract rule keeps the schema compatible.

## 13. Testing strategy

| Level | What | Tools |
| --- | --- | --- |
| Unit | Domain rules, costs, day splitting, expense classification, parsers | `pytest`, `hypothesis` (for example, the sum of a day's legs never exceeds the limit; costs are monotonic in distance) |
| Adapter contract | Recorded real responses replayed; one scheduled live check per provider | `respx`, VCR-style fixtures |
| Service | Planner with fake adapters: night stops, multi-city routes, degradation paths | `pytest-asyncio` |
| Integration | Real PostgreSQL and Redis; repositories, migrations, idempotency, run events and resume | `testcontainers` |
| API | Every endpoint against the contract; SSE replay with `Last-Event-ID`; cancel; one-run rule | `httpx.AsyncClient` |
| Graph | Interrupt and resume, replan loop, budget exhaustion, with a deterministic fake chat model | LangGraph test harness |
| End to end | Plan, open a trip, edit, log an expense, switch chats, using fake providers and fake LLM | Playwright |
| Contract drift | Exported OpenAPI must match the checked-in schema and the generated TypeScript types | CI step |

CI never calls live providers or the real LLM; those run in the nightly job.

## 14. Failure modes

| Failure | Behaviour |
| --- | --- |
| Geocoder down, place cached | Plan continues from cache |
| Geocoder down, no cache | `provider_unavailable` for that place; the reply asks the user to try again |
| Router down (road mode) | Plan stops with a clear message; no invented distances |
| Router down (train/flight) | Straight-line distance with a warning |
| Places or hotels provider down | Plan without them, with a warning and `price_is_guess` kept true |
| LLM down or over budget | Rule-based parser and template narration; same structured plan |
| Client disconnects | The run continues; the client resumes from `Last-Event-ID` |
| API instance restarts mid-run | Sweeper fails the run; the user resends and cached tool results make it fast. Runs waiting on an interrupt are unaffected |
| Database down | `/readyz` fails; requests return `503` with `Retry-After` |
| Validation fails after assembly | Errors go back to the planner (max 2 retries), then a partial result with warnings |
| Guide source or provider down | Serve the published guide without the live sections (events, ratings); mark them unavailable |
| Guide item fails the citation validator | The item is dropped; an empty section is omitted, never padded |

## 15. Background jobs

| Job | Schedule | Does |
| --- | --- | --- |
| Knowledge-base refresh | Monthly | Re-fetch sources, re-chunk and re-embed, flag changed passages for review |
| Guide expiry sweep | Daily | Rebuild draft guides past `expires_at`; reviewed guides stay live until a reviewer approves the new draft |
| Events and ratings refresh | Daily, weekly | Refresh live sections for cities with recent traffic |
| `run_events` pruning, guest expiry, idempotency cleanup | Daily | Retention rules from section 5 |

Jobs run as scheduled tasks on the same container image (a separate entry point), not inside request
handlers. Reviewer and publishing tools are internal-only endpoints behind a separate role.

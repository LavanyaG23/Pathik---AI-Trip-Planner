# Pathik

Pathik is an AI trip planner for India. You describe a trip in a chat ("Plan a trip from Raipur to Varanasi by
road for 7 days and include must-visit stops", "Plan my trip from Raipur to Jaipur and back to Delhi") and the app
works out the route, the days, the night stops, the hotels, the sights and what it will cost, then keeps your
expenses and tells you what each city is known for.

The design rule is that **code produces the facts and the language model only handles language**. Distances come
from a routing service, costs from formulas, places from map data, and every plan is checked by a strict itinerary
model before it is shown. A model, when configured, classifies a message, fills in a structured request, or
rewords a reply, and a reworded reply that introduces any number is thrown away. With no model key, everything
still works.

**Status:** the web app, the API, the planner, the conversation graph, expenses, city guides and the guide-building
pipeline are built and tested. Not yet done: real member sign-in (guests only), reviewed city guides, live
events/ratings/weather, live train and flight fares (they are estimates), the nightly evaluation suite, and a
production deployment. See [`docs/build-plan.md`](docs/build-plan.md) for the phase-by-phase status.

## Contents

[Tech stack](#tech-stack) · [Architecture](#architecture) · [Start the backend and the UI](#start-the-backend-and-the-ui) ·
[Infrastructure setup](#infrastructure-setup) · [Evaluation setup for the agent](#evaluation-setup-for-the-agent) ·
[Backend details](#backend-details) · [Web UI](#web-ui) · [Documentation](#documentation)

## Tech stack

| Layer | Technology | Used for |
| --- | --- | --- |
| **UI** | React 18, TypeScript 5, Vite 5 | Single-page chat app (`apps/web`) |
| | Leaflet with OpenStreetMap tiles, lucide-react | Route map and icons |
| | `openapi-typescript` | TypeScript types generated from the API contract |
| | `fetch` with a hand-written client, Server-Sent Events | REST calls and live plan streaming (`src/client.ts`) |
| **Backend** | Python 3.12, FastAPI, Uvicorn | HTTP API, SSE streaming (`apps/api`) |
| | Pydantic v2, pydantic-settings | Strict domain models, request and response schemas, configuration |
| | SQLAlchemy 2 (async), Alembic | Persistence and migrations |
| | SQLite (aiosqlite) for development and tests, PostgreSQL (asyncpg) for deployment | Database |
| | Redis (`redis-py`) | Shared rate-limit counters (optional) |
| | httpx, `truststore` | Calls to map services, with a retry, cache and circuit-breaker wrapper |
| | PyJWT | Guest tokens issued by the API; member tokens verified against an external identity provider |
| | structlog, OpenTelemetry (FastAPI, httpx and SQLAlchemy instrumentation, OTLP/HTTP exporter) | Structured logs and tracing |
| **AI** | LangGraph 1.x | Conversation graph with a pause-and-resume "clarify" step, checkpointed per chat (SQLite or PostgreSQL) |
| | Anthropic Claude through the `anthropic` SDK (default `claude-haiku-4-5` for all roles; set `MODEL_FAST` and `MODEL_PLANNER` to override) | Action routing, direct general answers, request parsing, narration, expense extraction. Optional |
| | Versioned prompt files (`apps/api/src/pathik/prompts/<name>/vN.md`) | Prompts as code |
| | LLM action routing first, deterministic fallback | Free-text messages select an allow-listed action when the model is available; rule parsing remains as fallback |
| **Data sources** | Nominatim (geocoding and hotels), OSRM (routes), Wikipedia (sights, guides), Wikivoyage (guides), OpenStreetMap + Wikidata (Hindu sacred sites) | Public and keyless, used from the API only |
| **Quality** | pytest, pytest-asyncio, fakeredis, coverage (85% floor), ruff, mypy `--strict` | Tests and static checks |
| **Delivery** | GitHub Actions, Docker, Docker Compose | CI, image, local PostgreSQL and Redis |

There is no vector database and no agent framework beyond LangGraph. The guide pipeline puts whole source pages
into one prompt rather than searching embeddings.

## Architecture

### System overview

```mermaid
flowchart LR
  user([Traveller]) --> web["React + Vite single-page app"]
  web -- "REST and SSE under /v1" --> api["FastAPI API"]
  api --> db[("SQLite (dev)<br/>PostgreSQL (deploy)")]
  api -. "rate-limit counters" .-> redis[("Redis (optional)")]
  api -. "language only, optional" .-> llm["Anthropic Claude"]
  api --> geo["Nominatim, OSRM, Wikipedia"]
  api -. "OTLP traces" .-> otel[("Trace backend (optional)")]
  api --> guides[("Published city guides<br/>(JSON files)")]
  cli["Guide pipeline CLI"] --> wiki["Wikipedia, Wikivoyage"]
  cli -. "drafts with" .-> llm
  cli --> guides
```

### UI architecture

The browser never calls the map services to plan a trip. It sends the message to the API, follows the run over SSE
and renders what comes back. A small in-browser planner is kept only as an offline fallback.

```mermaid
flowchart TB
  subgraph Browser["apps/web/src"]
    App["App.tsx<br/>state and orchestration"]
    Sidebar["Sidebar<br/>history, new chat, profile"]
    Chat["Chat: MessageView, ClarifyForm, Composer"]
    Panel["ArtifactPanel<br/>Trip, Costs, Options, Guide, Expenses"]
    Map["MapView (Leaflet)"]
    Export["export.ts<br/>download or print as HTML"]
    Client["client.ts<br/>typed fetch + SSE, guest token"]
    Mapper["apiPlan.ts<br/>API payloads to view models"]
    Work["workspace.ts + storage.ts<br/>boot, history rebuild, local cache"]
    Local["planner.ts, geo.ts, route/*<br/>offline fallback only"]
  end
  App --> Sidebar & Chat & Panel
  Panel --> Map
  Panel --> Export
  App --> Client
  Client --> Mapper
  App --> Work
  App -. "API unreachable" .-> Local
  Client -- "/v1 via Vite proxy" --> API["FastAPI"]
```

- **State** lives in `App.tsx`. Chats, messages, plans and expenses are stored on the server and rebuilt from it, so a
  chat opens the same in another browser. `localStorage` keeps the guest token and a transcript cache.
- **Streaming:** `followRun` reads the run's event stream (`step`, `text.delta`, `artifact`, `interrupt.clarify`,
  `expense.logged`, `guide`) and can reattach after a refresh with the last event id.
- **Editing a plan** (remove a place, use another hotel) sends `PATCH /v1/artifacts/{id}` and shows the new version.
- **Contract:** `src/api-schema.d.ts` is generated from `apps/api/openapi.json`; CI fails if they drift.

### Backend architecture

```mermaid
flowchart TB
  subgraph HTTP["api/ — FastAPI"]
    MW["Middleware: CORS, request id, rate limit, tracing"]
    R["Routers: chats, runs and SSE, artifacts, expenses, guides, me, health"]
  end
  subgraph App["application/ — use cases"]
    Svc["Services: runs, edits, artifacts, chats, expenses, accounts"]
    Graph["LangGraph conversation graph"]
    Planner["route_planner.py<br/>deterministic planner"]
    Ports["ports.py: Providers, Geocoder, Router, Places, Hotels<br/>llm.py: Llm port"]
  end
  subgraph Domain["domain/ — pure rules, no I/O"]
    D["Itinerary model, route_request parser, costs,<br/>place_rules, expenses, guides and validator"]
  end
  subgraph Adapters["adapters/ — the outside world"]
    DB["db: SQLAlchemy models, repositories"]
    Prov["providers: Nominatim, OSRM, Wikipedia<br/>cache, retry, circuit breaker"]
    L["llm_anthropic.py"]
    RL["ratelimit.py: memory, Redis"]
    CP["checkpoints.py: LangGraph store"]
  end
  Core["core/: config, logging, tracing, errors"]
  MW --> R --> Svc --> Graph --> Planner
  Graph --> Ports
  Planner --> D
  Svc --> DB
  Ports -. "implemented by" .-> Prov
  Ports -. "implemented by" .-> L
  Graph --> CP
  MW --> RL
  Svc --> Core
```

- **Domain** holds the rules and has no I/O. The `Itinerary` model rejects a plan with an unsourced coordinate, a
  duplicate stop, or a day over the driving limit; money is stored as integer paise.
- **Ports and adapters.** The planner and graph talk to interfaces; the live services, a fake used in tests, and the
  model are adapters behind them.
- **Runs.** A message starts a background run. Everything the run does is written to `run_events` (the SSE event ids
  are row numbers), so a reconnecting client replays what it missed. A heartbeat and a recovery sweeper fail runs
  whose process died, and each chat has at most one active run.
- **Plans are immutable artifacts.** An edit creates a new version and the old one stays readable.

```mermaid
sequenceDiagram
  participant UI as Web app
  participant API as FastAPI
  participant RM as Run manager
  participant G as LangGraph graph
  participant S as Map services
  UI->>API: POST /v1/chats/{id}/messages
  API-->>UI: 202 run_id and events_url
  UI->>API: GET events (SSE, Last-Event-ID)
  API->>RM: start background run
  RM->>G: stream graph
  G->>S: geocode, route, sights, hotels
  G-->>RM: step, artifact, text events
  RM-->>UI: stored and streamed events
  Note over G,UI: a vague request pauses with interrupt.clarify, and POST .../resume continues the same run
  RM-->>UI: run.completed
```

### The agent (LangGraph)

```mermaid
flowchart LR
  S((start)) --> intake
  intake -->|"plan a trip, request understood"| plan_trip
  intake -->|"plan a trip, needs parsing"| parse_request
  intake -->|"log an expense"| expense
  intake -->|"ask about a city"| guide
  intake -->|"anything else"| other
  parse_request -->|"understood"| plan_trip
  parse_request -->|"not understood"| clarify
  clarify -->|"asks a form, then resumes"| clarify
  clarify -->|"answered"| plan_trip
  clarify -->|"asked twice already"| give_up
  parse_request -->|"asked twice already"| give_up
  plan_trip -->|"plan stored"| narrate
  plan_trip -->|"could not plan"| respond
  narrate --> respond
  expense --> respond
  guide --> respond
  other --> respond
  give_up --> respond
  respond --> E((end))
```

| Node | Does | Model use |
| --- | --- | --- |
| `intake` | Routes messages to an answer, trip, expense, guide, or other action | Model selects an allow-listed action first; rules are the fallback |
| `parse_request` | Turns text into a structured trip request, or a patch to the previous one | Rules first; the model returns a validated patch |
| `clarify` | Pauses with a form (`interrupt`), resumes with the answers; at most two rounds | None |
| `plan_trip` | Runs the deterministic planner and stores the plan | None |
| `narrate` | Writes the reply from the plan | Optional reword; discarded if any number is not in the template draft |
| `expense` | Logs, edits or lists expenses | Rules first; the model's amounts must appear in the user's message |
| `guide` | Answers from the city guide with citations | None |
| `respond` | Streams the reply line by line | None |

Each run has a cap on model calls (`LLM_MAX_CALLS_PER_RUN`), and the call count, tokens and prompt versions are
recorded on the run and the plan. More detail is in [`docs/ai-architecture.md`](docs/ai-architecture.md).

## Start the backend and the UI

Open two PowerShell windows at the repository root (the folder that contains `apps`, `docs` and `pyproject.toml`).
You need Python 3.12, [uv](https://docs.astral.sh/uv/) and Node 20.

**1. Backend** (http://localhost:8000)

```powershell
uv sync --extra dev
uv run uvicorn pathik.api.main:app --app-dir apps/api/src --reload --port 8000
```

If `uv` is not on your PATH, run it through Python: `python -m uv sync --extra dev`, then
`.\.venv\Scripts\python -m uvicorn pathik.api.main:app --app-dir apps/api/src --reload --port 8000`.

With no configuration it uses a local SQLite file (`pathik-dev.db`) and creates its tables on startup. Check it with
`http://localhost:8000/healthz`; the interactive docs are at `http://localhost:8000/docs`. If port 8000 is already in
use, an old API process is still running: stop it, or start on another port and pass `API_URL` to the UI.

If your network inspects HTTPS or needs a proxy, set these before starting the backend (the values are examples):

```powershell
$env:PROVIDER_SYSTEM_CERTS = "true"            # trust the operating system's certificates
$env:HTTPS_PROXY = "http://127.0.0.1:10018"    # only if you must go through a proxy
$env:NO_PROXY = "localhost,127.0.0.1"
```

To enable the language model, copy `.env.example` to `.env` at the repository root and set your key:

```dotenv
ANTHROPIC_API_KEY=your-anthropic-api-key
MODEL_FAST=claude-haiku-4-5
MODEL_PLANNER=claude-haiku-4-5
```

`.env` is ignored by Git; do not commit your key. The same key can instead be set in PowerShell
before starting the backend with `$env:ANTHROPIC_API_KEY = "your-anthropic-api-key"`.

**2. Web UI** (http://localhost:5173)

```powershell
cd apps/web
npm install
npm run dev
```

The dev server proxies `/healthz` and `/v1` to `http://localhost:8000`. To use a different API address:
`$env:API_URL = "http://127.0.0.1:8001"; npm run dev`. If port 5173 is busy, Vite picks the next one, and the API's
`CORS_ORIGINS` only allows 5173 by default, so close the other process or add the new origin to `CORS_ORIGINS`.
The header shows "API online" when the backend is reachable.

**Everything in containers** (PostgreSQL, Redis and the API): `docker compose up --build`, then run the UI as above.

**Other commands**

```powershell
uv run pytest                                              # the whole test suite
uv run pytest --cov                                        # with the coverage floor CI uses
uv run ruff check apps/api; uv run mypy                    # lint and strict types
uv run python -m pathik.api.openapi                        # regenerate apps/api/openapi.json
cd apps/web; npm run gen:api; npm run build                # regenerate the TS types, type-check and build
uv run python apps/api/scripts/live_plan.py "Plan a trip from Raipur to Varanasi by road for 7 days"
```

## Infrastructure setup

| Environment | What runs | How |
| --- | --- | --- |
| **Local, minimal** | API and UI on your machine, SQLite file, no Redis, no model | The commands above |
| **Local, full** | API container, PostgreSQL 16, Redis 7 | `docker compose up --build`. The API container applies migrations (`alembic upgrade head`) before serving, and the compose file sets `AUTO_CREATE_SCHEMA=false` and `REDIS_URL`. It has not been run in every environment, so treat it as a starting point |
| **CI** | GitHub Actions, `.github/workflows/ci.yml` | API (ruff, mypy, pytest with coverage), web (type check, build, generated-types drift), migrations up/down/up on PostgreSQL with the API started against PostgreSQL and Redis, image build with a vulnerability scan, `pip-audit` and `npm audit`. The workflow has not yet run on GitHub |
| **Deployment (planned)** | Render web service for the API container, managed PostgreSQL and Redis | [`docs/adr/0001-deployment-target.md`](docs/adr/0001-deployment-target.md). Not deployed. Migrations run as a release step; the container is a slim, non-root Python 3.12 image. The UI builds to static files (`npm run build`, output in `apps/web/dist`); where to host them is not decided |

Key settings, all environment variables or a `.env` file (see
[`docs/backend-architecture.md`](docs/backend-architecture.md#11-configuration) for the full list):

| Variable | Purpose | Default |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite+aiosqlite:///./pathik-dev.db` or `postgresql+asyncpg://user:pass@host/db` | SQLite file |
| `GUEST_JWT_SECRET` | Signs guest tokens. **Required when `ENVIRONMENT=production`** | development value |
| `CORS_ORIGINS` | Allowed UI origins (JSON list) | `localhost:5173`, `127.0.0.1:5173` |
| `REDIS_URL` | Shared rate-limit counters across API instances | unset (counted per instance) |
| `TRUSTED_PROXY_HOPS` | Reverse proxies in front of the API, so the real client address is used | `0` |
| `ANTHROPIC_API_KEY`, `MODEL_FAST`, `MODEL_PLANNER`, `LLM_ENABLED`, `LLM_MAX_CALLS_PER_RUN` | The optional language model | off without a key |
| `CHECKPOINTER` | `memory`, `sqlite` or `postgres` for LangGraph state | chosen from `DATABASE_URL` |
| `PROVIDER_USER_AGENT`, `PROVIDER_SYSTEM_CERTS` | How the API identifies itself to the map services; trust the OS certificates | generic agent, off |
| `RATE_LIMIT_*` | Request budgets per address, user, message and guest sign-up | see below |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS`, `OTEL_TRACES_CONSOLE` | Tracing | off |
| `API_URL` (web dev server) | Where the Vite proxy sends `/v1` | `http://localhost:8000` |

**Public map services.** Nominatim, the OSRM demo server, Wikipedia, Overpass and Wikidata are free, keyless and rate-limited. They are
fine for development, not for production traffic; the adapters isolate them so self-hosted or keyed services can
replace them. Set a real contact in `PROVIDER_USER_AGENT` before deploying.

**Observability.** Logs are structured (`LOG_JSON=true` for JSON). With an OTLP endpoint set, every request, SQL
statement, outgoing call, run, graph node and model call is a span, and log lines carry the `trace_id`. No collector,
dashboards or alerts are set up yet.

## Evaluation setup for the agent

The agent's behaviour is checked in layers. Everything below runs with `uv run pytest`, needs no network and no
model key, and is what CI runs on every change.

| Layer | What it proves | Where |
| --- | --- | --- |
| **Domain invariants** | A plan cannot exist with an unsourced coordinate, a duplicate stop, or a day over the driving limit | `domain/itinerary.py`, `tests/domain/test_itinerary.py` |
| **Planner golden cases on fake providers** | Road plan has night stops, hotels and costs; days are extended with a warning when too short; unchosen mode gives a road/train/flight comparison; round trips end at the origin; unknown places, geocoder and routing outages, missing sights and hotels degrade with a visible warning instead of invented data; budget overruns are flagged; "more places" changes the count | `tests/domain/test_route_planner.py`, `tests/fake_providers.py` |
| **Agent behaviour with a scripted model** | Free-form messages reach the allow-listed action router first; stable questions can be answered directly, while data-dependent requests select tools; deterministic parsing remains available when the model is off or fails; unsafe patches and unsupported amounts are rejected; model calls are budgeted per run | `tests/domain/test_language.py`, `tests/api/test_conversation_api.py`, `tests/fake_llm.py` |
| **Graph control flow** | A vague request pauses with a form and resumes into a plan; a paused run survives a restart; a new message abandons the pending question; it stops asking after two rounds | `tests/api/test_conversation_api.py` |
| **Run lifecycle** | SSE replay with `Last-Event-ID`, cancel, recovery of stale runs, one run per chat, idempotency, tenant isolation | `tests/api/test_runs_api.py`, `tests/api/test_platform.py` |
| **Edits and expenses** | A new plan version per edit, only changed legs re-routed, invalid operations rejected without saving, expenses parsed and edited on the server | `tests/api/test_edits_api.py`, `tests/api/test_expenses_api.py`, `tests/domain/test_expenses.py` |
| **Guide quality gate** | Items without a source are dropped; invented names, copied text, unsupported superlatives and wrong event months are dropped; a reviewed publish needs every claim judged | `tests/test_guide_pipeline.py`, `tests/domain/test_language.py` |
| **Contracts** | The checked-in OpenAPI file and the migrations match the code | `tests/test_openapi_contract.py`, `tests/test_migrations.py` |
| **Safety nets** | Rate limits (memory and Redis), tracing spans and prompt/token attributes | `tests/test_rate_limits.py`, `tests/test_tracing.py` |

How the pieces fit: the fake providers return fixed map data, the **fake model** (`tests/fake_llm.py`) answers from
callables keyed by the output schema, so a test can script a good answer, a wrong one or a failure and assert that
the product falls back to rules or templates. Because the planner is deterministic, plan shape and cost can be
asserted exactly.

Run a subset:

```powershell
uv run pytest apps/api/tests/domain -q                                # planner, language and rules
uv run pytest apps/api/tests/api/test_conversation_api.py -q          # the agent graph end to end
uv run pytest -k "narration or budget or model" -q                    # model-safety cases
uv run python apps/api/scripts/live_plan.py "Plan a trip from Raipur to Jaipur by road"   # real services, manual
```

**Not built yet** (designed in [`docs/ai-architecture.md`](docs/ai-architecture.md#9-evaluation)): a 30-case golden
dataset run as a separate suite (`apps/api/evals/`), recorded real-provider fixtures, prompt-injection cases against a
live model, an LLM-as-judge scoring plans nightly, runs against the real model, published pass-rate trends, and the
message feedback endpoint that would turn a thumbs-down into a new case. The live Anthropic adapter has not been
exercised in tests; run a few plans with your key set before trusting it.

## Backend details

Requires Python 3.12 (and Docker Compose if you want PostgreSQL). The sections below describe configuration and
operation in more detail than the quick start above.
With no configuration the API uses a local SQLite file (`pathik-dev.db`) and creates its tables on
startup. Settings come from environment variables or a `.env` file, for example `DATABASE_URL`,
`CORS_ORIGINS`, `GUEST_JWT_SECRET` (required in production) and the `AUTH_*` variables for
member sign-in; see [`docs/backend-architecture.md`](docs/backend-architecture.md#11-configuration).

Or start PostgreSQL, Redis and the API with `docker compose up --build`. The API container applies
migrations (`alembic -c apps/api/alembic.ini upgrade head`) before serving. The Compose file has not
been run in every environment, so treat it as a starting point. To work with migrations directly:

```powershell
uv run alembic -c apps/api/alembic.ini upgrade head
uv run alembic -c apps/api/alembic.ini revision --autogenerate -m "describe the change"
```

The liveness endpoint is `http://localhost:8000/healthz`, readiness is `/readyz`, and OpenAPI
docs are at `http://localhost:8000/docs`.

### Trip planning

Planning calls the public Nominatim, OSRM, Wikipedia, Overpass and Wikidata services from the API (never from the browser),
identifying itself with `PROVIDER_USER_AGENT`; set a real contact there before deploying. If your network
inspects HTTPS and requests fail with certificate errors, set `PROVIDER_SYSTEM_CERTS=true` to trust the operating
system's certificate store. To plan one trip against the real services without the web app:

```powershell
uv run python apps/api/scripts/live_plan.py "Plan a trip from Raipur to Varanasi by road for 7 days"
```

The web app plans through the API when it is reachable. Without it, route planning falls back to the in-browser
prototype planner; `VITE_LOCAL_PLANNER=1` forces that planner even when the API is up. After changing an endpoint,
regenerate the contract with `uv run python -m pathik.api.openapi` and `npm run gen:api` in `apps/web` (a test
fails when `apps/api/openapi.json` is stale).

### Language model (optional)

Everything works without a model: rules parse requests, and templates write replies. With `ANTHROPIC_API_KEY`
configured, every free-text message first reaches the action router. It can answer stable general-knowledge questions
directly or choose an app action; current and provider-backed information goes through the relevant tool workflow.
Trip details are still validated, and narration that introduces any unsupported number is discarded. Set
`LLM_ENABLED=false` to switch the model off; `MODEL_FAST`, `MODEL_PLANNER`, and `LLM_MAX_CALLS_PER_RUN` are optional.
Conversation state (including a question waiting for your answer) is checkpointed by LangGraph, in a file beside the
SQLite database in development and in PostgreSQL otherwise (`CHECKPOINTER` overrides).

### Rate limits, tracing and CI

- **Rate limits** are on by default: 300 requests a minute per client address and 120 per user, 10 messages a minute
  and 300 a day per user, and 20 new guest accounts an hour per address (all `RATE_LIMIT_*` settings). Over a limit
  the API answers `429` with `Retry-After`. Set `REDIS_URL` so several API instances share the counters, and
  `TRUSTED_PROXY_HOPS` to the number of reverse proxies in front of the API so the real client address is used.
  `RATE_LIMIT_ENABLED=false` turns it off.
- **Tracing** uses OpenTelemetry and is off until you set `OTEL_EXPORTER_OTLP_ENDPOINT` (and, if the backend needs
  it, `OTEL_EXPORTER_OTLP_HEADERS` as `name=value,name=value`). `OTEL_TRACES_CONSOLE=true` prints spans to the log
  for a quick look. Each request, SQL statement, outgoing call, run, graph node and model call is a span; log lines
  carry `trace_id`.
- **CI** is in `.github/workflows/ci.yml`: lint, types, tests, the web build, generated-type drift, PostgreSQL
  migrations, an image build and scan, and dependency advisories. To run the same checks locally:

```powershell
uv run ruff check apps/api; uv run ruff format --check apps/api; uv run mypy; uv run pytest --cov
cd apps/web; npm run build
```

### City guide pipeline

Guides are built offline and served from `apps/api/src/pathik/resources/guides/published/`. The steps are
`ingest`, `draft`, `check`, `review`, `publish`:

```powershell
uv run python -m pathik.guide_pipeline ingest varanasi            # reads Wikipedia and Wikivoyage
uv run python -m pathik.guide_pipeline draft varanasi             # needs ANTHROPIC_API_KEY
uv run python -m pathik.guide_pipeline review varanasi --reviewer "Your Name"
uv run python -m pathik.guide_pipeline publish varanasi --reviewer "Your Name"
```

`publish --unreviewed` writes a short guide that the UI labels as not reviewed. Restart the API after publishing.
Details, and what the checks do and do not prove, are in
[`docs/city-guide.md`](docs/city-guide.md#12-the-pipeline-as-built).

If `pip` or `uv` cannot reach PyPI behind a corporate proxy, set `HTTPS_PROXY` (and `HTTP_PROXY`)
to the proxy your `npm config get proxy` shows.

## Web UI

A React + Vite + TypeScript single-page app lives in [`apps/web`](apps/web). It is a
chat interface: describe a trip and the map and itinerary open in a panel on the right.
Messages go to the API (`POST /v1/chats/{id}/messages`), and the UI follows the run's event stream; each plan is
validated and stored by the server. If the API is unreachable, route planning falls back to an in-browser prototype
planner (`src/planner.ts`); `VITE_LOCAL_PLANNER=1` forces that fallback.

**Route trips.** "Plan a trip from Raipur to Varanasi by road for 7 days" or "Plan my trip
from Raipur to Jaipur and back to Delhi" geocode the places, route them, and build a
day-by-day plan:

- Road distance and drive time come from OSRM. Days of driving follow from a daily driving
  limit (default 6 h, with a 20% traffic allowance). Overnight stops are chosen along the route
  for nearby notable places (Wikipedia geosearch), Hindu sacred sites (OpenStreetMap and
  Wikidata), and available hotels (OpenStreetMap via Nominatim), and each day is routed stop by
  stop. Sacred-site stops include source IDs so they can be checked and edited like other places.
- Sacred-site recommendations require Hindu affiliation in provider data; other-faith and
  unverified religious places are omitted, so coverage may be lower.
- Ask for a named place, for example "include Hindu sacred sites like Khatu Shyam", to add it as a
  geocoded temple stop and route through it. The route and estimated costs are recalculated, and
  the trip may need extra travel days. Named-place lookups are scoped to the trip's shared state
  when its waypoints are all in one state, and an out-of-state match is rejected. You can also say
  "only include places in Rajasthan" to scope an existing trip. Broad sacred-site searches use
  available public map records; coverage is incomplete, so the plan warns that it cannot guarantee
  every site.
- Chat questions about Hindu temples and pilgrimage sites search the named city or administrative
  region in OpenStreetMap and Wikidata, with source links in the answer. Coverage depends on
  those providers' records.
- Without a travel mode you get a road / train / flight comparison (including hotels, food and
  local travel) and hotel suggestions per city. Say "go by train" to plan it.
- Costs: fuel from mileage and petrol price ("mileage 18", "petrol 105"), estimated tolls,
  hotels, food, and train/flight fares for the number of travellers ("4 people"). Train and
  flight fares and hotel prices are **estimates from distance and star rating, not live
  quotes**; there is no free fares API.
- **City-only plans.** "Plan 2 days to explore Hyderabad" builds a local sightseeing itinerary
  without asking for a second endpoint or selecting an inter-city travel mode. It estimates local
  transport and food without assuming hotel stays.
The map and routing services are public and keyless (Nominatim, the OSRM demo server, Wikipedia, Overpass and Wikidata), which is fine for
development but not for production traffic. The API calls them, never the browser, and the adapters can be swapped for
self-hosted or keyed services.

- The in-browser fallback still uses built-in Varanasi/Jaipur data for sample itineraries; it also
  supports city-only planning when nearby place data is available.

Expenses are tracked in the same chat ("spent 450 on lunch at LMB", "paid 200 for auto and
150 for chai on day 2", "show my expenses", "undo last expense"). The right panel has an
Expenses tab with budget progress, category breakdown and actual-vs-planned per day.

**City guides.** Ask "What is Varanasi famous for?" or plan a trip through a guided city, and the Guide tab
shows what the city is known for (textiles, food, architecture, jewellery and crafts), history and faith,
where to eat and shop, and festivals, with numbered source links and a "Report an issue" form. Guides come from the
API. The two that ship (Varanasi, Jaipur) are cited **drafts that have not been reviewed by a local expert**, and the
tab says so. New guides are built with the pipeline described below.

**Chats and profile.** The left sidebar lists chat history (searchable, grouped by date), a New
chat button, and a profile area. It collapses to an icon rail as soon as a conversation starts;
use the toggle to bring it back. Chats, plans and expenses are stored on the server under a **guest account** created
on first use (you can rename or delete it), so a chat opens the same after a refresh. Real member sign-in is not built:
the API can verify tokens from an external identity provider, but the UI has no sign-in flow yet.

**Download or print the trip panel.** The buttons in the panel header save everything in the panel (itinerary,
costs, travel options, expenses and guides) as one HTML file that works offline, with the same section and day tabs,
or open it for printing and "Save as PDF". The file has no map, only the named stops in order. After a plan, "add some
more places" or "fewer places" changes how many places each day has.

The initial hosted deployment target is documented in
[`docs/adr/0001-deployment-target.md`](docs/adr/0001-deployment-target.md).

## Documentation

Design docs for the backend and AI layers that the UI needs live in [`docs/`](docs/README.md):
the [API inventory](docs/api-inventory.md), [API contracts](docs/api-contracts.md),
[backend architecture](docs/backend-architecture.md), [AI architecture](docs/ai-architecture.md) and the
phased [build plan](docs/build-plan.md).

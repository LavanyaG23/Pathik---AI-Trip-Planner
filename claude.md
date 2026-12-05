Tech stack (use these, justify any deviation in an ADR)
Backend
• Python 3.12, uv for dependency and venv management, pyproject.toml only.
• FastAPI + Uvicorn (Gunicorn is not needed behind a managed platform), Pydantic v2, pydantic-settings for config.
• LangGraph with langgraph-checkpoint-postgres for durable state; langchain-anthropic only as the model binding inside nodes.
• Anthropic models chosen by config (never hardcode model strings in code): a stronger model for planning and finalization, a smaller one for cheap steps such as intent parsing and summaries. Use prompt caching for the long system prompt and tool schemas.
• PostgreSQL 16 (PostGIS optional) with SQLAlchemy 2.x async + asyncpg, Alembic migrations.
• Redis for geocode, route and weather caching, rate limiting and SSE fan-out if scaled.
• httpx (async), tenacity (retry), aiolimiter (Nominatim at 1 req/s), structlog (JSON logs).
• Observability: OpenTelemetry (traces, metrics) and Langfuse (self-hostable) or LangSmith for LLM traces, token usage and cost per request.
Frontend
• React 18+ with Vite and TypeScript strict, React Router, Tailwind, shadcn/ui, TanStack Query, React-Leaflet with OpenStreetMap tiles (a single-page app, so the map needs no server-rendering workaround; no Next.js, because FastAPI already provides the backend), Zustand for UI state, and native EventSource or fetch streaming for SSE.
• Types generated from the backend OpenAPI schema (openapi-typescript) so contracts never drift.
Quality tooling
• ruff (lint and format), mypy --strict, pytest, pytest-asyncio, respx (mock httpx), hypothesis (property tests for itinerary validators), testcontainers (real Postgres and Redis in integration tests), pre-commit.
• Frontend: ESLint, Prettier, Vitest + Testing Library, Playwright for end-to-end.
• Security: pip-audit, bandit, Trivy (images), Gitleaks (secrets), Dependabot.
5. Architecture (hexagonal / ports and adapters)
pathik/
  apps/
    api/                       # FastAPI service
      src/pathik/
        domain/                # pure Python: models, rules, no I/O
          itinerary.py         # Stop, Leg, Itinerary, validators
          planning_rules.py    # day splitting, drive limits, ordering
        application/           # use cases and graph
          graph/
            state.py           # PlannerState (TypedDict)
            nodes/             # one file per node
            builder.py         # compile graph
          services/            # PlanTrip, EditTrip, ApproveTrip
          ports.py             # Protocols: Geocoder, Router, PlacesProvider, ...
        adapters/
          geocode_nominatim.py
          routing_ors.py
          places_opentripmap.py
          wiki_info.py
          weather_openmeteo.py
          stays_mock.py
          cache_redis.py
          repo_postgres.py
        api/                   # routers, SSE, deps, error handlers
        core/                  # config, logging, telemetry, errors
        prompts/               # versioned prompt files (v1, v2)
      tests/ unit/ integration/ e2e/
      evals/                   # golden trips, judges, reports
      alembic/
      Dockerfile
    web/                       # React + Vite SPA
  infra/                       # compose, Terraform or fly.toml, otel config
  docs/                        # ADRs, architecture diagram, runbook
  .github/workflows/
  CLAUDE.md  README.md  Makefile  docker-compose.yml
Rules:
• domain imports nothing from adapters or frameworks. application depends on ports, never on concrete adapters. Wire adapters in one composition root with FastAPI dependency injection.
• Tools exposed to the LLM are thin wrappers over ports. Each tool has a Pydantic input schema, a strict output schema, a timeout and a cache policy.
• Keep tools framework-independent so they can also be exposed through an MCP server later (stretch goal).
6. Graph design
Nodes: parse_request (extract destination, dates, budget, group, health needs, trip_type) -> clarify (one batched form interrupt for any missing required field in 2a, max 2 rounds) -> plan_route -> gather_places -> check_season_weather -> decide (conditional edge: replan or continue, max 2 replans) -> find_stays -> assemble_itinerary (code merges geometry and validates) -> human_approval (interrupt) -> save. Separate entry edit_itinerary when an itinerary already exists in state.
Updated flow with options (this supersedes the linear order above where they differ): parse_request -> clarify -> plan_route (mode aware: road, train, flight) -> suggest_options (road: corridor search along the polyline; train or flight: destination search for temples, events, shopping and food) -> options_select (interrupt) -> integrate_selection (insert stops, re-route, re-split days, recheck budget) -> check_season_weather -> decide -> find_stays -> assemble_itinerary -> human_approval -> save.
State carries: messages, requirements, itinerary draft, tool results by id, replan count, budget counters, approval flag. Use reducers explicitly. Persist with the Postgres checkpointer, thread_id equals session id.
Validation after assembly (deterministic, in domain): all coordinates were produced by a tool, stops ordered within each day, daily travel time within the limit, no leg between points more than a sanity-check distance from the straight line, no duplicate stops. If validation fails, feed the specific errors back to the planner node (max 2 retries), then return a clear partial result with warnings.
7. API contract
• POST /v1/plans creates a session and returns {session_id}; GET /v1/plans/{id}/events streams SSE events (progress, tool_call, replan, itinerary, interrupt, error, done).
• POST /v1/plans/{id}/messages sends a chat message (new request or edit).
• POST /v1/plans/{id}/approve resumes the interrupt with approve or reject.
• GET /v1/itineraries/{id}, PATCH /v1/itineraries/{id} (manual reorder or remove triggers routing recalculation), GET /v1/itineraries/{id}/pdf.
• GET /healthz (liveness) and GET /readyz (checks DB and Redis).
• Errors follow RFC 7807 problem details. Version the API under /v1. Add request ID middleware and propagate it into logs and traces.
Additions for questions and options: SSE event types questions (the clarification form) and options (grouped suggestions); POST /v1/plans/{id}/answers resumes the clarification interrupt; POST /v1/plans/{id}/selections resumes the options interrupt with the chosen option ids.
8. AI engineering requirements
• Structured output: final step uses a submit_itinerary tool with strict schema; validate with Pydantic; never regex LLM text.
• Prompts as code: store prompts in prompts/ with version numbers, load by name, record the prompt version in each trace. Keep a short system prompt per node instead of one giant prompt.
• Grounding: include tool-result ids in the draft and require each stop to reference a source id (geocode result, places result). Reject stops with no source.
• Prompt-injection defense: tool outputs (Wikipedia text, place descriptions) are untrusted data. Wrap them in delimiters, tell the model they are data not instructions, and never let tool output change tool permissions or budgets.
• Budgets: hard caps on LLM calls, tokens and tool calls per session, with a graceful 'I reached my planning limit' response.
• Model routing and caching: small model for parsing and summaries, strong model for planning. Cache tool results (geocode 30 days, route 24 h, weather 1 h).
• Evals (important, this is what impresses):
    ◦ Golden set of 30 or more trips (Banaras 2 days, Goa monsoon, Raipur to Hyderabad, Char Dham, a hill-station family trip, an invalid or ambiguous input, a prompt-injection attempt).
    ◦ Deterministic checks: schema validity, coordinate provenance, drive-time limits, replan triggered on injected closure, budget respected.
    ◦ LLM-as-judge (rubric, separate model) for itinerary quality and tone; judge outputs stored with scores.
    ◦ Run a fast smoke subset on every PR with recorded fixtures (no live APIs), and the full live suite nightly. Publish the results table in the README (for example 'valid itinerary 96 percent, replans correctly 9/10, median cost per plan X').
Eval cases for questions and options:
• A prompt with no days, budget or mode must trigger exactly one batched question round; a complete prompt must trigger none.
• By road, every suggested temple lies within the corridor and its detour time is correct; selecting it keeps daily travel within the limit.
• By train or flight, no road-corridor suggestions appear, and event options fall inside the trip dates.
• Food options respect the diet preference; the total never silently exceeds the budget.
• Unverified data (events, hours) is labeled, and no event is invented.
9. Security and reliability
• Secrets only from environment or a secret manager; .env.example committed, .env ignored; Gitleaks in CI.
• Strict input validation and length limits; per-IP and per-session rate limits; CORS allow-list; security headers; request size limits.
• Outbound calls restricted to known hosts (SSRF safe), with timeouts on every call.
• Optional auth: JWT or Clerk/Auth0 with sessions scoped to users; delete-my-data endpoint.
• Graceful degradation: if a provider is down, return a partial plan with a visible warning rather than failing.
10. Testing strategy
• Unit: domain rules, day splitting, validators (add hypothesis properties such as 'total of day durations equals the sum of legs').
• Adapter contract tests: record real provider responses once (VCR style) and replay; one scheduled live test per provider.
• Integration: graph runs against fake adapters and a real Postgres checkpointer through testcontainers; test interrupt and resume, replan loop and edit flow.
• E2E: Playwright runs the full UI with a fake LLM: plan, click marker, open details, send an edit, approve.
• Use a deterministic fake chat model for graph tests so CI never calls the real API.
11. Docker
• Multi-stage Dockerfile: builder stage with uv sync --frozen --no-dev, final slim image, non-root user, PYTHONUNBUFFERED, read-only filesystem where possible, HEALTHCHECK hitting /healthz, pinned base image digest.
• .dockerignore kept tight. Separate image for web using a multi-stage Vite build (Node builds, nginx serves static files with SPA fallback routing and a proxy of /api to the backend).
• docker-compose.yml for local dev: api, web, postgres, redis, langfuse (optional), with healthchecks and depends_on: condition: service_healthy; docker-compose.override.yml for hot reload.
• Images are tagged with git SHA and semver, and built with BuildKit cache.
12. CI/CD (GitHub Actions)
Pipelines:
1.  ci.yml on every PR: checkout, set up uv with cache, ruff check and ruff format --check, mypy --strict, unit tests with coverage gate, integration tests with service containers, frontend lint, type check and Vitest, OpenAPI contract check (generated TS types must match), eval smoke subset, pip-audit, bandit, Gitleaks.
2.  build.yml on main: build and push images to GHCR with Buildx cache, generate SBOM, scan with Trivy (fail on high or critical), sign with cosign (stretch).
3.  deploy.yml on tag or main: deploy to staging automatically, run a smoke test (health plus one fake-LLM plan), then promote to production with manual approval through GitHub Environments. Use OIDC to the cloud provider, no long-lived keys.
4.  nightly.yml: live eval suite, publish report as an artifact and update the README badge.
Supporting practices: Conventional Commits, release-please for changelog and versions, branch protection (required checks, no direct pushes), CODEOWNERS, PR template, Dependabot for pip, npm, Docker and Actions.
Deployment targets (pick one and document why): Fly.io or Render (simplest, live URL in minutes), Google Cloud Run + Cloud SQL (serverless containers, strong story), or AWS ECS Fargate + RDS (Terraform in infra/). Use managed Postgres and Redis, run Alembic migrations as a release step, support zero-downtime rollout and one-command rollback. Frontend as static files on Cloudflare Pages, Netlify or Vercel, or as the nginx container on the same platform.
13. Observability and operations
• JSON logs with request id, session id, node name, tool name, latency, tokens and cost.
• Metrics: request latency, tool error rate, replan rate, tokens per plan, cache hit rate. Dashboards in Grafana (compose profile) or the cloud provider.
• Alerts documented in docs/runbook.md (provider outage, high error rate, budget spikes).
• Langfuse traces linked from logs by trace id.
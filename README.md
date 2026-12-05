# Pathik

Pathik is an agentic trip-planning project. The initial implementation establishes
the grounded itinerary domain and route-day splitting rules before provider
adapters and the interruptible planning graph are added.

## Current implementation

- Strict Pydantic itinerary types with coordinate/source provenance, ordered legs,
  duplicate-stop checks, and daily driving limits.
- A route day-splitting rule that refuses to invent an overnight point when a
  provider returns a leg longer than the configured daily limit.
- FastAPI liveness and itinerary-validation endpoints.
- Focused domain tests and a local API/PostgreSQL/Redis Compose environment.

This is a foundation, not yet the complete planner: live providers, durable
LangGraph interrupts, planning and edit endpoints, frontend, CI, and production
deployment automation remain to be implemented. No itinerary is generated from
model-only coordinates. PostgreSQL and Redis are provisioned by Compose but are
not yet connected to the API.

## Run locally

Requires Python 3.12 and Docker Compose.

```powershell
uv sync --extra dev
uv run pytest
uv run uvicorn pathik.api.main:app --app-dir apps/api/src --reload
```

Or start the local service dependencies and API with `docker compose up --build`.
The liveness endpoint is `http://localhost:8000/healthz`; OpenAPI docs are at
`http://localhost:8000/docs`.

The initial hosted deployment target is documented in
[`docs/adr/0001-deployment-target.md`](docs/adr/0001-deployment-target.md).

# Deploy Pathik on Render

This guide deploys the API and web UI as separate Render Docker web services. The web service serves the
Vite build and proxies `/v1`, `/healthz`, and `/readyz` to the API, including the planner's SSE event stream.
The API and web Dockerfiles use the repository root as the build context.

## 1. Provision the data services

In the Render dashboard, create:

- A managed PostgreSQL database (PostgreSQL 16).
- Optionally, a managed Redis-compatible key-value service if your plan includes one.

Keep these services private. Use their **internal** connection URLs for the API service. Do not use the sample
credentials from `docker-compose.yml`.

## 2. Deploy the API

Create a Render **Web Service** from the GitHub repository:

- Runtime: Docker
- Dockerfile path: `apps/api/Dockerfile`
- Docker build context: `.`
- Health check path: `/readyz`
- Paid plan: pre-deploy command `alembic -c apps/api/alembic.ini upgrade head`

Set these environment variables on the API service:

| Variable | Value |
| --- | --- |
| `ENVIRONMENT` | `production` |
| `AUTO_CREATE_SCHEMA` | `false` |
| `DATABASE_URL` | Internal Postgres URL with the scheme `postgresql+asyncpg://` |
| `REDIS_URL` | Optional. Internal Redis URL; leave unset if you do not have Redis |
| `CHECKPOINTER` | `postgres` |
| `GUEST_JWT_SECRET` | A newly generated, high-entropy secret |
| `TRUSTED_PROXY_HOPS` | `1` |
| `PROVIDER_USER_AGENT` | `PathikTripPlanner/1.0 (your real contact email)` |
| `ANTHROPIC_API_KEY` | Optional secret; set this to enable LLM features |
| `MODEL_FAST`, `MODEL_PLANNER` | Optional model names; choose supported models for your account |

If Render supplies a Postgres URL beginning with `postgres://` or `postgresql://`, keep its hostname and credentials
but use the `postgresql+asyncpg://` scheme expected by this application. Add a URL-encoded value if the password
contains reserved URL characters. Set `CORS_ORIGINS` to a JSON list containing the web service's public origin,
for example `["https://pathik-web.onrender.com"]`.

Redis is optional for a single API instance. If `REDIS_URL` is unset, rate limits use in-process memory and
are not shared across instances or retained across restarts. Configure Redis before scaling to multiple instances.

Render restricts pre-deploy commands on Free instances. For a Free single-instance deployment, leave that field
blank and set **Docker Command** to:

```sh
/bin/sh -c alembic -c apps/api/alembic.ini upgrade head && exec uvicorn pathik.api.main:app --app-dir apps/api/src --host 0.0.0.0 --port $PORT
```

This runs the idempotent migration before the API each time the instance starts. Keep this configuration to one
API instance; for scaled or zero-downtime production deployments, use a paid pre-deploy command instead.

## 3. Deploy the web UI

Create another Render **Web Service** from the same repository:

- Runtime: Docker
- Dockerfile path: `apps/web/Dockerfile`
- Docker build context: `.`
- Health check path: `/healthz`
- `API_UPSTREAM`: the API's HTTPS origin, with no trailing slash, e.g. `https://pathik-api.onrender.com`

The web container serves the compiled SPA and proxies API requests. The browser only talks to the web service's
origin, so frontend API calls and SSE streams do not need a browser-visible API URL.

## 4. Verify

After both services deploy:

1. Open the web service URL and confirm the UI loads.
2. Visit `/healthz` on the web service; it should return the API liveness response.
3. Visit `/readyz` on the web service; it should report the database ready.
4. Create a guest chat and submit a small trip request. Confirm progress events stream and the itinerary is saved.

Set `ANTHROPIC_API_KEY` only as a Render secret; never put it in source control or frontend build variables.
The public Nominatim, OSRM, Overpass and Wikipedia endpoints are development-scale services; check their policies
and replace them with suitable providers before expecting production traffic.

# Pathik documentation

These documents describe what the backend and AI layers need to provide so the web UI in
[`apps/web`](../apps/web) can run on real services instead of its in-browser prototype.

| Document | Read it for |
| --- | --- |
| [api-inventory.md](api-inventory.md) | Every API the UI needs, which UI feature uses it, and when it ships |
| [api-contracts.md](api-contracts.md) | Request and response bodies, streaming events, errors, field mappings |
| [backend-architecture.md](backend-architecture.md) | Services, layers, data model, runs and streaming, providers, security, deployment |
| [ai-architecture.md](ai-architecture.md) | The planner graph, tools, prompts, grounding, budgets, evals |
| [city-guide.md](city-guide.md) | What a city is famous for (textiles, food, architecture, crafts, history and faith, where to eat and shop, events): sources, pipeline, review, validator, UI |
| [build-plan.md](build-plan.md) | Phased delivery plan, acceptance criteria, and the UI migration steps |
| [adr/0001-deployment-target.md](adr/0001-deployment-target.md) | Render as the first host |
| [deployment-render.md](deployment-render.md) | Deploy the API, web proxy, PostgreSQL and Redis on Render |
| [adr/0002-chat-first-api.md](adr/0002-chat-first-api.md) | Why the API is organised around chats, with REST plus SSE |
| [adr/0003-deterministic-core-llm-edges.md](adr/0003-deterministic-core-llm-edges.md) | What the LLM may and may not decide |

## Where things stand

- **Backend today:** `GET /healthz`, `POST /v1/itineraries/validate`, the strict itinerary domain
  model, route day-splitting rules, and port interfaces. PostgreSQL and Redis are provisioned in
  Compose but not yet used.
- **UI today:** a chat interface with a map, costs, options, guide and expenses panel. It plans trips
  entirely in the browser using public services (Nominatim, OSRM demo, Wikipedia) and a
  rule-based request parser, and keeps chats, expenses and a local profile in `localStorage`.
  The code in `apps/web/src/route/` is the reference behaviour the backend must reproduce. City guides
  for Varanasi and Jaipur are hand-written, cited, **unreviewed** prototype content in
  `apps/web/src/guides.ts`, shaped like the planned `CityGuide` contract.

## Conventions used in these docs

- **Status labels:** `Exists` is implemented. `P1`…`P6` are phases from the
  [build plan](build-plan.md).
- **Casing:** the API uses `snake_case` JSON, matching the existing Python models. The UI
  currently uses `camelCase` for plan extras; [api-contracts.md](api-contracts.md#appendix-a-ui-field-mapping)
  lists the renames.
- **Money:** amounts are INR as numbers (`*_inr`). Any value that is a guess carries a flag so the
  UI can label it as an estimate. The product never presents estimates as quotes.
- **Grounding:** every coordinate, distance and place in a plan must trace back to a tool result id
  (`source_id`). This is enforced by the domain model, not by prompts.
- **`claude.md`** remains the high-level spec. Where these docs differ (chats instead of plans as the
  top-level resource), the ADRs record why.

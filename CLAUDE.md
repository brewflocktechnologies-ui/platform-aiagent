# CLAUDE.md

The AI agent service of the support platform: one logical agent (LangGraph, from Phase 2) behind a FastAPI API, with a small static console. The platform root `CLAUDE.md` applies here as well; this file adds what is specific.

State and next steps: `docs/PROJECT_STATUS.md`. Decisions: `docs/adr/`. The build brief is `research.txt`; the plan is `docs/IMPLEMENTATION_ROADMAP.md`. **Today: Phase 1 and most of Phase 2.** The agent runs end to end (graph, checkpoints, run lifecycle, event stream, budget ledger), on Gemini through the model gateway when `.env` has a provider key and on the mock model otherwise (always in tests). Traces go to Langfuse (local, profile `observability`, or cloud) when its keys are set. No knowledge, no writing tools yet.

## Commands

The database, gateway and Keycloak come from the platform stack. Start it first, in `INFRA\platform-infra`: `docker compose up -d`, then `bash scripts/up-local.sh identity`.

```powershell
uv sync                      # Python 3.14 and dependencies
uv run tasks.py doctor       # what `up` needs, checked one by one
uv run tasks.py db-role      # create or update the database login agent_app, and the database langfuse (passwords from .env)
uv run tasks.py up           # build and start: http://agent.platform.localhost
uv run tasks.py smoke        # live check through the gateway, with a real Keycloak token
uv run tasks.py model-check   # live, costs a fraction of a cent: usage and price of every model against the gateway
uv run tasks.py trace-check   # live: a run's trace in Langfuse against its ledger rows
uv run tasks.py failover     # two instances; kills the one executing a run and checks the other finishes it (about a minute)
uv run tasks.py test         # all tests (stops the running service meanwhile); pytest arguments may follow
uv run tasks.py openapi      # rewrite docs/api/openapi.json after an intended API change
uv run tasks.py check        # format, lint, types, import rules, advisories, Compose validity
uv run tasks.py logs | down
```

Integration tests (`tests/integration`, marker `integration`) need the platform stack up with the agent schema migrated; they connect as `agent_app` on `127.0.0.1:5432` and create fixture tenants through `docker exec … psql`. They queue runs in the shared local database, and a running service would execute them itself: `tasks.py test` stops it first; with plain `pytest`, stop it yourself.

## Rules specific to this repository

- **No schema here.** Tables, functions, roles and grants are migrations in `DB\platform-db` (schema `agent`), merged before the code that needs them. No Alembic, no ORM, no `CREATE` in code.
- **Its own database login, `agent_app`**, never `platform_app` or `postgres` (settings refuse an administrator). It has no right on schema `platform`.
- **One way into the database:** `persistence.db.member_transaction` (a signed-in person; the database function `agent.enter_tenant` decides membership and sets the tenant) or `tenant_transaction` (background work whose tenant comes from our own records). Repository functions take the connection those yield. Filter by `tenant_id` in the SQL too.
- **The token says who, never which tenant.** `X-Tenant-ID` is a request; never trust it, a body field or model output for the tenant. Check a permission (`agent.use`, `agent.approve`, `agent.admin`), not a role name.
- **One use case is one tenant transaction**, entered with `inside_tenant(...)` in the route, committed before the response is built. Do not hold it across a model or HTTP call.
- **Runs** (ADR-0006): an executor writes only through `Segment.write()`, which locks the run and proves its claim (`epoch`). Pause, decide and cancel lock the run row too. A work row (`agent.pending_work`) is written with the fact that creates the work and deleted with the one that completes it.
- **A graph node runs again from its start** after a crash or an approval: give the same result the second time. Tool results come from `execute_tools` only; the single `interrupt()` is in `await_approval`.
- **Every model attempt goes through the router with a meter**: held before, settled after (`persistence.ledger`). Money is `Decimal`. A model without a price in `agents/prices.yaml` is not called.
- **Checkpoints** use their own pool (`persistence.checkpoints`), one connection per executing run with the tenant set for the session; never call the library's `setup()`.
- **Tool names** use letters, digits and underscores (`clock_now`), which is what providers accept.
- **Errors** are `ApiError(status, code, title)`: RFC 9457 with a stable `code`. Nothing internal in a response.
- **Logs** are JSON with the request id; never a token, a password, a body or message content.
- **Import rules** (`pyproject.toml`, `lint-imports`): only `persistence` imports psycopg, only `api` imports FastAPI. A new package of ADR-0003 is created when it has code, with its rule.
- `/api` is not routed by the gateway: browsers reach it through the BFF, other services over the internal network. The console never holds a token.
- Async psycopg cannot use Windows' default event loop: tests pass a selector loop (`tests/conftest.py`, `LOOP`). The service runs only in its Linux container.
- Never claim a result that was not run: `docs/testing/TEST_REPORT.md` records command and outcome, and what was not run.

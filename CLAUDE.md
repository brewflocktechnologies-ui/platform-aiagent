# CLAUDE.md

The AI agent service of the support platform: one logical agent (LangGraph, from Phase 2) behind a FastAPI API, with a small static console. The platform root `CLAUDE.md` applies here as well; this file adds what is specific.

Starting it and testing it end to end, step by step: `aiagentlocalrun.md`. State and next steps: `docs/PROJECT_STATUS.md`. Decisions: `docs/adr/`. The build brief is `research.txt`; the plan is `docs/IMPLEMENTATION_ROADMAP.md`. **Today: Phases 1 to 4 (two business tools deferred), Phase 5 started.** The agent runs end to end (graph, checkpoints, run lifecycle, event stream, budget ledger), on Gemini through the model gateway when `.env` has a provider key and on the mock model otherwise (always in tests). Traces go to Langfuse (local, profile `observability`, or cloud) when its keys are set. Knowledge: RAGFlow as a private appliance (`knowledge/ragflow`), searched by the tool `knowledge_search`, answers with numbered sources. Memory: an episode per closed conversation and facts per person, read back as fenced data. One writing tool, `memory_write`, behind the person's confirmation; an audit log; tools of one local MCP server (Phase 4, most of it).

## Commands

The database, gateway and Keycloak come from the platform stack. Start it first, in `INFRA\platform-infra`: `docker compose up -d`, then `bash scripts/up-local.sh identity`.

```powershell
uv sync                      # Python 3.14 and dependencies
uv run tasks.py doctor       # what `up` needs, checked one by one
uv run tasks.py db-role      # create or update the database login agent_app, and the databases langfuse and litellm (passwords from .env)
uv run tasks.py up           # build and start: http://agent.platform.localhost
uv run tasks.py smoke        # live check through the gateway, with a real Keycloak token
uv run tasks.py model-check   # live, costs a cent: every model plain, streamed, with a tool call and a structured answer; usage and price against the gateway
uv run tasks.py trace-check   # live: a run's trace in Langfuse against its ledger rows, and the day reconciled
uv run tasks.py eval-live [case-id...]   # live, about six minutes and two cents: evals/golden.yaml on the real model, graded by code
uv run tasks.py eval-live --judge [--pace 30]   # the same, and the pinned judge scores the answers that cite a document (advisory); --pace: one case every N seconds, for a key that allows few calls a minute
uv run tasks.py eval-accept [file]   # make the newest result (or the file) the baseline; a person does this after reading it
uv run tasks.py eval-gate            # as CI: fails when what decides an answer changed since the baseline; no model, no network
uv run tasks.py reconcile [date]   # the ledger of a UTC day against Langfuse, by run; reads only
uv run tasks.py knowledge-up  # start RAGFlow (2.5 GB) and set it up; knowledge-down stops it
uv run tasks.py knowledge-ingest <tenant-id> customer <file>...   # add documents to a tenant's knowledge
uv run tasks.py knowledge-eval [--pace 21]   # live: retrieval on evals/knowledge; fails when a right document is lost or falls under the floor
uv run tasks.py knowledge-check   # live, about two minutes: sources, tenant separation, RAGFlow stopped
uv run tasks.py memory-check      # live, about a minute: a closed conversation is remembered, then forgotten
uv run tasks.py approval-check    # live, about a minute: a fact is saved only after the person confirms
uv run tasks.py mcp-check         # live, half a minute: the local MCP server's two tools answer a question
uv run tasks.py mcp-pins          # the hash of every tool the MCP servers offer now, for agents/mcp.yaml
uv run tasks.py console-check # live, about a minute: the console's own path through the BFF — sign in, converse, approve, and whether the answer streams
uv run tasks.py dashboard-check # live, about 15 seconds: every flow of the agents dashboard through the BFF, two people in two workspaces
uv run tasks.py e2e          # live, about two minutes: the brief's eighteen steps, including a restart with an approval pending
uv run tasks.py load         # about three minutes, on the mock model: rising numbers of conversations; docs/testing/LOAD_TEST.md
uv run tasks.py failover     # two instances; kills the one executing a run and checks the other finishes it (about a minute)
uv run tasks.py five-users --pace 60   # live, about twelve minutes and a few cents: five people of two tenants at once, graded and measured
uv run tasks.py certify --profile local-static [--agent billing]   # a certification run; --list names the profiles; certify-status says what stands
uv run tasks.py test         # all tests (stops the running service meanwhile); pytest arguments may follow
uv run tasks.py openapi      # rewrite docs/api/openapi.json after an intended API change
uv run tasks.py check        # format, lint, types, import rules, advisories, Compose validity, secret scan of the history
uv run tasks.py logs | down
```

Integration tests (`tests/integration`, marker `integration`) need the platform stack up with the agent schema migrated; they connect as `agent_app` on `127.0.0.1:5432` and create fixture tenants through `docker exec … psql`. They queue runs in the shared local database, and a running service would execute them itself: `tasks.py test` stops it first; with plain `pytest`, stop it yourself.

## Rules specific to this repository

- **No schema here.** Tables, functions, roles and grants are migrations in `DB\platform-db` (schema `agent`), merged before the code that needs them. No Alembic, no ORM, no `CREATE` in code.
- **Its own database login, `agent_app`**, never `platform_app` or `postgres` (settings refuse an administrator). It has no right on schema `platform`.
- **One way into the database:** `persistence.db.member_transaction` (a signed-in person; the database function `agent.enter_tenant` decides membership and sets the tenant) or `tenant_transaction` (background work whose tenant comes from our own records). Repository functions take the connection those yield. Filter by `tenant_id` in the SQL too.
- **The token says who, never which tenant.** `X-Tenant-ID` is a request; never trust it, a body field or model output for the tenant. Check a permission (`agent.use`, `agent.approve`, `agent.admin`), not a role name.
- **One use case is one tenant transaction**, entered with `inside_tenant(...)` in the route, committed before the response is built. Do not hold it across a model or HTTP call.
- **Runs** (ADR-0006): an executor writes only through `Segment.write()`, which locks the run and proves its claim (`epoch`). Pause, decide and cancel lock the run row too. A work row (`agent.pending_work`) is written with the fact that creates the work and deleted with the one that completes it. Whatever touches both a run and a work row locks the run first, the sweep included (`runs.lock_run_behind`): the other order deadlocks.
- **A run is bounded** (2026-12-23): `limits.max_run_seconds` counts the time of finished graph steps in state `spent_ms` (kept with the checkpoint, so every instance agrees); the step limit is `graph.recursion_limit`. `RUNS_ENABLED=false` stops the release: no message accepted, no run claimed. An approval is used up (`runs.consume`) by reading tools too.
- **A graph node runs again from its start** after a crash or an approval: give the same result the second time. Tool results come from `execute_tools` only; the single `interrupt()` is in `await_approval`.
- **Every model attempt goes through the router with a meter**: held before, settled after (`persistence.ledger`). Money is `Decimal`. A model without a price in `agents/prices.yaml` is not called.
- **Checkpoints** use their own pool (`persistence.checkpoints`), one connection per executing run with the tenant set for the session; never call the library's `setup()`. They are read with `checkpoints.strict()`: keep graph state to messages and plain data, an object of our own class would come back as a dict.
- **Knowledge** (ADR-0008): code depends on the port `knowledge.Knowledge`, never on `knowledge.ragflow` (import rule). The datasets of a search come from `agent.knowledge_source` for the run's tenant, never from a request or from model output. `knowledge/ragflow/upstream/` is the vendor's files unchanged: change `compose.override.yaml`, not them.
- **Memory** (ADR-0015): `persistence.memory` stores and reads, never calls a model, and every function names tenant and person. What is remembered reaches the model inside the `<memory>` fence only. A fact is written by the confirmed tool only (Phase 4), never as a side effect of an answer.
- **A tool that writes** sets `Tool.transact`, not `run`: it is given the connection of the transaction that also stores its result (`agent.tool_execution`) and uses up its approval, so it happens once. It needs an approval mode unless a person never has to agree. Who may decide is `runs.approval_for`; never decide with `runs.decide` from a route.
- **A new admin route** is added to `test_t24_every_admin_route_refuses_a_member`, which fails until it is. Threats and their tests: `docs/security/THREAT_TESTS.md`.
- **Audit** (`persistence.audit.record`): an action a person must be able to answer for (a decision, a write, an erasure, a changed limit) writes its row in the same transaction. Names, counts and hashes only, never content. The table cannot be updated or deleted by the service.
- **MCP** (ADR-0009): only `mcp_adapter` imports `mcp`. A server and its tools are in `agents/mcp.yaml`, each tool pinned by hash; nothing of a request, a person or a model reaches a server except the checked arguments. Read-only tools only. After changing the local server's tools, run `mcp-pins` and update the file.
- **Evaluation** (ADR-0018): a behaviour worth keeping gets a case in `evals/golden.yaml`, with `mock` turns when the mock model can play it (then it gates in the test suite). Graders are code in `evaluation.py` and they alone gate. The judge of `eval-live --judge` advises (ADR-0023): its scores are compared with `evals/baseline.json` and a fall warns. A file that decides how the agent answers is listed in `evaluation.WATCHED`; changing one makes `eval-gate` fail until a live run is accepted as the new baseline.
- **Outside `ENVIRONMENT=local` the service does not start without the model gateway** (no mock model for people), nor with a plain-http issuer. A new setting the server may change is passed in `compose.yaml` (a test fails for a name the service does not read) and listed in `.env.example`. The server override is `compose.stage.yaml` and `compose.monitoring.yaml` joins the platform's monitoring stack (metrics on 9091, traces by OTLP); what an operator does is `docs/operations/`.
- **Agents** (ADR-0020): the agent of the release is `agents/support.yaml` and is not a row; a tenant's own agents are in `persistence.agents`. A published version is never changed (the login cannot), and a run uses the version in `agent.run.agent_version_id`: read a spec through `runtime.specs.Specs`, never from `app.state.builtin`, for anything a run does. A definition may only choose among what the release offers: a new field of `Definition` that names a resource gets its check in `runtime/validate.py`, and a tool's approval may be raised by an agent, never lowered (ADR-0021). The mock model follows `response_format` by type only (`models/mock.py`). A definition names an audience of knowledge, never a dataset (ADR-0022). An example agent in `agents/examples/` gets golden cases with `agent: <its file name>`.
- **Models declare what they can do** (`capabilities` in `agents/models.yaml`): a definition that needs what a model of its profiles is not known to do is not published, and unknown counts as no. Declare `true` only after `model-check` or a live run showed it. The embedding model of the knowledge base is `voyage-4` (`gateway/config.yaml`, `knowledge/ragflow/bootstrap.py`); changing it means every document is ingested again and `retrieval.min_score` chosen again.
- **A tenant's own provider key** (ADR-0024) is given to the model gateway by `models/vault.py` and by nothing else; we keep that it exists (`agent.model_credential`), never the key, and never log, return or raise it. The router asks a tenant's copy of a model only for the tenant of the run's claim. A key is replaced in place (`/model/update`), never removed first, and all profiles of one agent are of one provider (`runtime/validate.py`). On only with `compose.byok.yaml` (`MODEL_CREDENTIALS`); the gateway's salt key is never changed. A model of `agents/models.yaml` is listed under its provider there, and has a price.
- **Knowledge bases** (ADR-0025): `knowledge/providers.connect` alone names an adapter. A dataset belongs to one knowledge base (`agent.knowledge_source.provider`): pass the provider to `sources.datasets` and `sources.add`. The R2R adapter has not met a server yet.
- **An agent's own checks** (ADR-0026) are fields of `spec.Guardrails`, plain code, off by default; each use emits `guardrail.applied` and counts in `metrics.GUARDED`. A check that asks the model again has its own flag in graph state (`retried` for shape and quoted instructions, `recited` for sources), never another check's. Text the model reads between tags goes through `prompts.fenced`, which makes `<` inert (`made=True` only for text this module built out of fences); an earlier turn through `graph._guarded`. A pattern in `safety.py` is bounded and gets a case in the slow-input test. An answer of a promised shape is never streamed in parts. What an administrator reads (`persistence/overview.py`) is names, states, times and figures: never a message, a tool's arguments or its result. A metric label never takes a value a tenant can make up (an agent's name, a path with an id).
- **The agents dashboard** (`aidashboard/`, served at `/dashboard/`; its `README.md` has the rules): plain modules, no build. The workspace is in the address and each API client belongs to one workspace; never a shared "current" one. A route it calls must be in `docs/api/openapi.json` (`tests/unit/test_dashboard.py`).
- **Tool names** use letters, digits and underscores (`clock_now`), which is what providers accept.
- **A list** pages as the others do (`routes.Limit`, `_cursor`): `before` and `before_id` by time, `after` or `before` by name or number.
- **Errors** are `ApiError(status, code, title)`: RFC 9457 with a stable `code`. Nothing internal in a response.
- **Logs** are JSON with the request id; never a token, a password, a body or message content.
- **Import rules** (`pyproject.toml`, `lint-imports`): only `persistence` imports psycopg, only `api` imports FastAPI. A new package of ADR-0003 is created when it has code, with its rule.
- `/api` is not routed by the gateway: browsers reach it through the BFF, other services over the internal network. The console never holds a token.
- Async psycopg cannot use Windows' default event loop: tests pass a selector loop (`tests/conftest.py`, `LOOP`). The service runs only in its Linux container.
- **Certification** (ADR-0027, `docs/ai-agent-certification/`): a requirement is a control in `certification/controls.yaml` that names its evidence (a test, a line a `tasks.py` command prints, a probe, an attestation); it holds no check of its own. After changing a test's name or a printed `ok` line, run the unit tests: one fails for a reference that no longer resolves. A capability that is missing is `implemented: no` with its gap, never left out. Only a person records a run (`--record`) and fills in owners, attestations and waivers. After editing the catalogue run `certify-catalogue`.
- Never claim a result that was not run: `docs/testing/TEST_REPORT.md` records command and outcome, and what was not run.

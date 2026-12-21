# Release readiness

Phase 6 of the brief: every acceptance criterion marked met or not met with the evidence for it, and what
is still unverified. Written 2026-12-20 against commit `11f3847`.

## The verdict

**Not ready for production, and not claimed to be.** Nothing here has run on a server, and a person cannot
yet reach the agent through a browser: the console loads but has no sign-in on its own host. The service
itself is built and exercised end to end on a real model by live checks, with a real Keycloak token.

Three things stand between this and a first real deployment, none of them in this repository:

1. ~~`platform-db`'s migrations~~ — **done on 2026-12-20**: merged into `dev` (pull request #19), renumbered to V50 to V69 because the design-studio work had taken V13 and V45 to V49 meanwhile.
2. `platform-bff` has no route to this API, and `platform-infra` routes `/bff` only on the web app's host,
   so the console cannot sign in (checked on 2026-12-20 against Traefik's own router list).
3. The realm has no audience for this API, so it accepts tokens minted for `platform-core`.

## The brief's acceptance criteria

| | Criterion | Verdict | Evidence |
|---|---|---|---|
| A | The full infrastructure starts through Docker Compose | **Met, in the platform's shape** | Not one compose file: ADR-0002 makes this service a member of the platform stack. Proven from nothing on 2026-12-20: eleven data volumes removed, then `docker compose up -d` in `platform-infra` applied 213 DDL and 15 DML migrations to an empty database, `up-local.sh identity` rebuilt the realm, and `doctor`, `db-role`, `up`, `smoke` brought the agent up — `docs/testing/TEST_REPORT.md` |
| B | A user can interact with the agent through the browser UI | **Met, but for the person's own click** | `uv run tasks.py console-check`, 10 of 10 on 2026-12-21: sign in on the console's host, a question answered, **the answer streamed — 7 frames over 3.7 s** — an approval raised, decided and written, the client holding a session cookie and no token. The console is built and served, and now shows its sign-in form. Typing the password into it was not done: the delivery run does not put passwords in a browser |
| C | The agent can retrieve knowledge from RAGFlow | **Met** | `uv run tasks.py knowledge-check` (sources, tenant separation, and the appliance stopped), `knowledge-eval` for the evidence floor. Answers carry numbered sources |
| D | Tools through a permission-controlled registry | **Met** | The AgentSpec grants tools by name; `tool_policy` decides every call and runs none; `tests/integration/test_tool_writes.py`, `test_t24_every_admin_route_refuses_a_member` |
| E | Conversations persist and resume | **Met** | Stored in `agent.conversation` and `agent.message`; `tests/integration/test_api_runs.py`, and `failover` resumes a run on another instance |
| F | LangGraph execution is durably checkpointed | **Met** | The Postgres checkpointer with its own pool and tenant per session (ADR-0005), read strictly (`tests/unit/test_checkpoints.py`). `uv run tasks.py failover`: a killed instance's run is finished from its checkpoint by the other, 8 of 8 |
| G | Langfuse captures model and agent traces | **Met** | `uv run tasks.py trace-check`, 9 of 9: a run's trace equals its ledger rows and the day reconciles. Spans also reach the platform's collector (seen in Tempo on 2026-12-20) |
| H | Runtime safety checks prevent unauthorized tool execution | **Met** | 24 threats in `docs/security/THREAT_TESTS.md`: 20 covered, 3 partly, 1 not applicable yet. Tool results are fenced; a writing tool needs an approval; admin routes refuse a member |
| I | Human approval survives an application restart | **Met** | `uv run tasks.py e2e` asks for the approval, restarts the container, and finds the same approval still pending afterwards; approving it then writes the fact and the audit row. Also covered for a shutdown and a killed executor (`test_many_approval_cycles_and_shutdowns_are_not_counted_as_crashes`, `failover`) |
| J | MCP tools discovered and safely executed | **Met** | ADR-0009; every tool pinned by hash, read-only, nothing of a person reaches a server. `uv run tasks.py mcp-check`, 3 of 3 |
| K | Evaluation datasets and automated regression tests | **Met** | 29 golden cases graded by code; 14 gate in the test suite on the mock model; `eval-live` 29 of 29 on Gemini, $0.0205 |
| L | Operational metrics, logs and health checks | **Met, and one alert seen firing** | `/healthz`, `/readyz`, JSON logs with a request id, six Prometheus counters on port 9091, OTLP traces. What reads them is merged in `platform-infra` (pull request #19, 2026-12-20): the scrape target, a thirteen-panel dashboard, three alert rules with promtool tests, and Alloy keeping this service's and the model gateway's logs. On 2026-12-21 one rule was driven end to end: a USER daily budget of 0.0000001 made three answers refuse, `agent_budget_refused_total{scope="USER"}` reached 3, Prometheus moved `AgentBudgetRefusals` to **firing** within 5 s of the scrape, and Alertmanager showed it active with its rendered summary. `AgentWorkFailing` and `AgentRunsFailing` are still promtool tests only |
| M | Failure scenarios are tested | **Partly** | `docs/testing/FAILURE_INJECTION.md`: ten dependencies, six injected. Duplicate requests (idempotency keys) and expired or forged tokens are covered by tests; an invalid model response, a slow dependency, Keycloak and the MCP server are not injected |
| N | Deployable on a VPS by a documented procedure | **Not met** | `docs/operations/DEPLOYMENT.md` and `compose.stage.yaml` exist and the override merges, but nothing has run on a server and the guide itself lists six open prerequisites |
| O | Reproducible local development instructions | **Met** | The clean-room run of 2026-12-20 followed the documented path and nothing else. `doctor` caught the one missing step (the login `agent_app`) and named the command that fixes it. One defect was found and fixed on the way: `knowledge-up` kept an API key that a wiped appliance no longer accepts |
| P | Security and reliability limitations documented | **Met** | `THREAT_TESTS.md`, `FAILURE_INJECTION.md`, `LOAD_TEST.md`, the ADRs, and the "not built" section of every operations document |
| Q | No critical unresolved defect hidden behind a claim of readiness | **Met, by not making the claim** | The open items are listed above and below. Three defects found by the load test were fixed and tested; no known defect is open |

## The cost-governance criteria

| Criterion | Verdict | Evidence |
|---|---|---|
| Every real invocation has recorded usage or an explicit missing-usage error | **Met** | `USAGE_MISSING` is a status, never a zero (`test_missing_usage_is_not_zero`) |
| Every invocation attributed to an execution and a tenant | **Met** | `agent.model_invocation` carries `run_id` and `tenant_id` under forced row-level security |
| Budget reservations are concurrency safe | **Met** | `test_the_hard_limit_holds_when_twenty_holds_race_for_room_for_five` |
| Hard budgets stop further billable calls | **Met** | A refused hold ends the run before any model is called |
| Fallback demonstrated with a deliberately failed primary | **Met** | `test_retries_are_bounded_and_then_the_next_model_answers`; live, with the gateway stopped, both models were tried and recorded |
| Cheaper task routing demonstrated | **Partly** | Built and tested, and switched off in `agents/support.yaml`: with today's two models the sorting call costs more than it saves (measured) |
| Model costs can be compared | **Met** | `uv run tasks.py model-check` prices every model against the gateway's own figure; `GET /admin/costs` reports per model |
| Langfuse displays the actual recorded usage | **Met** | The ledger's own numbers are what the trace carries; `trace-check` compares them |
| Gateway and application records can be reconciled | **Not met** | Reconciliation against Langfuse is built (`tasks.py reconcile`). The gateway's own figure is not reachable: measured on 2026-12-21, `x-litellm-response-cost` is returned when not streaming and **absent on the streaming path the agent uses**, because headers precede the usage. A spend log needs the `litellm` database, which `platform-db` owns (`docs/testing/COST_TESTING.md`) |
| Cost reports accessible through the admin UI | **Met** | A Costs view in the console (`ui/`): spend per day, model and outcome, per person, and today carried to the end of the day, with a plain message for a person without `agent.admin`. Live on 2026-12-21 through the BFF (`console-check` 13 of 13): a member is refused 403, an administrator reads the report, and it carried this conversation's own spend (0.00197260 today, 0.02165324 projected). The page renders its section, inputs and two tables with no console error; nobody has signed in by hand |
| Prices changeable without touching business logic | **Met** | `agents/prices.yaml` with a version recorded on every invocation; the graph names profiles, never models |

## What is unverified

- **Anything on a server.** No deployment, no TLS, no restore, no behaviour under a real network.
- **A person signing in with their own hands.** Everything the console does is proven through the same origin, session and calls; nobody has typed a password into it.
  drives a conversation, because no browser can sign in yet.
- **The browser half of the eighteen-step flow.** The flow itself runs as one command, `uv run tasks.py
  e2e`, and passed on 2026-12-20: a conversation, a tool, a knowledge answer with its source, a streamed
  answer, a restart with an approval pending, the resume, the confirmed write and its audit row. Steps 2
  to 5 go through the API with a real token, not through a browser, because no browser can sign in.
- **Load beyond one instance and one machine**, and nothing longer than a minute.
- **A restore onto a real server**, and whether this service runs against a restored database. A backup
  taken with `platform-infra`'s new `scripts/backup-postgres.sh` was restored into a throwaway server on
  2026-12-20 and brought the agent's schema and rows back; the test also showed that a dump carries no
  roles, so a bare host needs the roles bootstrap before `pg_restore`, and that the `langfuse` database is
  not in the script's list (`docs/testing/TEST_REPORT.md`).
- ~~**The alerts firing.**~~ Done on 2026-12-21: `AgentBudgetRefusals` was driven to `firing` on real data and reached Alertmanager (see criterion L). The other two rules are still only promtool tests.

## Known open items, with their owner

| Item | Owner |
|---|---|
| A BFF route to this API, and `/bff` on the agent's host | `platform-bff`, `platform-infra` |
| An audience for this API in the realm | `platform-infra` |
| The backup script's database list (`langfuse` is missing) and a documented order for restoring onto a bare host (roles before `pg_restore`) | `platform-infra`, `platform-db` |
| The gateway's spend log (database `litellm`) for the last cost criterion | `platform-db` |
| `ticket.create` and `handoff.escalate`, deferred on 2026-12-19 | the owner |
| A remote for this repository, and a pipeline that builds and publishes the image | the owner |

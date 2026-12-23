# Operations runbook

For whoever is on call for the agent service. What to look at, what each symptom means, what to do. Deployment: `DEPLOYMENT.md`. Design behind the behaviour: `docs/adr/`.

Commands are given for a developer's machine (`uv run tasks.py ...`, container names of the local stack). On the stage server the same containers have the same names; the `tasks.py` commands need this repository and `uv` there. **Marked "not exercised"**: a procedure that follows from the design and has not been carried out.

## Where to look

| Question | Where |
|---|---|
| Is it up? | `GET /healthz` (the process), `GET /readyz` (the process and the database as `agent_app`; 503 `NOT_READY` otherwise). The gateway stops routing to an instance whose `/readyz` fails |
| What is it doing? | `docker compose logs -f agent-api`. One JSON object a line, with `request_id`. Never a token, a body or message text. In Grafana, with the monitoring profile up: `{service="platform-aiagent"}` |
| What happened in one conversation? | Its events: `agent.run_event` (also the stream the console reads). Its trace in Langfuse, when tracing is on: session = conversation id, user = the person's id |
| Who did what? | `GET /api/v1/admin/audit` as a tenant's administrator, or `agent.audit_event`: approvals decided, tools that wrote, memory erased, limits changed |
| What did it cost? | `GET /api/v1/admin/costs` per tenant; `agent.model_invocation` and `agent.budget_balance` |
| Is the model gateway up? | `docker compose ps model-gateway`; its log names every provider error with its HTTP status |

| What is this instance doing in numbers? | Its metrics, on port 9091 inside Docker: `wget -qO- http://platform-aiagent:9091/metrics` from any container on the platform's monitoring network. Not published and not routed by the gateway |
| Where is a run's trace? | Langfuse, and Grafana when the collector is configured: both hold the same spans under a trace id derived from the run id. `uv run python -c "from agent_platform.cost import trace_of; print(trace_of('<run id>'))"` |

A dashboard (`ai-agent`), three alert rules and the scrape target are in `platform-infra`, merged there on
2026-12-20 (pull request #19), and Alloy keeps this service's and the model gateway's logs under the labels
`platform-aiagent` and `platform-aiagent-gateway`; Langfuse's containers and RAGFlow are left out on
purpose. All of it works only while that repository's `observability` profile is up: without it nothing
watches this service, `docker compose logs` is the only way to read its logs, and everything below is found
by a person or a failing check.

What a scrape shows, all of this instance only and all reset by a restart:

| Metric | Says |
|---|---|
| `agent_runs_total{outcome}` | Runs that ended: completed, failed, cancelled. A paused run is not counted until it ends |
| `agent_runs_executing` | How many runs this instance has in flight, against `MAX_ACTIVE_RUNS` (8) |
| `agent_model_attempts_total{model,status}` | Every attempt at a model, including the failed ones and the fallbacks |
| `agent_model_cost_usd_total` | What those attempts were charged. The ledger, not this, is the authority |
| `agent_budget_refused_total{scope}` | Answers a hard limit refused |
| `agent_work_failed_total{kind}` | Due work that threw. Anything but zero deserves the log line next to it |

Reading the database for diagnosis is done as an administrator through the platform's own `psql` (`docker exec -i platform-db-local psql -U postgres -d platform`), because `agent_app` sees nothing without a tenant. Read only. Never change `agent.run`, `agent.reservation` or `agent.budget_balance` by hand: their rows are tied together by the transactions that write them.

## Log events worth knowing

| Event (level) | Meaning | Do |
|---|---|---|
| `started` (info) | Start, with environment and the pinned AgentSpec | Check after every deployment |
| `models` (info) | Model names per profile. `mock` means no gateway is configured | On a server the service refuses to start without one; locally, set `MODEL_GATEWAY_URL` |
| `mcp` (info) | The MCP tools registered at start | Fewer than expected: see `mcp_*` below |
| `model_attempt_failed` (warning) | One attempt on one model failed; `error` is its class | Occasional: nothing, the router retried or fell back. Many: "The model does not answer" |
| `triage_skipped` (warning) | The sorting or summary call failed; the run went on without it | Nothing unless constant |
| `run_lease_lost` (warning) | This instance lost a run to another, or to its own next sweep, after stalling past the lease | Occasional after a restart: nothing. Often: the instance is starved (CPU, event loop) |
| `sweep_failed` (error) | The background loop that takes queued, interrupted and due work threw | Usually the database: check `/readyz`. It tries again every second |
| `listen_failed` (warning) | The connection that wakes event streams dropped. It is opened again every 2 seconds; open streams may lag meanwhile | Check the database |
| `work_failed` (error) | One due piece of work (a recovery, an expiry, a reap, housekeeping) threw; its row stays and is tried again | Look at `kind`. Repeating for one row: a defect. A `deadlock detected` in the database log at the same moment is always a defect: keep both log lines, they name the two statements |
| `run_failed`, `run_interrupted`, `heartbeat_failed` (error) | A run ended on an unexpected error (the person gets no answer; reason `internal error`), was cut off and left to recovery, or could not renew its lease | The stack trace is in the line. `run_failed` is a defect unless the database was away |
| `tracing_failed` (warning) | Langfuse could not be reached. No run is affected | Check `LANGFUSE_HOST` and the keys |
| `mcp_server_unavailable` (error) | An MCP server did not answer at start: its tools are not offered until the next start | Fix the server, restart the service |
| `mcp_tool_changed`, `mcp_tool_missing` (error) | A tool is not what `agents/mcp.yaml` pinned, or is gone: not offered | Read the new definition (`uv run tasks.py mcp-pins`), put the hash in the file in a reviewed change, release |
| `knowledge_foreign_passage` (error) | RAGFlow returned a passage of a dataset that was not asked for; it was dropped | Should never happen: treat as a tenant-separation incident, keep the log line, look at the appliance |
| `unhandled_error` (error) | A request failed in a way no rule covers; the person saw a 500 with a request id | Find the line by `request_id`; it is a defect |

## Stop everything

`RUNS_ENABLED=false` in the server's `.env`, then `docker compose up -d agent-api`. New messages are refused with 503
`RUNS_DISABLED`, no run is claimed or continued, and nothing is lost: runs keep their state and go on when the
setting is `true` again and the service is restarted. Decisions, closing and cancelling still work meanwhile.
It stops the whole release; there is no stop for one tenant or one agent yet.

## A run, and when it is stuck

A run that executes for longer than its agent's `limits.max_run_seconds` (300 by default) ends as FAILED with the
reason "time limit". The wait for a person's decision does not count.

`QUEUED` → `RUNNING` → `COMPLETED`, `FAILED` or `CANCELLED`; `RUNNING` → `WAITING_APPROVAL` → `RESUMING` → `RUNNING` when a person has to confirm. Every state that needs somebody to act later has a row in `agent.pending_work` with a due time; every instance sweeps those rows once a second.

```sql
SELECT status, count(*), min(created_at) FROM agent.run
WHERE status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED') GROUP BY 1;
SELECT kind, count(*), min(due_at) FROM agent.pending_work GROUP BY 1;
```

| What you see | Meaning | Do |
|---|---|---|
| `RUNNING` with `lease_expires_at` in the future | Executing | Nothing |
| `RUNNING` with the lease long past, and a `RECOVER` row that is due | No instance is sweeping | Is any instance up and `/readyz` 200? Look for `sweep_failed`. A healthy instance takes it within seconds |
| `QUEUED` and growing | More work than `MAX_ACTIVE_RUNS` allows: an instance answers about 8 divided by the seconds a run takes, each second (`docs/testing/LOAD_TEST.md`). Queued runs start oldest first, so everybody waits about equally | A second instance, or a higher `MAX_ACTIVE_RUNS` (it raises checkpoint connections by the same number) |
| `WAITING_APPROVAL` | A person has not answered. It expires after 24 hours (`APPROVAL_EXPIRY`) and the run ends | Nothing. The person, or for a staff approval somebody with `agent.approve`, decides in the console |
| `FAILED` with reason `model unavailable` | Every model of the profile failed. The person got no answer | "The model does not answer" |
| `FAILED` with reason `abandoned after repeated attempts` | The run was recovered again and again without finishing, and was given up | Read the log for that run id: something kills its executor each time |
| `FAILED` with reason `internal error` | An unexpected error in the run: `run_failed` in the log | A defect |
| A conversation answers 409 `CONVERSATION_BUSY` | Its last run has not ended | `POST /api/v1/runs/{id}/cancel` as the person; a waiting run ends at once, an executing one at its next step |

After an instance dies, its runs are taken over when their lease (30 seconds) runs out. Measured locally with `uv run tasks.py failover` on 2026-12-19: the other instance took the run 31 seconds after the run had started, and it ended 46 seconds after the kill, with one answer stored and the half-streamed one withdrawn.

## The model does not answer

Symptoms: runs end `FAILED`, people see no answer; `model_attempt_failed` repeats.

1. `docker compose logs --since 10m model-gateway`: the provider's status is there.
2. **429 from the provider**: its quota. The router waits 2 then 4 seconds and tries the other model; a quota per minute outlasts that. Seen on 2026-12-19 during an evaluation run of 63 calls in four minutes. Wait, or raise the quota at the provider. The service's own limits (`RATE_USER_PER_MINUTE`, `RATE_TENANT_PER_MINUTE`) are on messages, not on model calls.
3. **401 or 403**: the provider key is wrong or revoked: "Change a secret".
4. **Gateway unhealthy or restarting**: `docker compose up -d model-gateway`. Its configuration is `gateway/config.yaml`; a model named in `agents/models.yaml` must exist there and have a price in `agents/prices.yaml`, or it is not called.
5. `uv run tasks.py model-check` calls every configured model once and compares usage and price (a fraction of a cent).

A model that fails three times in a row is left alone for a while and the next of the chain answers; that state is per instance and is lost on restart.

## People are told they have reached a limit

The fixed answer about the budget, with event `budget.warning` (`hard: true`) and the scope (`USER`, `TENANT` or `RUN`).

- What is in effect: `GET /api/v1/admin/budgets` as the tenant's administrator. Defaults are `USER_DAILY_BUDGET` and `TENANT_DAILY_BUDGET`, per UTC day; they start again at 00:00 UTC.
- A person's or everybody's limit in a tenant: `PUT /api/v1/admin/budgets/user` (permission `agent.admin`). The tenant's own total: `PUT /api/v1/admin/tenants/{id}/budget`, platform administrator only.
- `model.downgraded` means a soft limit was passed and the cheaper model answers; it is not an error.
- HTTP 429 `RATE_LIMITED` with `Retry-After: 60` is the message rate limit, not money.

Money that looks wrong: `agent.reservation` rows with status `ORPHANED` were charged in full because an instance died between the provider's answer and its settlement; that is intended and visible, not a leak. `HELD` rows older than five minutes should not exist: the sweep reaps them.

## Knowledge is away or wrong

- **RAGFlow down:** runs still end with an answer, without sources, saying the knowledge base could not be reached (checked live: `uv run tasks.py knowledge-check`). `docker ps --filter name=platform-aiagent-ragflow`; `uv run tasks.py knowledge-up` starts it again and is safe to repeat.
- **Answers without a source where there should be one:** the evidence floor (`retrieval.min_score` in `agents/support.yaml`) may be cutting the passage. `uv run tasks.py knowledge-eval` shows what each floor keeps on the evaluation corpus. Event `answer.uncited` marks an answer that had passages and cited none.
- **A tenant has no knowledge at all:** no row in `agent.knowledge_source` for it. `uv run tasks.py knowledge-ingest <tenant-id> customer <file>...`.

## A person asks for their data to be erased

- What the assistant remembers about them: they can do it themselves (`DELETE /api/v1/memory`); an administrator of the tenant does it with `DELETE /api/v1/admin/users/{user_id}/memory`. Both remove every fact with all its versions and every episode, and write an audit row with the count.
- **Open:** there is no API to delete a person's conversations, runs and events, and traces in Langfuse are not deleted by anything here. Until built, that part of an erasure is done by the platform's administrator in the database and in Langfuse, by hand, and recorded.

## Change a secret

| Secret | How | Effect |
|---|---|---|
| `AGENT_DB_PASSWORD` | Set the new value in `.env`; locally `uv run tasks.py db-role` (it alters the login), then `uv run tasks.py up` | A short interruption while the service restarts. Do both together: between them the running service cannot open new connections |
| `GEMINI_API_KEY` | New key at the provider, set it, `docker compose up -d model-gateway`, revoke the old one | Calls fail for the seconds the gateway restarts; the router retries |
| `LITELLM_MASTER_KEY` | Set it; restart the gateway and the service together | As above. RAGFlow's embedding model is registered with this key too: run `uv run tasks.py knowledge-up` again |
| `RAGFLOW_API_KEY` | **Not exercised.** The key is made by `knowledge-up` on the first start and written to `.env` | |
| Langfuse keys | New keys in the Langfuse project, set them, restart the service | Traces sent with the old keys in the meantime are lost; no run is affected |

No secret is in the image, in a log or in a commit; `uv run tasks.py check` scans every commit.

## Change the assistant's behaviour

Instructions, tools granted, limits, retrieval settings (`agents/support.yaml`), prices (`agents/prices.yaml`), model chains (`agents/models.yaml`) and MCP pins (`agents/mcp.yaml`) are files of the image. A change is: raise `version` in the AgentSpec, run the tests and `uv run tasks.py eval-live`, release a new image. Every run records the spec version and hash, the price version and the prompt version it ran with. There is no switch to change any of it on a running service, and no per-tenant pin yet (ADR-0018, not built).

A new provider price: change `agents/prices.yaml` with a new `version`. A model without a price there is never called.

## Checks to run after a change or an incident

| Check | Proves | Cost |
|---|---|---|
| `uv run tasks.py smoke` | Gateway, health, sign-in, one answered message | None on the mock model |
| `uv run tasks.py trace-check` | A run's trace equals its ledger rows; the day reconciles | A fraction of a cent |
| `uv run tasks.py failover` | A killed instance's run is finished by another | About a minute |
| `uv run tasks.py approval-check`, `memory-check`, `knowledge-check`, `mcp-check` | The four features end to end on the real model | Fractions of a cent, one to two minutes each |
| `uv run tasks.py eval-live` | All 29 golden cases | About two cents, six minutes |
| `uv run tasks.py reconcile [date]` | Ledger against Langfuse for a UTC day | None |

Run back to back they can meet the provider's quota (429): leave a minute between them.

## Backup and restore

The service keeps nothing outside the platform's PostgreSQL except what its appliances hold:

| Data | Where | Backed up by |
|---|---|---|
| Conversations, runs, events, approvals, memory, ledger, audit | Schemas `agent` and `agent_checkpoint` of the platform database | The platform's PostgreSQL backup (`platform-infra`) |
| Documents and their embeddings | RAGFlow's own volumes (MySQL, Elasticsearch, MinIO) | **Nothing yet.** They can be rebuilt by ingesting the source documents again, which the tenant must still have |
| RAGFlow's passwords | `knowledge/ragflow/secrets.env` on the machine | With the machine's other secrets |
| Traces | Langfuse (cloud, or the local volumes) | Langfuse Cloud's own; the local volumes by nothing |

**Not exercised:** no restore of the agent's schemas has been carried out or tested. After a restore to an earlier point, expect: runs that were executing at that point are recovered and executed again from their checkpoint; `agent.knowledge_source` may name datasets RAGFlow no longer has, or miss ones it has (searches of a missing dataset return nothing); traces in Langfuse exist for runs the database no longer knows (`reconcile` lists them in its note line).

## Known gaps an operator should know

- No alert has ever been seen firing: the three rules pass promtool's unit tests and nothing more.
- Logs reach Loki only while the monitoring profile is up, and are kept there for 72 hours.
- Nothing says that traces are being dropped when Langfuse or the collector is away (`docs/testing/FAILURE_INJECTION.md`).
- One instance on the stage server: a restart is a gap of up to 30 seconds for runs in flight.
- No retention for `agent.audit_event`, `agent.run_event` or closed conversations; memory episodes expire after `memory.episode_days` and idempotency keys after a day.
- The rate limit counts without locking: a burst of simultaneous messages can pass it by a few.
- Provider-reported token usage is trusted; nothing compares it with the provider's invoice.

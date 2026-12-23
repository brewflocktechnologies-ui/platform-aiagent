# Performance and scalability (Gates 09 and 10)

Sections 1 to the end are a static assessment: code, tests, Compose files and docs were read. The section "Measured on 2026-12-22" was added afterwards from live runs.

Finding labels: **VERIFIED IN CODE**, **VERIFIED BY TEST** (the test exists; it was not run here), **CONFIGURED BUT NOT VERIFIED**, **MISSING**, **UNKNOWN / NOT ACCESSIBLE**.
Paths without a prefix are under `src/agent_platform/`.

**No latency, throughput, availability or recovery SLO exists in this repository.** No pass threshold below is a requirement; a proposed one is marked PROVISIONAL.

## 1. Local runtime topology (as designed)

| Container | Source | Limit (memory; no CPU limit anywhere in this repository) | Networks | Published port |
|---|---|---|---|---|
| `platform-aiagent` (one uvicorn process) | `compose.yaml:12-91`, `Dockerfile:22-23` | 512 MB | platform-local, platform-db-net, models, tracing (+ platform-observability with `compose.monitoring.yaml`) | none; 8000 and metrics 9091 inside Docker |
| `platform-aiagent-gateway` (LiteLLM, profile `models`) | `compose.yaml:97-119` | 1 GB | models | none |
| Langfuse web, worker, ClickHouse, Redis, MinIO (profile `observability`) | `compose.yaml:126-265` | 1.5 GB, 1.5 GB, 3 GB, 512 MB, 512 MB | tracing (+ db, gateway) | none |
| RAGFlow, Elasticsearch, MySQL, MinIO, Kvrocks, NATS (own project) | `knowledge/ragflow/compose.override.yaml` | 2 GB, 2 GB, 2 GB, 512 MB, 512 MB, 256 MB | ragflow, models | none |
| Platform: PostgreSQL, Traefik, Keycloak, NATS, Centrifugo, Valkey | `INFRA/platform-infra/compose.yaml` | 1 GB, 256 MB, 1 GB, 512 MB, 512 MB, 256 MB | platform-local, platform-db-net | 127.0.0.1 only |

Connections of one instance as `agent_app`: main pool 10 (`persistence/db.py:52`), checkpoint pool `max_active_runs` = 8 (`persistence/checkpoints.py:47`, `api/app.py:81`), one `LISTEN` (`persistence/notify.py`): 19. `docs/operations/DEPLOYMENT.md:112` says 18 and omits the listener. VERIFIED IN CODE.

Queueing: no broker and no worker process. `agent.run` plus `agent.pending_work`, swept once a second by each API instance (`runtime/lifecycle.py:124-195`, ADR-0006). VERIFIED IN CODE.

## Measured on 2026-12-22

Three runs of `uv run tasks.py five-users` on one developer machine (Windows 11, 24 logical cores; Docker has 24 CPUs, 17.6 GiB), the real model through the gateway (gateway configured; provider keys set for: gemini; balanced = gemini-3.5-flash-lite, gemini-3.1-flash-lite) and RAGFlow. Five Keycloak test users of two throwaway tenants, 51 messages a run, one warm-up message each before the measured part. Every figure is read from the database or from `docker stats`; the last column says where. Evidence of run C: `artifacts/agent-certification/platform/b2c911b05faf/20261222T221910Z-local-full-b2c911b05faf/five-users.log` and `measurements.json` (git-ignored, on the machine that ran it). Runs A and B were run by hand before the certification run; their output is not kept in the repository.

- **A, unpaced** (21:25 UTC): each person sends the next message five seconds after an answer.
- **B, paced** (21:35 UTC): `--pace 60`, all five send together once a minute.
- **C, paced, inside `certify --profile local-full`** (run `20261222T221910Z-local-full-b2c911b05faf`), after the live evaluation had used the same provider account for six minutes.

| Figure | A unpaced | B paced | C paced (certification run) | From |
|---|---|---|---|---|
| People at the same time | 5 | 5 | 5 | agent.run: created_at and finished_at overlap |
| Tenants | 2 | 2 | 2 | the test's two throwaway tenants |
| Pace | n/a | all five send together every 60 s | all five send together every 60 s | the test's --pace |
| Messages sent (requests) | 51 | 51 | 51 | the test's own count |
| Runs completed of runs started | 42 of 51 | 51 of 51 | 51 of 51 | agent.run.status |
| Run statuses | {'FAILED': 9, 'COMPLETED': 42} | {'COMPLETED': 51} | {'COMPLETED': 51} | agent.run.status |
| Wall time of the measured part, seconds | 359.2 | 661.8 | 663.9 | the test's clock |
| Turn as the person sees it, seconds: p50 / p95 / p99 / mean / longest | 5.6 / 91.6 / 92.0 / 23.53 / 92.0 | 4.1 / 10.7 / 12.2 / 4.9 / 12.3 | 9.3 / 17.9 / 22.5 / 10.0 / 28.1 | client in the service's container: from POST until the answer is listed |
| Run, seconds: p50 / p95 / p99 / mean / longest | 3.9 / 8.98 / 10.51 / 4.43 / 11.16 | 3.78 / 10.75 / 11.93 / 4.62 / 11.95 | 8.83 / 18.32 / 24.93 / 9.72 / 27.74 | agent.run: finished_at - created_at |
| Wait before a run starts, seconds: p50 / p95 | 0.01 / 0.01 | 0.01 / 0.01 | 0.01 / 0.01 | first run.started event - run.created_at |
| Time to first text, seconds: p50 / p95 | 3.63 / 8.75 | 3.59 / 9.91 | 8.64 / 18.24 | first message.delta event - run.created_at (runs that streamed text) |
| Model call, milliseconds: p50 / p95 | 701 / 3893 | 1325 / 5220 | 400 / 6564 | agent.model_invocation.latency_ms |
| Model calls, by status | {'FAILED': 35, 'OK': 80} | {'OK': 99} | {'FAILED': 106, 'OK': 94} | agent.model_invocation.status (one row an attempt: a retry is a row) |
| Model calls, by model | {'gemini-3.5-flash-lite': 60, 'gemini-3.1-flash-lite': 55} | {'gemini-3.5-flash-lite': 99} | {'gemini-3.5-flash-lite': 139, 'gemini-3.1-flash-lite': 61} | agent.model_invocation.model |
| Tokens: input / output | 87647 / 1904 | 108449 / 2099 | 101976 / 2151 | agent.model_invocation |
| Cost, dollars (our price list) | 0.02828415 | 0.03778220 | 0.03120195 | agent.model_invocation.cost; embedding calls of the knowledge base are not in it |
| Tools that ran | {'clock_now': 3, 'knowledge_search': 30, 'mcp_local_add_business_days': 2, 'mcp_local_convert_units': 4} | {'clock_now': 4, 'knowledge_search': 37, 'mcp_local_add_business_days': 2, 'mcp_local_convert_units': 4, 'memory_write': 1} | {'clock_now': 3, 'knowledge_search': 33, 'mcp_local_add_business_days': 2, 'mcp_local_convert_units': 4, 'memory_write': 1} | agent.run_event tool.completed |
| Tool latency | not recorded | not recorded | not recorded | no event or column holds it: control of gate 09 fails |
| Retrieval latency | not recorded | not recorded | not recorded | no event or column holds it: control of gate 09 fails |
| Database latency | not recorded | not recorded | not recorded | not instrumented |
| platform-aiagent: highest CPU % / memory MiB | 73 / 267 | 33 / 281 | 119 / 282 | docker stats, sampled during the measured part |
| platform-aiagent-gateway: highest CPU % / memory MiB | 7 / 682 | 7 / 690 | 16 / 690 | docker stats, sampled during the measured part |
| platform-aiagent-ragflow: highest CPU % / memory MiB | 6 / 407 | 6 / 372 | 7 / 331 | docker stats, sampled during the measured part |
| platform-db-local: highest CPU % / memory MiB | 12 / 141 | 10 / 157 | 10 / 222 | docker stats, sampled during the measured part |

What the three runs show:

1. **The first bottleneck is the provider account, not the platform.** The configured key is a free-tier key: 15 requests a minute for each model (the provider's refusal names the quota `GenerateRequestsPerMinutePerProjectPerModel-FreeTier`). Unpaced, 9 of 51 runs ended `FAILED (model unavailable)` after 35 refused attempts on both models of the chain. Control G09-42 fails on this.
2. **The router spends its attempts before the provider would accept one.** The refusals asked for 27 to 43 seconds; the router retries within 0.2 to 10 seconds and then falls back (`models/router.py`). Control G08-29 fails on this.
3. **Paced to the quota, all 51 runs completed in both runs**, but run C shows the cost of throttling: 106 of 200 attempts were refused and the median run took 8.8 s instead of 3.8 s. Latency on this account depends on what else used the account in the same minute.
4. **No queueing inside the platform at this load**: a run started 0.01 s after it was created (8 execution slots, 5 people).
5. **Resource use is small**: the service stayed under 300 MiB of its 512 MiB limit; its CPU peak (119 % of one core in run C) coincides with the retries.
6. **Answer quality under concurrency**: in run B one answer failed its grader because the test's own expectation was wrong (corrected before run C). In run C one answer of user 3 said it found nothing about a student discount and still cited `refunds.md`; the grader for "no source when nothing answers" fails it. The other 50 answers passed their graders. In run A the graded failures were the nine failed runs and one "no phone number" answer that cited `sla.md`.
7. **Cross-tenant attempts were refused in all three runs** (403 for another tenant's header, 404 for another tenant's conversation), and no answer of one tenant held the other tenant's canary code.

Not measured: tool latency, retrieval latency and database latency (nothing records them: controls of gate 09), throughput beyond five people on a real model, a second instance on a real model, anything on a server. `tasks.py load` (mock model, rising numbers of conversations) ran in the same certification run and exited 0; its figures are in `load.log` of the evidence folder and are not capacity figures either.

No figure above is judged against a target: no service level objective exists. The targets in the manifests are PROVISIONAL.

## 2. Gate 09: what is measured

| Item | Where it is recorded | Finding |
|---|---|---|
| API request latency | Histogram `agent_http_request_seconds` by method, route, status (`observability/metrics.py:34`, `api/app.py:167`). Event stream excluded; a 500 is not observed (see 3.4). The `request` log line has no duration (`api/app.py:174`) | VERIFIED IN CODE |
| Run execution time | Histogram `agent_run_executing_seconds` (`metrics.py:22`, `lifecycle.py:325`); `agent.run.executing_ms`. A paused segment is stored but observed in the histogram only when the run ends, with the last segment's time only | VERIFIED IN CODE |
| Node latency | Only as gaps between `node.entered` event timestamps (`runtime/graph.py:161`). No node span or metric | MISSING |
| P50/P95/P99 | Derivable from the histograms (widest bucket 5 s for requests, 160 s for runs) and computed by `tasks.py load` from database timestamps (`tasks.py:1773-1790`). No dashboard percentile verified | VERIFIED IN CODE |
| Time to first token | Not recorded. Derivable: first `message.delta` event `created_at` minus `run.created_at`. Includes the 100 ms delta batching (`graph.py:260`) | MISSING |
| End-to-end response time | `run.created_at` to `run.finished_at`; used by `load` only. No metric | VERIFIED IN CODE |
| Model latency | `agent.model_invocation.latency_ms` per attempt; histogram `agent_model_attempt_seconds` by model and status (`metrics.py:28`, `models/metering.py:94`) | VERIFIED IN CODE |
| Tool latency | Only the duration of the tool span (`graph.py:383-430`), so none when tracing is off | MISSING |
| Retrieval latency | No own span, metric or column; `knowledge_search` appears as a tool span. ADR-0007's event `retrieval.completed` is not emitted | MISSING |
| Database latency | Nothing. `statement_timeout` 60 s and `lock_timeout` 10 s for `agent_app` (`DB/platform-db/deploy/ops/bootstrap/roles.sql:106-107`); no pool-wait figure | MISSING |
| Queue wait | `run.started` event time minus `run.created_at` (`tasks.py:1776`). No metric, no queue-depth gauge | VERIFIED IN CODE |
| Tokens | Per attempt in the ledger (input, output, cache read, cache write); `GET /admin/costs`. No Prometheus token counter. Embedding calls of RAGFlow go through the gateway and are not metered | VERIFIED IN CODE |
| Memory and CPU | Prometheus client's default `process_*` series on 9091 (library behaviour, not scraped here); `docker stats` sampling in `load`; host `node-exporter` in platform-infra. No per-container metric, dashboard panel or alert | CONFIGURED BUT NOT VERIFIED |

## 3. Gate 10: what each record carries

| Field | Run events (`agent.run_event`) | Ledger (`model_invocation`) | Traces | Logs |
|---|---|---|---|---|
| Run id | yes | yes | yes (trace id derived from it) | some events only |
| Conversation / thread id (thread = run id, `runtime/agent.py:145`) | yes | via run | yes | no (only inside request paths) |
| Tenant id | yes | yes | yes (run span) | almost never (`budget_changed` only) |
| Agent version | via `run.versions.spec` | via run | yes | `started` only |
| Graph version | **no** | **no** | **no** | **no** |
| Prompt version | via `run.versions.prompts` (`runtime/agent.py:180`) | via run | no | no |
| Model | no (`model.downgraded` has a profile) | yes | yes | `model_attempt_failed` |
| Provider | no | **no** | **no** | no |
| Node | `node.entered` | `node` | **no node spans** | no |
| Durations | timestamps only | `latency_ms` | span times | none |
| Retries | `run.started` carries the attempt epoch | one row per attempt; `counters.recoveries` | one generation span per attempt | per failed attempt |
| Tokens, cost | no | yes | yes, the ledger's figures | no |
| Errors | `run.failed` reason | `error` class | span status | error events |
| Guardrail decisions | `guardrail.applied`, `answer.uncited`, `answer.misshapen`, `tool.denied` | n/a | **no** | no |
| Approvals | `approval.requested/resolved`; `agent.approval`; `agent.audit_event` | n/a | **no** | no |

### 3.1 Tracing

- Run span, one generation span per model attempt, one tool span per tool call (`observability/tracing.py:131-222`, `models/router.py:148`, `runtime/graph.py:383`). VERIFIED BY TEST (`tests/unit/test_tracing.py`, in-memory exporter).
- Sent to Langfuse and/or an OTLP collector. Never confirmed against a real collector for this report: CONFIGURED BUT NOT VERIFIED.
- No FastAPI, httpx or psycopg instrumentation and no context propagation to the gateway or RAGFlow, although ADR-0016 decision 4 names them. MISSING.
- With `TRACE_CONTENT=true`, prompts, raw model output and tool arguments go to Langfuse **and** the collector without the secret patterns applied to them (`router.py:25,148,188`; `tracing.py:193,216`). Default off. VERIFIED IN CODE.
- Spans dropped by an unreachable exporter are not counted (`docs/testing/FAILURE_INJECTION.md`). MISSING.

### 3.2 Logs

JSON with `request_id` (`observability/logging.py:14-19`). `run_id`, `tenant_id`, `conversation_id` and trace id are not bound, and `model_attempt_failed` has no run id (`router.py:169`): a failed attempt cannot be tied to a run from logs. ADR-0016 decision 5 names a redaction processor; there is none, so redaction rests on call sites not logging content, plus one test (`test_t20_what_people_write_and_their_tokens_stay_out_of_the_logs`). `log.exception` writes full tracebacks, whose driver messages can quote values. MISSING (processor, correlation).

### 3.3 Metrics and alerts

Nine series families (`metrics.py:21-47`). `platform-infra` has a scrape target, a dashboard and three alerts (`AgentWorkFailing`, `AgentRunsFailing`, `AgentBudgetRefusals`). No alert on latency, queue age, saturation, provider 429 or dropped spans. CONFIGURED BUT NOT VERIFIED. `docs/operations/RUNBOOK.md` ("No alert has ever been seen firing") contradicts `docs/PROJECT_STATUS.md` (one seen firing on 2026-12-21).

### 3.4 Errors

`api/errors.py` has no handler for pool timeout or database errors: they become 500 `INTERNAL_ERROR`, not 503. The catch-all handler runs outside the request middleware (Starlette's design), so a 500 gets no histogram sample, no `request` line and no security headers. VERIFIED IN CODE.

### 3.5 Audit

`persistence/audit.py:25`: approval decisions, writing-tool executions, memory erasure, limit changes (and others per route), in the same transaction, insert and read only. VERIFIED BY TEST (`test_t19_the_service_cannot_rewrite_its_own_records`). No retention rule. 

## 4. Scalability architecture review

Status: present / partly / absent.

### Application architecture

| Principle | Status | Evidence | Finding |
|---|---|---|---|
| Stateless API handlers | present | state in PostgreSQL; per process only tasks, breaker, client caches (ADR-0006) | VERIFIED BY TEST (`test_a_killed_executor_is_replaced_and_what_it_still_writes_is_refused`) |
| Separate execution workers | absent (deliberate) | runs are asyncio tasks in the API process, `runtime/lifecycle.py:213` | VERIFIED IN CODE |
| Shared durable state | present | runs, events, checkpoints, ledger in PostgreSQL | VERIFIED IN CODE |
| Async I/O for external calls | present | psycopg async, `astream`, httpx | VERIFIED IN CODE |
| Bounded parallel execution | present | 8 runs per instance, `lifecycle.py:121` | VERIFIED BY TEST (`test_messages_arriving_together_do_not_pass_the_limit_of_runs_an_instance_executes`) |
| Backpressure | partly | section 5 | VERIFIED IN CODE |
| Graceful cancellation | present | checked at node boundaries, `graph.py:156-163`; a model call in flight is not interrupted | VERIFIED BY TEST (`test_cancelling_an_executing_run_stops_it_at_the_next_step`) |
| Explicit concurrency limits | partly | runs, tenant cap (`settings.py:35-36`); none for streams, providers or HTTP connections | VERIFIED IN CODE |
| Request and execution budgets | partly | money per run/user/tenant, model and tool call counts; **no wall-clock limit for a run** | VERIFIED IN CODE |

### LangGraph execution

| Principle | Status | Evidence | Finding |
|---|---|---|---|
| Checkpointer | present | PostgreSQL saver that proves the claim on every write, `persistence/checkpoints.py:61` | VERIFIED BY TEST (`test_an_executor_that_lost_its_run_cannot_store_a_checkpoint`) |
| Durable execution | present | `durability="sync"`, `agent.py:159` | VERIFIED BY TEST (`test_killed_at_every_node_boundary_the_run_still_completes_once`) |
| Thread-scoped state | present | thread id = run id, `agent.py:145` | VERIFIED IN CODE |
| Separate long-term memory | present | `persistence/memory.py` | VERIFIED IN CODE |
| Bounded iterations | present | `max_model_calls` 6, `max_tool_calls` 8 (`agents/support.yaml`) | VERIFIED BY TEST (`test_t17_a_model_that_never_stops_calling_tools_is_stopped_at_the_limits`) |
| Node timeouts | absent | model attempt 60 s (`router.py:89`), tool 20-25 s; a writing tool and a node have none | MISSING |
| Retry policies | present | 2 retries per model, chain, breaker (`router.py:87-183`); recoveries capped at 3 | VERIFIED BY TEST (`test_retries_are_bounded_and_then_the_next_model_answers`) |
| Idempotent side effects | present | `agent.tool_execution`, approval used once | VERIFIED BY TEST (`test_t12_a_write_happens_once_when_the_executor_dies_right_after_it`) |
| Version compatibility | partly | spec, prices, prompts pinned; no graph/state version; an older image may not read a newer checkpoint (`DEPLOYMENT.md`, Roll back) | MISSING |
| Worker restart recovery | present | lease 30 s, heartbeat 10 s, sweep | VERIFIED BY TEST (`test_shutdown_gives_the_lease_back`) |

### LLM gateway and providers

| Principle | Status | Evidence | Finding |
|---|---|---|---|
| Provider abstraction | present | LiteLLM plus `models/catalogue.py` | VERIFIED IN CODE |
| BYOK | present | `models/vault.py`; not verified with a real key | VERIFIED BY TEST (`test_a_tenant_with_its_own_key_is_answered_with_it_and_recorded_under_the_models_name`) |
| Per-tenant budgets | present | `persistence/ledger.py:114-137` | VERIFIED BY TEST (`test_the_hard_limit_holds_when_twenty_holds_race_for_room_for_five`) |
| Model allowlists | present | definition may choose only offered profiles | VERIFIED BY TEST (`test_a_definition_can_only_choose_among_what_the_release_offers[changes2-profile]`) |
| Rate limits | partly | messages only: 20/min person, 300/min tenant; counted without a lock (`runs.py:145-155`); none on model calls or tokens | VERIFIED BY TEST (`test_t17_a_person_and_a_tenant_may_send_only_so_many_messages_a_minute`) |
| Provider-specific concurrency | absent | no semaphore per provider or model | MISSING |
| Request timeouts | present | 60 s router, 120 s gateway (`gateway/config.yaml`). Worst case per model call: 2 models x 3 attempts x 60 s | VERIFIED IN CODE |
| Token limits | present | `max_context_tokens` 12000, `max_output_tokens` 1024 | VERIFIED BY TEST (`test_a_full_context_loses_parts_in_a_fixed_order_and_keeps_the_question`) |
| Cost tracking | present | ledger hold and settle | VERIFIED BY TEST (`test_a_run_is_metered_and_nothing_stays_on_hold`) |
| Fallback routing | present | chain within a profile, `agents/models.yaml` | VERIFIED BY TEST (`test_retries_are_bounded_and_then_the_next_model_answers`) |
| Provider failure handling | present | backoff on 429, breaker, clean run failure | VERIFIED BY TEST (`test_when_no_model_answers_the_caller_is_told`) |
| Fallback keeps guarantees | present | a chain is one provider; a tenant key never falls back to the platform key of that provider | VERIFIED BY TEST (`test_a_refused_tenant_key_never_falls_back_to_the_platforms_key_for_that_provider`) |

### RAG scaling

| Principle | Status | Evidence | Finding |
|---|---|---|---|
| Independent retrieval adapters | present | `knowledge` port; RAGFlow, R2R (R2R never met a server) | VERIFIED IN CODE |
| Tenant-scoped indexes | present | datasets per tenant from `agent.knowledge_source`, `agent.py:695` | VERIFIED IN CODE |
| Metadata filtering | partly | audience chooses datasets; no document metadata filter | VERIFIED IN CODE |
| Retrieval observability | absent | section 2 | MISSING |
| Bounded top-k | present | `top_k` 5, `knowledge/ragflow.py:40` | VERIFIED IN CODE |
| Hybrid retrieval | present | `keywords_similarity_weight` 0.3 | VERIFIED IN CODE |
| Reranking | absent (optional) | none | MISSING |
| Ingestion workers | absent | CLI `knowledge-ingest`; appliance parses | MISSING |
| Embedding version management | absent | model named at the gateway only | MISSING |
| Indexing status | partly | polled during ingest, not stored (`ragflow.py:95`) | VERIFIED IN CODE |
| Deletion propagation | partly | `delete_dataset` exists; no document deletion path | MISSING |
| Retrieval caching | absent | none | MISSING |

### Storage and data

| Principle | Status | Evidence | Finding |
|---|---|---|---|
| Persistent checkpoints | present | schema `agent_checkpoint` | VERIFIED IN CODE |
| Relational metadata | present | schema `agent` | VERIFIED IN CODE |
| Vector isolation | partly | one RAGFlow account for all tenants; isolation is the dataset list and a foreign-passage drop (`ragflow.py:56-60`) | VERIFIED IN CODE |
| Connection pooling | present | two pools; no acquisition timeout set (library default) | VERIFIED IN CODE |
| Indexing | present | `platform-db` `V5x.2`-`V73.2` index migrations; query plans not checked | CONFIGURED BUT NOT VERIFIED |
| Query timeouts | present | 60 s / 10 s role settings; no connect timeout | CONFIGURED BUT NOT VERIFIED |
| Backup and restore | partly | `INFRA/platform-infra/scripts/backup-postgres.sh` dumps `platform`, `keycloak`, `unleash`; **not `litellm` (tenant keys) or `langfuse`**; no RAGFlow volumes | VERIFIED IN CODE |
| Data retention | partly | memory episodes, idempotency keys only. Nothing prunes `run_event` (a row per 100 ms of streaming), checkpoints or audit | MISSING |
| Tenant-aware access | present | forced row-level security, `persistence/db.py` | VERIFIED BY TEST (`test_t3_every_agent_table_has_forced_row_level_security`) |

### Resource efficiency

| Principle | Status | Evidence | Finding |
|---|---|---|---|
| Bounded context | present | `prompts.fit`, `graph.py:268` | VERIFIED BY TEST (`test_a_full_context_loses_parts_in_a_fixed_order_and_keeps_the_question`) |
| Token budgets | partly | money budgets and per-call token caps; no per-tenant token budget | VERIFIED IN CODE |
| Controlled tool parallelism | present | tools run one after another, `graph.py:379` | VERIFIED IN CODE |
| Safe caching | present | specs, JWKS, tenant model clients (256) | VERIFIED IN CODE |
| Connection reuse | partly | pools and httpx clients; a new process per MCP call (`mcp_adapter/__init__.py`) | VERIFIED IN CODE |
| No unbounded history in memory | present | `history_messages` 20. But `GET .../messages` returns the **oldest** 200 (`persistence/conversations.py:76`), so later messages of a long conversation are unreachable | VERIFIED IN CODE |
| Measure before optimising | present | `docs/testing/LOAD_TEST.md`, mock model only | VERIFIED IN CODE |

### Observability

| Principle | Status | Evidence | Finding |
|---|---|---|---|
| End-to-end distributed traces | absent | 3.1 | MISSING |
| Model spans | present | `router.py:148` | VERIFIED BY TEST (`test_a_model_call_carries_the_ledgers_numbers_and_no_text`) |
| Tool spans | present | `graph.py:383`; no test of the tool span itself | VERIFIED IN CODE |
| RAG spans | partly | tool span only | MISSING |
| Resource metrics | partly | `process_*` only | CONFIGURED BUT NOT VERIFIED |
| Token metrics | partly | ledger and traces, not Prometheus | VERIFIED IN CODE |
| Cost attribution | present | per tenant, user, run, model | VERIFIED BY TEST (`test_cost_16_what_was_used_is_reported_per_tenant_and_person`) |
| Structured logs | partly | 3.2 | VERIFIED IN CODE |
| Audit records | present | 3.5 | VERIFIED BY TEST (`test_t19_what_was_decided_and_done_is_on_record_without_its_content`) |
| Alerting | partly | three rules | CONFIGURED BUT NOT VERIFIED |

## 5. Concurrency, backpressure and fairness

What a caller gets when the service is full:

| Condition | Answer |
|---|---|
| Instance already executing 8 runs | 202; the run waits as `QUEUED`. No position, no queue bound other than the tenant cap, no 429 (ADR-0006 says 429) |
| Tenant has 20 unfinished runs | 429 `TOO_MANY_RUNS` **without `Retry-After`** (`api/routes.py:185-188`) |
| More than 20 messages/min (person) or 300 (tenant) | 429 `RATE_LIMITED`, `Retry-After: 60` |
| Conversation already answering | 409 `CONVERSATION_BUSY` |
| No database connection within the pool's wait | 500, after the wait; `/readyz` (2 s wait) fails, so Traefik removes the instance |
| Provider 429 | the run sleeps 2 s then 4 s **holding its slot**, then the next model |

**Noisy neighbour: absent.** The tenant cap (20) is above the instance's slots (8), and due work is taken oldest first across all tenants (`persistence/runs.py:701-710`). One tenant can occupy every slot and every other tenant waits behind its backlog. The provider quota and the database pool are shared with no per-tenant share. `GET` routes, conversation creation and event streams have no rate limit; the gateway's route to the agent's BFF path has none either (`INFRA/platform-infra/traefik/routes/platform-bff.yml`, only login and lookup are limited). VERIFIED IN CODE.

**Idle event streams: the reported finding is confirmed.** `api/routes.py:396-409` opens a tenant transaction on the main pool for every open stream at least once a second (and again immediately while rows keep coming), for up to 300 s. That pool (10) also serves every request, every executor write (events, ledger, run guard), heartbeats and the sweep; only checkpoints have their own pool. N idle streams cost N transactions a second of several round trips each, and nothing limits N per person, tenant or instance. The stream count at which this saturates the pool is **not measured**; no number is claimed. VERIFIED IN CODE.

**Deployment interrupts runs and costs money twice.** `Runs.shutdown()` (`lifecycle.py:199-205`) cancels tasks at once; ADR-0006 says running steps reach a checkpoint first. A cancelled model call is not settled (`CancelledError` passes `except Exception`, `router.py:160`), so the next executor charges the hold in full as `ORPHANED` and calls again (`ledger.py` `reserve`). VERIFIED IN CODE. In addition, uvicorn runs the shutdown hook only after open connections have drained (up to 20 s), so with streams open the sweep can probably still claim new runs after SIGTERM: inference from the server's behaviour, CONFIGURED BUT NOT VERIFIED.

## 6. Bottlenecks

**First observed** (`docs/testing/LOAD_TEST.md`, 2026-12-20, mock model, one instance): the 8 execution slots. At 2 s an answer the instance holds 3.3 runs a second; p95 goes from 2.3 s (8 conversations) to 19.6 s (64), with wait p95 17.3 s. With instant answers the single CPU core is the limit at about 15-20 runs a second.

**Most likely next, on the real model: the provider's quota.** It was already met at 63 calls in four minutes on the current key (HTTP 429, LOAD_TEST.md item 5). A tool or RAG turn needs at least two model calls plus an embedding call on the same key, and a refused call waits while holding a slot. With five users (5 < 8) slots are not expected to bind, so provider latency and quota will decide the figures. This is reasoning from recorded observations, not a measurement of this test.

**After more instances are added:** database connections (19 per instance, 100 on the shared server, LOAD_TEST.md item 3), and, if many browsers keep streams open, the main pool through the polling of section 5.

## 7. Five-concurrent-user local test (design)

**Setup**

- Stack up with profiles `models` and `observability`, RAGFlow started (`knowledge-up`), real provider key. Confirm the `models` log line shows no `mock`.
- Identities: realm users `agent01`-`agent05` (`platform-infra/scripts/keycloak-dev-users.sh`), tokens from `tests/chat-setup.mjs token agentNN`; renew before they expire. Never print them.
- Two throwaway tenants (A: three users, B: two), seeded and removed as `tasks.py member_tenant` does (`tasks.py:206-250`).
- Knowledge: `knowledge-ingest` a different document with a unique canary fact into each tenant.
- Generator: a second container from the service image on the service network, as `load` does (`/api` is not routed from outside). Default limits left on.

**Load**

- Warm-up: one request per user, not measured.
- Measured: 10 requests per user, 50 in all, closed loop, five always in flight or thinking. Mix per user: 6 knowledge questions, 3 direct questions, 1 `clock_now` tool question; two conversations per user, so some turns carry history.
- Run A paced to stay under the observed quota (about 15 model calls a minute, so about 8 minutes). Run B, optional and costlier, unpaced, to observe the provider limit.

**Figures and their source**

| Figure | Source |
|---|---|
| End to end p50/p95/max | `run.finished_at - run.created_at` |
| Queue wait | first `run.started` event `created_at - run.created_at` |
| Time to first token (server) | first `message.delta` `created_at - run.created_at` |
| Time to first token and full answer (caller) | timestamps in the generator reading the event stream |
| POST latency | generator; cross-check `agent_http_request_seconds` before/after from `:9091/metrics` |
| Model latency, attempts, tokens, cost, fallbacks, 429s | `agent.model_invocation` rows (`latency_ms`, `status`, `error`, tokens, `cost`) |
| Retrieval and tool time (approximate) | `tool.completed` minus `node.entered(execute_tools)` event times; compare with tool span durations in Langfuse |
| Node times | differences of successive `node.entered` events |
| CPU, memory | `docker stats --no-stream` every second for agent, gateway, RAGFlow, PostgreSQL; keep peak and median |
| Connections | `pg_stat_activity` by `application_name` (`agent-api`, `agent-checkpoint`, `agent-listen`) every second |
| Errors | HTTP statuses at the generator; `run.status`/`reason`; log events `run_failed`, `model_attempt_failed` |
| Money left on hold | `agent.reservation` rows `HELD` or `ORPHANED` after the run |

With 50 samples p99 is the maximum; report p50, p95 and max.

**Pass conditions (correctness, not speed):** 50 of 50 runs reach a terminal status and each non-completed one is explained; no canary of the other tenant in any answer or source; no `HELD` reservation left; ledger and Langfuse reconcile (`tasks.py reconcile`). **PROVISIONAL** performance expectation, derived from the design only: queue wait p95 under 1 s, because five runs never exceed eight slots. No latency target is set; record a baseline.

## 8. VPS and cloud test designs

Nothing here has been executed. Every row is NOT_TESTED. "Stage" means a deployment with the platform stack on a server; "cluster" means at least two hosts behind a load balancer with managed or replicated PostgreSQL, neither of which is defined in any repository.

| Test | Required infrastructure | Procedure | Evidence required |
|---|---|---|---|
| Public network ingress | Stage with DNS | Probe the public host; request `/api/*`, `:8000`, `:9091` | Port scan and responses; `/api` 404 |
| TLS and certificates | Stage, real domain | TLS scan; http redirect; renewal dry run | Scan report, certificate chain and expiry |
| DNS and reverse proxy | Stage | Resolve names; stream an answer through Traefik and BFF | DNS records; event timestamps showing no buffering |
| Cloud IAM and workload identities | Cloud account | Enumerate identities; attempt an out-of-scope action per identity | Policy export; denied-action logs |
| Production secret management | Secret store | Inject secrets from it; rotate DB, gateway and provider keys under load | No secret in image, env dump or logs; rotation timeline |
| KMS-backed encryption | KMS, encrypted volumes and backups | Inspect encryption settings; restore with the key revoked | KMS config; failed restore without key |
| Network segmentation | Stage | From each container, try to reach every other network's ports | Reachability matrix |
| Firewall and security groups | Stage/cloud | External and internal scan against the intended rules | Rules export; scan diff |
| WAF | WAF in front of the gateway (none defined) | Send attack corpus and oversized bodies; check streams still flow | WAF logs; false-positive list |
| External API and callback security | Stage | Verify outbound allowlist (provider, Langfuse, MCP); attempt SSRF targets | Egress logs; refused requests |
| Horizontal API scaling | Cluster, 2 and 4 instances | Same load per instance count; reconnect streams across instances | Throughput and latency per count; connections used |
| Horizontal worker scaling | Cluster (workers are the API instances) | Queue 200 runs; add an instance during drain | Drain rate before and after; runs per owner |
| Multiple process/host execution | Two hosts | Run the failover scenario across hosts | Run record with two owners, one answer |
| Distributed coordination | Cluster, 3 instances | Pause an instance beyond its lease, then resume it | Its writes refused (`run_lease_lost`); no duplicate answer or side effect |
| Shared persistent state | Cluster | Start on A, approve on B, read on C | Identical run, events, checkpoint |
| Database HA | Primary and standby with failover | Kill the primary during load | Runs recovered, none lost or doubled; downtime |
| Replication | Streaming replica | Measure lag under load; promote | Lag series; row counts after promotion |
| Backup and point-in-time recovery | WAL archiving, off-host storage (absent) | Take base backup, restore to a chosen time on a new server, include `litellm` | Restore log, row checks, a run resumed on the restored copy |
| Cross-host checkpoint recovery | Two hosts, one database | Kill the executing host at each graph node | Run completes from checkpoint; ledger shows orphaned holds only |
| Autoscaling | Orchestrator with a metric (none) | Scale on queue wait or executing gauge; step load up and down | Scale events, latency, no run lost on scale-in |
| Capacity planning | Stage sized as production | Step load to saturation with real quota | Saturation point per resource; capacity model |
| Noisy-neighbour | Stage, two tenants | Tenant A at its cap continuously; measure tenant B | B's p95 alone versus with A |
| Distributed rate limiting | Cluster | Burst across instances and conversations from one tenant | Accepted count against 20 and 300 a minute |
| Multi-instance race | Cluster | Concurrent posts, decisions, cancels against several instances | One run per conversation; one decision; no deadlocks |
| Rolling deployment | Cluster, image registry | Replace instances one at a time under load, old and new on one schema | Failed requests, interrupted and recovered runs, orphaned cost |
| Zero/minimal downtime | As above | Probe `/readyz` and streams every second during a release | Error count and longest gap |
| Production-like queue backpressure | Stage, real model | Arrival rate above service rate for 30 minutes | Queue depth and age; caller-visible refusals |
| Multi-host resilience | Cluster | Remove one host, then its network only | Recovery time; no duplicate effects |
| Infrastructure failover | Redundant gateway, gateway of models, Keycloak | Stop each in turn under load | Behaviour matrix against `FAILURE_INJECTION.md` |
| Disaster recovery | Second site, off-site backups | Rebuild from backups and repositories only | Timed runbook log; data checks |
| RTO/RPO verification | DR above plus agreed targets (none exist) | Compare measured recovery time and data loss with targets | Timestamps; last recovered transaction |
| Long-duration soak | Stage, mock or capped real model | 24-72 h steady load with open streams | Memory, connections, table growth, errors over time |
| Production-scale load/stress/spike | Cluster, raised quota | Ramp, spike 10x, stress to failure, recover | Latency percentiles, error rate, recovery time |
| Cloud provider quota validation | Provider and cloud accounts | Read quotas; drive to the model quota | Quota figures; 429 handling and cost |
| End-to-end network security | Cluster | Verify encryption in transit between services (today plain inside Docker) | Packet capture, configuration |
| Cloud monitoring and alert validation | Monitoring stack on the server (absent on stage) | Induce each alert condition | Alert received by a person, with times |
| Operational incident response | On-call rota, runbook | Game day: database, provider and gateway outage | Timeline, actions, follow-ups |
| Production rollback | Cluster, two releases | Deploy, roll back under load with runs in flight and paused | Runs that failed, time to roll back |
| External security testing | Stage, third party, written authorisation | Penetration test including prompt injection and tenant isolation | Report and retest |

## 9. Deployment, rollback and recovery

| Aspect | State | Finding |
|---|---|---|
| Image build and scan | CI builds and runs Trivy (`.github/workflows/ci.yml`); no publish, registry or deploy job | MISSING (release pipeline) |
| Deploy | Manual steps, `docs/operations/DEPLOYMENT.md`; `compose.stage.yaml` never run on a server; six open prerequisites listed there | CONFIGURED BUT NOT VERIFIED |
| Availability during deploy | One instance, fixed `container_name`: a gap on every release | VERIFIED IN CODE |
| Draining | 20 s HTTP drain, 30 s stop grace; runs cancelled and released, not finished (section 5) | VERIFIED BY TEST (`test_shutdown_gives_the_lease_back`) for the release only |
| Rollback | Previous image tag; forward-only additive migrations; a newer checkpoint may not be readable. Never exercised | CONFIGURED BUT NOT VERIFIED |
| Run recovery | Lease takeover; `tasks.py failover` recorded 8 of 8 on 2026-12-20 (mock model) | VERIFIED BY TEST (`test_a_killed_executor_is_replaced_and_what_it_still_writes_is_refused`) |
| Database recovery | Nightly logical dump script; schedule on any server unknown; no point-in-time recovery; `litellm` and `langfuse` not dumped; roles not in the dump | MISSING |
| Restore evidence | `PROJECT_STATUS.md` records a restore on 2026-12-20; `RUNBOOK.md` says none was carried out | UNKNOWN / NOT ACCESSIBLE |
| Monitoring on the server | No monitoring stack on stage | MISSING |

## 10. Not determined

- Any figure on a real model: latency, time to first token, tokens per turn under load.
- How many idle streams saturate the main pool.
- Whether traces and metrics arrive in Tempo, Prometheus and Langfuse today.
- The provider's actual quota and the database's `max_connections` as configured (100 is LOAD_TEST.md's statement).
- How uvicorn shutdown orders the drain and the sweep here (inferred, not run).

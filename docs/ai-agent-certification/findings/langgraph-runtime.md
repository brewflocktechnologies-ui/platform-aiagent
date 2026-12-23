# LangGraph runtime verification (Gates 01, 02, 05, 08)

Read-only review. Nothing was run except `pytest --collect-only`. "VERIFIED BY TEST" means a test or live check asserts it; it was not executed here. Paths are under `src/agent_platform/` unless stated. Per-bullet table: `certification/drafts/langgraph-runtime.yaml`.

## 1. Graph

One explicit `StateGraph`, eight nodes, built per executing segment (`runtime/graph.py:144-562`). VERIFIED IN CODE.

| From | To | Condition | Line |
|---|---|---|---|
| START | precheck | always | 546 |
| precheck | respond / assemble_context | `outcome` set (input too long) | 547 |
| assemble_context | call_model | always | 548 |
| call_model | respond / tool_policy / verify_output | `outcome`; last message has tool calls; else | 528-532, 549 |
| tool_policy | await_approval / execute_tools | any decision `pending` | 550-555 |
| await_approval | tool_policy | always | 556 |
| execute_tools | call_model | always | 557 |
| verify_output | respond / call_model | `answer` or `outcome`; else retry | 558-560 |
| respond | END | always | 561 |

Node path on the mock model: VERIFIED BY TEST (`test_a_conversation_end_to_end`; eight-node tool path in `test_killed_at_every_node_boundary_the_run_still_completes_once`).

Loops and their bounds:
- call_model / tool_policy / execute_tools: `max_model_calls` (graph.py:247) and `max_tool_calls` (graph.py:317-325). VERIFIED BY TEST (`test_t17_a_model_that_never_stops_calling_tools_is_stopped_at_the_limits`).
- verify_output to call_model: at most one retry for shape or quoted instructions (`retried`) and one for citations (`recited`), graph.py:470-515. Each also consumes a model call.
- tool_policy / await_approval: only advances on `interrupt()`; no busy loop.

Recursion limit: `recursion_limit` is never set (`runtime/agent.py:145` passes only `thread_id`). The installed LangGraph default is 10007, so it guards nothing (ADR-0001 says so). Termination rests on the state counters alone. VERIFIED IN CODE.

## 2. State and reducers

`State` is a `TypedDict` (graph.py:53-71). Only `messages` has a reducer (`add_messages`); all other keys are last-write-wins. The graph has no parallel branches and no `Send`, so no two nodes write one key in a step. VERIFIED IN CODE. Each run has its own thread, so counters never leak between runs.

Message ids: history messages get `uuid4` (agent.py:186-191), tool results get `tool-{call id}` (graph.py:441). A replayed `execute_tools` therefore overwrites. Risk: see finding F4.

Stored checkpoints are read with a strict serializer (`persistence/checkpoints.py:47-52`). VERIFIED BY TEST (`tests/unit/test_checkpoints.py`).

No state schema version, no graph version, no migration code. `versions` (spec, prices, prompts) is written once at first input (agent.py:177) and never compared on resume. MISSING.

## 3. Identifiers

- `thread_id` = run id, minted by the database, never accepted from a client (agent.py:145). VERIFIED IN CODE.
- Tenant isolation of threads by forced RLS. VERIFIED BY TEST (`test_t5_checkpoints_belong_to_the_tenant_of_their_run`).
- Executor identity: `epoch` + `owner_instance` + lease (`persistence/runs.py:275-333`). VERIFIED BY TEST (`test_two_executors_one_run`, `test_a_killed_executor_is_replaced_and_what_it_still_writes_is_refused`).
- Approval identity: hash over tool, arguments, tenant, conversation, run, call id (runs.py:642-649). VERIFIED BY TEST (`test_t10_what_runs_must_be_what_was_approved`).

## 4. Checkpointing, recovery, interrupt and resume

- `durability="sync"` (agent.py:159). Checkpoint writes are refused for a stale executor (checkpoints.py:68-92). VERIFIED BY TEST (`test_an_executor_that_lost_its_run_cannot_store_a_checkpoint`).
- Recovery: sweep claims due `RECOVER` rows; the agent continues from the snapshot (`given = None`), or resumes the interrupt (agent.py:146-153). VERIFIED BY TEST (kill at every node boundary; `tasks.py failover`).
- Poison runs: failed after 3 recoveries (`runtime/lifecycle.py:259`). VERIFIED BY TEST (`test_a_run_that_keeps_killing_its_executor_is_failed`).
- One `interrupt()` alone in `await_approval` (graph.py:369-371); decisions are read from approval rows, not the resume value. Death at the interrupt, decision before/after/racing the pause, expiry, cancel: all VERIFIED BY TEST (`test_lifecycle.py`, `test_agent.py`).

## 5. Non-idempotent operations (what a replayed node repeats)

| Operation | On replay | Protection |
|---|---|---|
| Writing tool (`memory_write`) | not repeated | stored result + single-use approval in one transaction (graph.py:386-402). VERIFIED BY TEST (`test_t12_a_write_happens_once_when_the_executor_dies_right_after_it`) |
| Reading tool | run again | none, by design (graph.py:404) |
| Model call | made again, paid again | first hold charged `ORPHANED` (`persistence/ledger.py:137-183`). VERIFIED BY TEST (`test_a_hold_left_by_a_dead_executor_is_charged_in_full_and_flagged`) |
| Approval request | no second row | `ON CONFLICT DO NOTHING` (runs.py:394) |
| Final answer | upsert | runs.py:362-372 |
| Run events | duplicated (`node.entered`, `tool.completed`, warnings) | only streamed text is retracted (graph.py:156-160) |
| Episode, summary | upsert / same source rows | memory.py:36-46 |

## 6. Retry, timeout, async, cancel

- All nodes are `async`; JWT verification is moved off the loop (`api/auth.py:71`). VERIFIED IN CODE.
- No LangGraph `RetryPolicy` and no node timeout on any node. MISSING.
- Model: 60 s per attempt, 2 retries with backoff, fallback chain, breaker, no retry after text was shown (`models/router.py:119-190`). Retry, fallback, breaker VERIFIED BY TEST (`tests/unit/test_router.py`). The 60 s timer itself is not tested with a hanging model (tests raise `TimeoutError` directly).
- Reading tool: `asyncio.timeout(tool.timeout)` (graph.py:407). VERIFIED BY TEST (`test_t18_a_tool_that_hangs_costs_its_timeout_and_not_the_run`). Writing tool: no application timeout (graph.py:390-402); only the role's `statement_timeout=60s` / `lock_timeout=10s` from platform-db `roles.sql`. CONFIGURED BUT NOT VERIFIED.
- No overall run deadline. `executing_ms` is accumulated and never enforced, although ADR-0001 lists executing time as a limit. MISSING.
- Cancel is cooperative: seen only at node entry (graph.py:162). A model call or tool in flight runs to its end.

## 7. Concurrency and mutation risks

- One executor per run and one active run per conversation: VERIFIED BY TEST.
- Run lock before work row everywhere: VERIFIED BY TEST (two sweep tests).
- Per-instance run cap: VERIFIED BY TEST (`test_messages_arriving_together_do_not_pass_the_limit_of_runs_an_instance_executes`).
- Circuit breaker and `_waiting` are per process (ADR-0006, accepted).
- Per-minute rate limit is counted, not locked (runs.py:144-155, `ponytail:` note).

## 8. Execution reliability findings

**F1. A short database error during streaming can permanently fail the run.** VERIFIED IN CODE; no test. `on_text` writes events (graph.py:259-262) inside the router's `try` (router.py:150-160). The router treats a psycopg `OperationalError` as a model error, and because earlier buffered chunks already returned `True`, raises "failed after output was shown"; `call_model` returns `outcome=failed, "model unavailable"`. If settlement can still write, the run ends `FAILED` for good, against ADR-0006 ("a database failure is not the run's failure"). The model's breaker is also charged.

**F2. No maximum execution duration.** MISSING. Worst case is calls x attempts x models x 60 s: about 36 minutes for the shipped spec (6 x 3 x 2), about 2 hours at the platform ceiling of 20 calls (`runtime/validate.py:20`). The heartbeat keeps the lease the whole time.

**F3. No kill switch.** MISSING. Cancel is owner-only (`api/routes.py:365-367` filters by user). Archiving an agent does not stop conversations under way (routes.py:907). The only tenant-wide lever is a hard budget of 0 (routes.py:416), which stops new model calls but not an already approved tool. Stopping the container releases leases; the next start resumes the runs.

**F4. A provider that reuses a tool-call id within a run would skip the second action silently.** VERIFIED IN CODE; whether Gemini or Claude through the gateway can do it is UNKNOWN. Approvals and stored results are keyed by (run, call id) (graph.py:321, 391; runs.py:655-662). A later turn with the same id inherits the earlier approval and arguments, gets the stored result, and its `ToolMessage` overwrites the earlier one. The test mock does reuse ids across the three calls of one turn (`Looping`), with reading tools only.

**F5. Approval binding covers only writing tools.** VERIFIED IN CODE. A reading tool raised to approval by `tool_rules` is never passed to `runs.consume`: no hash check, approval never marked used (graph.py:386-408).

**F6. The built-in agent is not pinned across a deployment.** VERIFIED IN CODE. `Specs.of(None)` returns the spec loaded at start (`runtime/specs.py:28`). A run waiting for approval resumes under the new instructions, tools and limits. If a tool was removed between `tool_policy` and `execute_tools`, `granted[d["tool"]]` (graph.py:382) raises and the run fails. Registry versions are pinned: VERIFIED BY TEST (`test_a_run_keeps_the_version_it_was_queued_with_across_an_approval`).

**F7. Shutdown does not wait for steps.** ADR-0006 says running steps may reach a checkpoint in the grace period; `Runs.shutdown` cancels every task at once (lifecycle.py:199-205). Work is recovered (VERIFIED BY TEST `test_shutdown_gives_the_lease_back`), but the model call is repeated and the first one charged in full.

**F8. A failed run cannot be retried.** ADR-0006 says an admin can retry it; no such route exists (`api/routes.py`). A provider outage longer than the retry chain ends the run; the person must send again. A failed `close` run loses the episode. MISSING.

**F9. Nothing deletes checkpoints.** ADR-0005 decides deletion after seven days and with the conversation; no code does it and `agent_checkpoint` has no foreign key to `run` (`platform-db` V58.1). Checkpoints hold message text, including the first `__input__` checkpoint before `precheck` removes secrets. Runs, events and messages have no retention either, and there is no delete-conversation route. MISSING.

**F10. No human handoff.** The handoff tool is deferred; a failed run ends with a reason code only. MISSING.

**F11. Backup and restore never exercised** (`docs/operations/RUNBOOK.md:160`). Rollback is documented with a known hazard for in-flight checkpoints (`docs/operations/DEPLOYMENT.md:104-108`) and not tested.

## 9. Graph-level test strategy

Existing base is good: real Postgres with RLS, mock model, `DyingSegment` kill at every node, lifecycle races. CI runs both suites (`.github/workflows`). Add, smallest first:

1. Router: `on_text` raises `OperationalError`; assert it propagates and the run is recovered (F1).
2. Router: a model that sleeps past `timeout=0.05` (the real timer).
3. Looping model that reuses one call id across two turns with `memory_write`; assert two decisions (F4).
4. Compile test: assert the edge set of `build(deps).get_graph()` so topology changes are deliberate.
5. Version compatibility: store a checkpoint fixture from the released build, resume it with the current one. Run it in CI.
6. Resume an approval with a changed built-in spec (tool removed) (F6).
7. Run deadline and cancel during a slow model call (after F2).
8. Checkpoint write fails mid-run (checkpoint pool closed); assert recovery, not `FAILED`.
9. Kill at every node boundary on the approval path and the verify-retry path, not only the read-tool path.

## 10. Remediation plan

| Order | Action | Finding |
|---|---|---|
| 1 | In the router, re-raise `LeaseLost` and `Unavailable` (or anything raised by `on_text`) before the model-error branch | F1 |
| 2 | Wall-time limit in `Limits`, checked at node entry against `executing_ms` plus the segment, and `asyncio.timeout` around `ainvoke` | F2 |
| 3 | Admin cancel of any run of the tenant, plus a tenant/agent stop flag checked at node entry and before `tool.transact` | F3 |
| 4 | Namespace stored call ids with the model call number (`{call_no}:{id}`) | F4 |
| 5 | Consume the approval for any tool with approval, not only writing ones | F5 |
| 6 | Record graph and state version on the run; on mismatch fail cleanly or ask again | F6 |
| 7 | Retention job: delete checkpoint threads of finished runs; conversation delete route | F9 |
| 8 | Restore rehearsal of `agent` and `agent_checkpoint`; record it in TEST_REPORT | F11 |
| 9 | Retry route for failed runs, or correct ADR-0006; wait for running steps on shutdown, or correct the ADR | F7, F8 |

## 11. Not read or not determined

`api/app.py` and `api/routes.py` only in part; `models/catalogue.py`, `models/vault.py`, `safety.py`, `runtime/prompts.py`, `runtime/validate.py` and most of `test_agents.py`, `test_memory.py`, `test_knowledge.py`, `test_ledger.py` not read in full (test names and targeted lines only). Whether provider tool-call ids are unique, whether the role timeouts are set on any deployed database, and whether backups run on any server: UNKNOWN / NOT ACCESSIBLE. No server deployment exists to check.

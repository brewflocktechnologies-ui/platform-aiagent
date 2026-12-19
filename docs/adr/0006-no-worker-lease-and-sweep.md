# ADR-0006: No worker, no queue; runs in the API process with a lease, an epoch and a work index

Status: Accepted (revised after the Phase 0 review: findings 1, 2, 5)

## Context

The PRD lists a queue and agent workers. The brief allows a worker only if justified. Open-source LangGraph does not resume a crashed run by itself, and its checkpointer does not lock a thread, so nothing in the library stops two executors on one run. Background jobs have no user, and under forced row-level security a job without a tenant sees no rows.

## Decision

### Starting a run

`POST .../messages` validates, checks that the conversation has no run that is `queued`, `running`, `waiting_approval` or `resuming` (otherwise 409), creates a `run` row as `queued` with its `recover` work row, and returns 202.

Run statuses: `queued`, `running`, `waiting_approval`, `resuming`, then terminal `completed`, `failed`, `cancelled`. The run executes as an asyncio task, detached from the request.

### One executor per run

- `run` carries `epoch`, `owner_instance` and `lease_expires_at`.
- An executor claims a run with one statement: `UPDATE run SET epoch = epoch + 1, owner_instance = :me, lease_expires_at = :t WHERE id = :id AND status IN ('queued', 'running', 'resuming') AND (lease_expires_at < now() OR owner_instance IS NULL) RETURNING epoch`. No row means someone else has it, or the run is waiting or finished: a waiting or terminal run can never be claimed.
- The heartbeat renews with `WHERE id = :id AND epoch = :mine`. If it updates nothing, the task cancels itself at once.
- Every write the executor makes to our tables (events, invocations, tool executions, final message) is in a transaction that first checks `epoch = :mine` on the locked `run` row. A stale executor's writes are refused.
- Checkpoint writes cannot carry the epoch. The window is bounded by the heartbeat interval, and the only effects that matter (tools, budget, messages) are behind the epoch check and idempotency keys. Recorded as a limitation; tested by forcing two executors.

### Work index: how jobs find work without a tenant

- A global table `agent.pending_work(id, tenant_id, kind, ref_id, due_at, claimed_until)` holds identifiers only, no content, the same pattern `platform-db` uses for `chat_pending_work`. It has no row-level security; the service role may insert, claim and delete.
- Rows are written in the same transaction as the fact that creates the work: a run started (kind `recover`, due at lease expiry, pushed forward by each heartbeat), an approval created (`approval_expiry`), an approval decided (`resume`), a reservation made (`reservation_reap`), a conversation due for retention (`retention`).
- Each instance runs timer tasks that claim due rows with `FOR UPDATE SKIP LOCKED`, then open a tenant transaction for the row's `tenant_id` and do the work. Several instances are safe; no scheduler is needed. The same jobs exist as admin commands.
- **A work row is deleted only in the transaction that completes its work.** If the work cannot be done yet (for example the run is still leased by the executor that is just pausing it), the row is pushed to a later `due_at` and tried again. A work row whose reference no longer needs it (run finished, approval already decided) is deleted as done.
- **`recover` rows follow the run:** created with the run, pushed forward by each heartbeat, deleted in the transaction that moves the run to `waiting_approval` or a terminal status, and created again in the transaction that moves it to `resuming`.
- **Pausing and deciding both lock the `run` row, so they cannot pass each other.**
  - The pause transaction (the executor, after the interrupt is checkpointed) locks the run and looks at its approvals. If one is still pending it sets `waiting_approval`, releases the lease and deletes `recover`. If all were already decided in the meantime it sets `resuming`, releases the lease and keeps `recover`, so the run is picked up again at once.
  - The decision transaction locks the run and records the decision. If the run is `waiting_approval` and no approval is left pending, it sets `resuming` and inserts the `resume` and `recover` rows. If the run is still `running` (the executor has not paused yet), it only records the decision; the pause transaction will see it.
  - If the executor dies after the interrupt was checkpointed but before the pause transaction, the run is still `running` with a `recover` row: it is re-claimed, reaches the interrupt again and runs the pause transaction then.
- Nothing resumes a graph directly from an HTTP handler. The claim of the run (above) decides who executes. A crash at any point after the decision is recovered, and a decision that arrives while another approval of the same run is still pending resumes nothing.

### Waiting for approval

- A run in `waiting_approval` holds no lease and does not count against concurrency caps.
- The conversation accepts no new message while a run waits. Recorded as a product limitation.

### Cancelling

- A waiting run: `POST /runs/{id}/cancel` marks its pending approvals `cancelled` and the run `cancelled` in one transaction. Nothing is resumed; the checkpoint thread of that run is simply never continued (each run has its own thread, ADR-0005). The handler writes the final `run.cancelled` event itself, the one event not written by an executor, which is safe because a waiting run has no executor.
- A `queued`, `running` or `resuming` run: the endpoint sets `cancel_requested`. The executor checks it before the first node and at every node boundary, stops, and writes `run.cancelled`.
- Cancel and decide both act under the lock on the `run` row and on its status as found there, so whichever commits first decides which of the two cases above applies. A tool call already in flight completes and is recorded.
- Wall time counts executing time only; it is accumulated per executing segment, not measured from the start.

### Limits and failure

- Active runs are capped per instance (a limiter in the process) and per tenant (a count of `running` rows); over a cap the API answers 429 with `Retry-After`.
- A run that fails after its retries is marked `failed` with a reason and stays inspectable; an admin can retry it. That is the dead-letter record.
- A client disconnect never cancels a run.
- On SIGTERM the instance stops accepting runs, lets running steps reach a checkpoint within the grace period, and releases its leases.

## As built (Phase 2, 2026-12-19)

- **`pending_work` has row-level security after all**, in the pattern of `platform.chat_pending_work`: the tenant policy for every change, plus a read-only policy while no tenant is set. A sweep reads due rows without a tenant, enters the row's tenant, locks the row (`FOR UPDATE SKIP LOCKED`) and does the work there. So `claimed_until` is not needed and the table is not an exception to the platform's tenancy contract.
- **No `resume` kind.** A decided approval sets the run to `RESUMING` and writes its `RECOVER` row; the claim decides who executes.
- Status values are upper case in the database, like the platform's other tables.
- **The retry bound counts recoveries, not claims.** A claim that takes the run from an executor whose lease ran out adds one to `counters.recoveries`; at three the run is marked failed ("abandoned after repeated attempts"). A resume after an approval or after a shutdown is not counted. (The first version counted every claim and failed a run at its third approval; found by review.)
- **A cancel ends the run at once whenever nobody is executing it**: waiting, queued, resuming, or given back at a shutdown. A cancel that arrives while the executor is reaching an approval ends the run in the pause transaction, with its approvals cancelled.
- **A database failure is not the run's failure.** The executor concludes nothing and stops; the lease runs out and the run is recovered from its checkpoint. An executor whose heartbeat has failed for a whole lease stops itself.
- **The sweep** leaves `RECOVER` rows out when the instance is full, and one row that fails does not stop the rows behind it.
- **Checkpoint writes prove the claim too.** The executor's checkpointer stores a checkpoint in one transaction with `SELECT … WHERE epoch = mine AND status = 'RUNNING' FOR SHARE` on the run (`persistence/checkpoints.py`). A takeover waits for a write in flight; a write after it raises `LeaseLost`.
- **Proved with two containers:** `uv run tasks.py failover` kills the executing instance with SIGKILL mid-answer and checks that the other finishes the run once.
- Covered by `tests/integration/test_lifecycle.py` (18 tests): two executors, a killed executor and its refused writes, lost lease, decision before, after and racing the pause, two approvals in one batch, double decision, cancel racing decide, expiry, shutdown.

## Alternatives

| Option | When it becomes right |
|---|---|
| Postgres queue library (pgqueuer, procrastinate) | Runs started without an HTTP request, or scheduled work beyond these five kinds |
| NATS JetStream (already in the platform) | Another service must consume agent events |
| Separate worker container | Run execution needs to scale independently of the API |

## Consequences

- A resumed step re-runs, so every side effect is idempotent (ADR-0011).
- Two API instances work: nothing a second instance needs is held only in memory. Per process: circuit-breaker state, the key and prompt caches, the `LISTEN` connection; losing any costs latency, not correctness.
- `pending_work` is a table without `tenant_id` enforcement by policy; it is listed with the other exceptions in ADR-0004.

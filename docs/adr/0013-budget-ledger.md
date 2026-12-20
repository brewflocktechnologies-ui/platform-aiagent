# ADR-0013: Application budget ledger with reserve, call, reconcile

Status: Accepted (revised after the Phase 0 review: findings 7, 8)

## Context

Hard budgets are required at call, run, conversation, user, tenant and platform level, safe under concurrency across instances, failing closed. Neither LiteLLM nor self-hosted Langfuse provides a hard budget. Providers report usage differently: Anthropic's input tokens exclude cache tokens, OpenAI's include them and reasoning sits inside output. PostgreSQL at Read Committed re-evaluates a conditional `UPDATE` after waiting on a row lock.

## Decision

1. **Tables** (schema `agent`): `price_version` and `model_price` (effective-dated, per token category); `budget` (scope, key, period, soft and hard limit, optional model); `budget_balance` (one row per budget and period: `spent`, `reserved`); `reservation` (status `held`, `settled`, `reaped`); `model_invocation` (one row per attempt).
2. **One attempt, one reservation.** The agent owns retries and fallback (ADR-0012), so the model that will be called is known and priced before the call.
3. **Reserve.** Estimate the worst case (counted input tokens at input price plus `max_tokens` at output price; `max_tokens` is always set). Then in one transaction, for each applicable scope in a fixed order (run, conversation, user, tenant, per-model, platform last):
   - make sure the period's balance row exists: `INSERT ... ON CONFLICT DO NOTHING`, so the first call after midnight or month end is not refused;
   - `UPDATE budget_balance SET reserved = reserved + :amt WHERE id = :id AND spent + reserved + :amt <= :hard RETURNING ...`.
   Any scope returning no row rolls the transaction back and the call is refused. A database error refuses the call.
4. **Settle.** Normalise usage into exclusive buckets, price it with the pinned price version, write the `model_invocation` row, and in one transaction: `UPDATE reservation SET status = 'settled' WHERE id = :id AND status = 'held'`; only if that updated a row, apply `reserved -= held`, `spent += actual` to the same balances in the same order. A second settle, or a settle after the reaper, changes nothing. A reservation belongs to the period it was made in and settles there.
5. **Reap.** Reservations carry an idempotency key (run, model-call counter from graph state, attempt number) and an expiry. If a reservation with that key already exists: `settled` means the call already happened, so the stored invocation is returned and no second call is made. `held` means an earlier executor reserved and may have called the provider without recording the result (a crash between response and settle, or a stale executor). That reservation is settled at once at its reserved amount, flagged `orphaned`, with an invocation row marked `usage_unknown`, and the caller reserves anew under the next attempt number. The possible double payment to the provider is thus charged and visible, never silent. Each reservation has a `reservation_reap` work row (ADR-0006). The reaper uses the same compare-and-set to `reaped`, settles at the reserved amount and flags the row for reconciliation.
6. **Overdraft.** If actual exceeds the reservation the difference is recorded and counted; the next reservation sees it.
7. **Missing usage is an error, not zero.** The invocation is recorded as `usage_missing`, settled at the reserved amount and counted in a metric. A model with no price is `unpriced`: refused in production, allowed and flagged in local.
8. **Failed attempts** get their own invocation row; they are charged when the provider reported usage, and settled at zero with reason when the provider confirmed no charge (for example a connection refused before the request was sent).
9. **Soft limits** emit a `budget.warning` event, an audit row and a metric; they do not block. Crossing a configured share of a hard limit makes the router prefer the `economy` profile where the task category allows.
10. **Non-monetary limits** (model calls, tool calls, tokens, executing time per run) are counters in graph state, checked by the same policy function.
11. **Tenancy.** Tenant, user, conversation and run balances are tenant rows under row-level security. The platform budget is one global row that the service role cannot touch directly; it is changed only through `agent.platform_budget_reserve(period, amount)` and `agent.platform_budget_settle(period, held, actual)`, `SECURITY DEFINER` functions delivered by `platform-db` that take a period and amounts and nothing else. Limits are set by a platform admin through `PUT /admin/budgets/{id}`, audited.
12. **Prices are data.** Changing a price is a new `price_version`; the graph does not change.
13. **Langfuse receives the ledger's numbers** (ADR-0016).
14. **Reconciliation** is an admin command comparing ledger, Langfuse metrics and gateway spend logs per day and model, reporting differences.

## As built (Phase 2, 2026-12-19), and what is still open

Built and tested (`tests/integration/test_ledger.py`, `tests/unit/test_cost.py`): reserve, settle and reap as described, for the scopes run, user (per UTC day) and tenant (per UTC day); the orphaned hold of point 5; missing usage and failed attempts of points 7 and 8.

Differences and gaps:

- **Prices are a versioned file in the repository** (`agents/prices.yaml`), not tables: one fewer global table, and the version is recorded on every invocation and pinned on the run. Effective-dated price tables come back if prices must change without a deployment.
- **A settled hold found on a replay is not reused**, because the model's answer is not stored: the call is made again under the next attempt number, and both are charged.
- **Limits:** the run limit comes from the AgentSpec; user and tenant limits come from `agent.budget` where the tenant has a row, otherwise from settings. They are read in the transaction that holds against them. `GET /api/v1/admin/budgets` and `PUT /api/v1/admin/budgets/user` need `agent.admin`; `PUT /api/v1/admin/tenants/{id}/budget` needs the realm role `platform-admin`, so a tenant cannot raise its own ceiling. Changes are logged, not yet written to an audit table (Phase 4). The service cannot check that a `user_id` belongs to the tenant: a limit for an unknown id is stored and never applies.
- **Soft limits** warn (`budget.warning` with `hard: false`) once per model call; they do not block and do not yet change the model.
- **Budget-aware downgrade (Phase 5):** a run that starts with the person or the tenant already past a soft limit, or whose model call crosses one, is answered by `triage_profile` (the cheapest) from then on; event `model.downgraded`. It follows the soft limit itself, not a share of the hard limit.
- **Report and reconciliation (Phase 5):** `GET /api/v1/admin/costs` (per day, model, outcome and person; today carried to the end of the day at the same rate); `tasks.py reconcile` against Langfuse, by run. No gateway side: the proxy keeps no spend log.
- **Not built:** conversation and per-model scopes, monthly periods, the platform-wide budget and its two functions. A refused hold emits `budget.warning` and ends the run with a fixed message.
- **An attempt cut short by a crash, a lost lease or a shutdown is charged its whole hold**, as an orphaned or reaped reservation: nothing says whether the provider worked. This errs toward overcounting and is bounded by the three recoveries of a run. A review suggested charging nothing when no text had been shown; not adopted, because a provider may bill input for a request it received.
- A hold that is refused rolls back the orphan charge made in the same transaction; the reaper makes it later.
- The worst case is estimated from characters (one token per two), not from a provider's token count.

## Alternatives

| Option | Why not |
|---|---|
| Gateway budgets as the control | Documented as not a hard ceiling |
| `SELECT ... FOR UPDATE` then update | Two statements for what one does |
| Advisory locks | Extra concept; row locks suffice |
| Valkey counters | A second store to keep consistent with the ledger |

## Consequences

- Two short transactions per model call, and the platform row is locked twice per call by every tenant. Ceiling: one hot row. If the load test shows contention, the platform budget moves to a periodically refreshed check (enforced within one refresh interval's spend), and that change is recorded here.
- Worst-case reservation can refuse a call that would have fitted. Accepted: it errs toward not overspending.
- Usage shapes drift; each provider route has contract tests against recorded responses.

# Budget enforcement

How the service keeps what model calls cost within limits. As built on 2026-12-19; the decision is ADR-0013, the first design `AI_COST_GOVERNANCE.md` section 4. Code: `persistence/ledger.py`, `models/metering.py`, `cost.py`. Tests by number: `docs/testing/COST_TESTING.md`.

## The rule

No attempt at a model call is made without money held for its worst case on every scope. After the attempt the hold is replaced by what it cost. The ledger in PostgreSQL is the authority; Langfuse and the gateway are not consulted to decide anything.

## Scopes and limits

| Scope | Period | Limit comes from | Default |
|---|---|---|---|
| `RUN` | The run | `limits.max_run_cost` in the AgentSpec | $0.50 |
| `USER` | UTC day | The person's row in `agent.budget`, else the tenant's row for everyone, else `USER_DAILY_BUDGET` | $5 |
| `TENANT` | UTC day | The tenant's row in `agent.budget`, else `TENANT_DAILY_BUDGET` | $50 |

- A limit has a hard value and an optional soft one. Hard refuses; soft warns and moves the run to the cheaper model.
- A day starts at 00:00 UTC. Nothing is carried over.
- `PUT /api/v1/admin/budgets/user` (permission `agent.admin`): a person's limit, or everybody's with no `user_id`. It cannot raise what the tenant as a whole may use, because every hold is taken on all three scopes.
- `PUT /api/v1/admin/tenants/{id}/budget`: the tenant's own limit, platform administrator only.
- Both write an audit row (`budget.changed`). A new limit applies from the next hold: limits are read in the transaction that holds against them.
- `GET /api/v1/admin/budgets` shows the limits in effect, today's spending and what is on hold. `GET /api/v1/admin/costs` shows use per day, model, outcome and person.

Other limits of a run are counts, not money, and sit in the AgentSpec: 6 model calls, 8 tool calls, 1024 output tokens a call, 8000 characters a message, 12000 tokens of context.

## Hold, call, settle

```mermaid
sequenceDiagram
  participant R as Router
  participant M as Meter
  participant L as Ledger (PostgreSQL)
  participant G as Model gateway
  R->>M: hold(model, prompt size, max output)
  M->>L: one transaction: run, user, tenant
  alt a scope has no room
    L-->>R: BudgetExceeded(scope): no call
  else held
    R->>G: the attempt
    G-->>R: answer with usage, or an error
    R->>M: settle
    M->>L: one transaction: release the hold, add the cost, record the invocation
  end
```

**The amount held** is the most the attempt can cost: every two characters of the prompt and tool definitions counted as one input token, plus the output limit, at the model's price. It over-holds for ordinary text; the difference is released at settlement. Example: a prompt of 6,000 characters to `gemini-3.5-flash-lite` with 1,024 output tokens holds (3,001 × 0.30 + 1,024 × 2.50) / 1,000,000 = $0.0034603.

**Taking the hold.** Per scope one statement: `UPDATE agent.budget_balance SET reserved = reserved + amount WHERE ... AND spent + reserved + amount <= limit`. PostgreSQL checks the condition again after waiting for the row, so two instances cannot both take the last room (tested: twenty holds racing for room for five, five succeed). Scopes are always taken in the order run, user, tenant, so two holds cannot deadlock. All three succeed or the transaction rolls back and nothing is held.

**If the database cannot be reached** the hold fails and no model is called.

**The transaction is not held across the model call.** Hold and settlement are two short transactions; between them the hold is a row (`agent.reservation`, status `HELD`) with an expiry of five minutes and a work row to reap it.

## What an attempt is charged

| Outcome | Status of the invocation | Charged |
|---|---|---|
| Answered, usage reported | `OK` | The usage at the prices of the running image; their version is recorded on the invocation and on the run |
| Answered, no usage reported | `USAGE_MISSING` | The whole hold. Missing usage is never zero |
| Failed before the provider could have worked (refused, unreachable) | `FAILED` | Nothing |
| Timed out, or broke after text arrived | `USAGE_UNKNOWN` | The whole hold: the provider may have been paid |

Each retry and each fallback model is an attempt with its own hold and its own row.

## When the executor dies

| What happened | What the ledger does |
|---|---|
| Died after the hold, before the answer or its settlement | The executor that takes the run over finds the `HELD` hold of that same model call, charges it in full and marks it `ORPHANED`, then takes its own. A possible double payment is visible, never silent |
| Nobody takes the run over | After five minutes the sweep charges the hold in full and marks it `REAPED` |
| An executor that lost its lease tries to settle | Its write is refused (it no longer holds the claim); the hold is left to the two cases above |
| Settled twice, or settled after being reaped | Nothing: every change of a hold is a compare-and-set on `HELD` |

A model call replayed after a crash is made again and charged again: the answer of the first is not stored.

## What a person sees

| Situation | Event | Outcome |
|---|---|---|
| A hold is refused | `budget.warning` with `hard: true` and the scope | The run ends with the fixed sentence "I can't answer right now: the usage budget for this workspace has been reached." No model is called |
| A hold leaves a scope past its soft limit | `budget.warning` with `hard: false`, once a call | The run is answered; its further calls use the cheaper profile |
| The run starts already past a soft limit | `model.downgraded` | Answered by the cheaper profile (`MODEL_ROUTING.md`) |
| A run that would need a seventh model call | none | The run ends with the fixed sentence "I could not finish this within the limits of one request. Please try again with a narrower question." |

A run can pass a hard limit by less than one attempt only through under-holding, which the two-characters rule is chosen to prevent; if a provider ever reports more than was held, the cost is still recorded in full and reduces what remains.

## Checking it

- `uv run tasks.py test`: the ledger tests run on the mock model against the real database.
- `uv run tasks.py trace-check`: a live run's ledger rows equal its trace, and the day reconciles.
- `uv run tasks.py reconcile [date]`: the ledger of a UTC day against Langfuse, by run.
- In the database, `HELD` rows of `agent.reservation` older than five minutes should not exist, and `reserved` of a balance equals the sum of its `HELD` holds.

## Not built

- Scopes for a conversation, for a model, and for the platform as a whole; monthly periods.
- Limits in tokens or wall time (only money, and the counts of the AgentSpec).
- Metrics and alerts (soft limit crossed, hold refused, hold reaped, unpriced model): the events and rows exist, nothing watches them.
- Comparison with the gateway's spend or the provider's invoice: the gateway keeps no spend log, and nothing reads an invoice.

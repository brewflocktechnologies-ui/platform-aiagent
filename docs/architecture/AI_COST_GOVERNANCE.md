# AI cost governance

Status: Phase 0 design, 2026-12-19. Decisions: ADR-0012 (gateway), ADR-0013 (ledger), ADR-0016 (Langfuse). Evidence: `docs/research/findings/03-langfuse-litellm-cost.md`.

The brief also names `MODEL_ROUTING.md`, `BUDGET_ENFORCEMENT.md`, `docs/operations/MODEL_PRICING.md` and `docs/testing/COST_TESTING.md`. **As built, read those files instead** (`MODEL_ROUTING.md`, `BUDGET_ENFORCEMENT.md`, `../operations/MODEL_PRICING.md`, `../testing/COST_TESTING.md`): this file is the Phase 0 design and differs from the code where they say so. Their design content is sections 3, 4, 5 and 9 here; they are split out as separate files when the subsystem is implemented (Phase 2 and Phase 5), so there is one description to keep right until code exists.

## 1. Authority

| Source | Used for | Authoritative |
|---|---|---|
| Application ledger (PostgreSQL) | Enforcement, attribution, reports in the admin console | Yes |
| Langfuse | Dashboards and analysis; receives the ledger's usage and cost per generation | No |
| LiteLLM spend logs | Reconciliation only | No |
| Provider invoice | Monthly check | External truth |

## 2. Flow per model call

```mermaid
sequenceDiagram
  autonumber
  participant N as call_model node
  participant R as ModelRouter
  participant B as Budget (ledger)
  participant G as LiteLLM proxy
  participant L as Langfuse
  N->>R: task category, budget state, input size
  R-->>N: profile and model; larger-context model if needed; economy if near a hard limit
  N->>B: reserve worst case across scopes (one transaction)
  alt any scope over its hard limit, or storage error
    B-->>N: refused
    N->>N: route to respond with reason budget
  else reserved
    N->>G: call with max_tokens set
    G-->>N: response and usage, or the provider's error unchanged
    N->>B: normalise usage, price, record invocation, settle
    N->>L: generation with explicit usage and cost
  end
```

## 3. Routing

| Profile | Meant for | Chosen when |
|---|---|---|
| `economy` | Intent classification, query rewriting, summaries, simple extraction | Task category is one of these; or a budget is near its hard limit and the task allows it |
| `balanced` | The normal agent turn with tools | Default |
| `reasoning` | Multi-step analysis, difficult resolution | Task classified complex, and the AgentSpec allows it |
| `fallback` | Capability-compatible stand-in | The next model in a profile's chain, chosen by the agent after a retryable failure or when the primary's circuit is open |

- Profiles map to models in configuration. The graph names profiles, never models.
- A profile is assigned to a task only after the golden dataset shows no critical regression with it. The mapping lives in the AgentSpec and is versioned.
- Each profile declares capabilities (tool calling, context size, streaming). A fallback must cover the capabilities the task needs; otherwise the call fails instead of degrading silently.
- No model decides authorisation, tenant access or approval, on any profile.

### Fallback rules

| Situation | Behaviour | Owner |
|---|---|---|
| Rate limit, timeout, 5xx | Bounded retry with backoff, then the next model in the chain (secondary provider), each attempt with its own reservation; cooldown for the failed model through its circuit breaker | Agent |
| Authentication error, invalid request, content refusal | No retry, no fallback; typed failure | Agent |
| Input larger than the model's context | Pick a larger-context model before calling; if none, trim per context assembly | Agent |
| Budget near hard limit | Downgrade to `economy` where allowed; otherwise proceed until refused | Agent |
| Failure after text has been streamed | No model switch; the run reports the failure and can be retried | Agent |
| Fallback after a tool was executed | The tool is not executed again: results are in the checkpoint, and executions are keyed | Agent |

Every fallback records original model, model that answered, reason, attempts and actual cost on the invocation row. Quality impact is measured by running the golden dataset against the fallback profile.

## 4. Budgets

Scopes: call, run, conversation, user, tenant, platform. Periods: per run, daily, monthly. Kinds: money, input tokens, output tokens, model calls, tool calls, wall time. Soft and hard. Optional per-model limits.

Enforcement is the reserve, call, settle sequence of ADR-0013: one conditional `UPDATE` per scope in a fixed order inside one transaction; refused if any scope would exceed its hard limit; refused if storage is unavailable. Reservations expire and are reaped. Overdraft from under-estimation is recorded and reduces what remains.

Alerts: soft limit crossed, hard limit refused a call, unpriced model, missing usage, reservation reaped, daily cost above a multiple of the trailing average. They are metrics from the ledger with alert rules in the platform's Alertmanager.

## 5. Prices

- `price_version` rows are effective-dated; `model_price` holds price per token category per model for a version. Categories: input, cached input, cache write, output, and where a provider bills them separately: reasoning, image, audio, embedding.
- The seed comes from a file in the repository. A change is a new version through a reviewed change; self-hosted and privately priced models are rows like any other.
- Each invocation stores the price version used, so past costs do not change when prices do.
- Operational procedure (who updates, how to diff against the gateway's price map, how to back-fill) is written as `docs/operations/MODEL_PRICING.md` in Phase 5.

## 6. Usage normalisation

Usage is converted to exclusive categories before pricing, per provider route:

| Provider shape | Rule |
|---|---|
| Anthropic | `input_tokens` already excludes cache read and cache write tokens: take all three as they are |
| OpenAI | Input includes cached tokens (and cache-write tokens where reported): subtract them from input. Reasoning tokens are inside output: do not add them again |
| Gemini | Not verified. Not offered until a contract test against recorded responses exists |

Whether LangChain's `usage_metadata` for the Anthropic client reports inclusive or exclusive input was not verified. The first contract test in Phase 2 settles it against a recorded response; until then no real cost figure is trusted.

## 7. Langfuse

Sent with every generation: tenant, user, conversation, run, node, task category, AgentSpec and prompt versions, model, usage by category, cost, fallback flag. Dashboards to build in Langfuse: cost by tenant, user, conversation, run, model and task; input, output and cache usage; cost over time; fallback frequency; latency; evaluation scores. The same reports are available from the ledger through the admin console, which is the copy to trust.

Self-hosted Langfuse has no summed-spend alert and no hard budget; its evaluators call models from its own worker. Evaluators stay off in v1.

## 8. Forecast and optimisation

**Forecast.** The cost report shows, per tenant and for the platform, spend to date in the period and a straight-line projection to its end, and raises a warning when the projection exceeds the hard limit. It is arithmetic on the ledger, not a model.

**Optimisation.** Each lever below is a setting. None is turned on, or changed, without running the golden dataset before and after and recording cost and quality side by side.

| Lever | Mechanism | Risk measured |
|---|---|---|
| Output cap | `max_tokens` per profile | Truncated answers |
| Retrieval limit | `top_k` and evidence floor in the AgentSpec | Recall |
| History | Summary plus recent turns within a token share | Lost context in multi-turn cases |
| Prompt caching | Provider cache markers on the stable prefix (system rules, tool descriptions); cache read and write tokens priced separately | None for quality; saving depends on prefix stability |
| Model choice | Profile per task category | Quality per category |
| Fewer calls | Classification and summary share one `economy` call; no model in verification | — |
| Loops | Limits on model calls and consecutive denials | Unfinished tasks |
| Duplicates | API idempotency keys; stored tool results returned on replay | — |
| Reuse | Results of deterministic read tools reused within one run | Stale data inside a run |

Prompt compression by a model is not adopted in v1: it costs a call and its effect on answers is unmeasured.

## 9. Tests

The seventeen cost tests of the brief map to code as follows. All run with the mock model and recorded provider responses; none needs a network.

| # | Test | Level |
|---|---|---|
| 1 to 5 | Token accounting, pricing, cached tokens, missing usage, failed-call cost | Unit, on recorded responses |
| 6 to 9 | Reservation, concurrent reservation, hard limit, soft alert | Integration, real PostgreSQL, parallel tasks |
| 10 to 13 | Routing, provider fallback, budget-triggered downgrade, no fallback on non-retryable errors | Unit for routing; integration against the proxy with a deliberately failing primary |
| 14 | No duplicate tool execution across fallback or resume | Integration |
| 15 | Recovery after restart: reservations reaped, balances correct | Integration |
| 16 | Attribution by tenant | Integration |
| 17 | Ledger against Langfuse and gateway | Integration, `observability` and `gateway` profiles |

A simulated cost report is generated from test data and labelled as simulated. Real provider spend is reported separately and only from real invocations.

## 10. Limitations

- Worst-case reservation can refuse a call that would have fitted.
- Prices are maintained by hand; a stale table gives wrong costs until updated.
- Provider-reported usage is trusted; a provider error in usage is caught only by invoice reconciliation.
- The proxy is configured to make no attempt of its own. That it really makes none is checked in Phase 2 by comparing its spend log with our invocation rows, attempt for attempt.
- RAGFlow's embedding and rerank calls go through the gateway under RAGFlow's own key. They are reported per day and are not attributed to a tenant.
- Streaming calls report usage at the end; a stream cut short may have no usage and is settled at the reserved amount.

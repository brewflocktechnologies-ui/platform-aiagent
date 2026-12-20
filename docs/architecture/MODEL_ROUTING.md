# Model routing

Which model answers a call, and what happens when one fails. As built on 2026-12-19; the decision is ADR-0012, the first design `AI_COST_GOVERNANCE.md` section 3. Code: `models/router.py`, `models/catalogue.py`, `runtime/graph.py`.

## The parts

| Part | File | Holds |
|---|---|---|
| Profiles the agent uses | `agents/support.yaml` (`profile`, `triage_profile`, `routing`) | Names of profiles, never of models |
| Models behind each profile, in order | `agents/models.yaml` | `balanced`: `gemini-3.5-flash-lite`, then `gemini-3.1-flash-lite`. `economy`: the same two, the other way round |
| Where a model name leads | `gateway/config.yaml` | The provider's model and which key it uses |
| Price of a model | `agents/prices.yaml` | A model without a price is never called |

The graph names a profile. The router turns it into a chain of models and makes every attempt itself, one model at a time, through the model gateway. The gateway translates and forwards only: it is configured with no retries and no fallbacks, so that every attempt is one the agent held money for and recorded.

Without a gateway (`ENVIRONMENT=local` only) every profile is the mock model.

At start the service refuses a profile named in the AgentSpec that `agents/models.yaml` does not list, and logs the chains (`models`).

## Which profile a call uses

| Call | Profile | Output limit |
|---|---|---|
| The answer, and each further call after tool results | `profile` (`balanced`), or the profile of the task's category when sorting is on | `max_output_tokens` (1024) |
| Sorting the task and rewriting the conversation summary (one call) | `triage_profile` (`economy`) | 400 tokens |
| The note about a closed conversation (memory episode) | `triage_profile` | 300 tokens |
| Any answering call of a run that is past a soft budget limit | `triage_profile` | As above |

- **Sorting by category** (`routing` in the AgentSpec) is built, tested and switched off. Measured for "hello!": the sorting call cost $0.00004275 and the answer $0.00003725, so with today's two models sorting costs more than it saves. Switch it on when `balanced` is a model several times the price of `economy`.
- **Over a soft limit**: a run that starts with the person or the tenant already past a soft limit, or whose own call crosses one, is answered by `triage_profile` from then on. A run that starts past the limit emits `model.downgraded`; one that crosses it emits `budget.warning` with `hard: false`. It follows the soft limit as set, not a share of the hard one. Tested on the mock model under two names; not run on real models.
- A failed sorting or summary call never stops a run: it goes on with the default profile and the old summary (`triage_skipped` in the log).

## One call, attempt by attempt

For each model of the chain, in order:

1. A model that is resting (below) is skipped.
2. A hold is taken for the attempt's worst case (`BUDGET_ENFORCEMENT.md`). A refused hold ends the call: no model is tried.
3. The attempt is streamed with a limit of 60 seconds.
4. On success the attempt is settled with its usage and the answer returned.
5. On failure the attempt is settled, logged (`model_attempt_failed`, with the error's class) and:

| Failure | Next |
|---|---|
| HTTP 400, 413, 422: the request itself is wrong | Stop. No other model is sent the same request. Not counted against the model |
| Any failure after text has reached the person | Stop. No retry and no other model: the run fails, the person may send again |
| Timeout, connection error, HTTP 408, 409, 5xx | The same model again, twice at most, after 0.2 then 0.4 seconds; then the next model |
| HTTP 429 | The same, after 2 then 4 seconds |
| Anything else (401, 403, 404, an unknown error) | The next model at once: another provider's key or model may be fine |

So one call makes at most three attempts on each model, six with today's chains. When no model answered, the run ends `FAILED` with reason `model unavailable` and the person gets no answer.

**Resting.** Three failures of a model without a success between them, across calls, and it is skipped for 30 seconds. The count is per instance and lost on restart: the cost of losing it is a few failed attempts.

**Tools are not run twice by a fallback.** A second model answers the same prompt; tool results already in the run's state came from `execute_tools`, which stores each execution under its key.

## What is recorded

Every attempt, failed ones too, is a row in `agent.model_invocation` (model, status, tokens, cost, price version, latency, error class) and a generation in the trace with the same figures. Which model answered a run is the last `OK` row; a fallback shows as earlier `FAILED` or `USAGE_UNKNOWN` rows of another model for the same call.

## Changing it

A new model: add it to `gateway/config.yaml`, give it a price (`docs/operations/MODEL_PRICING.md`), put it in a chain in `agents/models.yaml`, then `uv run tasks.py model-check` and `uv run tasks.py eval-live`. It ships as a new image.

## Not built

- A `reasoning` profile, and declared capabilities per profile (context size, tool calling) checked before a fallback. Both models of both chains are of one family today.
- Picking a larger-context model for a large input: the prompt is trimmed to `max_context_tokens` instead (event `context.trimmed`).
- A second provider. Both models use one provider key, so a provider outage or an exhausted quota fails the whole chain.
- Fallback quality has been measured on one model order only (`eval-live`, 29 of 29 on `balanced`).

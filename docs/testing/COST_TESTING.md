# Cost testing

The seventeen cost tests of the brief (`research.txt`, section I), each with the test that covers it. All run on the mock model, with no network, in `uv run tasks.py test`. Design: `docs/architecture/AI_COST_GOVERNANCE.md`, ADR-0012, ADR-0013. Outcomes of each run: `TEST_REPORT.md`.

| # | Brief | Test | State |
|---|---|---|---|
| 1 | Token accounting | `test_usage_becomes_exclusive_buckets`, `test_a_run_is_metered_and_nothing_stays_on_hold` | Covered |
| 2 | Pricing calculation | `test_cost_is_per_million_tokens_by_bucket`, `test_a_model_without_a_price_is_refused`, `test_the_hold_is_never_less_than_what_the_mock_then_reports` | Covered |
| 3 | Cached-token accounting | `test_usage_becomes_exclusive_buckets` (cache tokens taken out of input), `test_cost_is_per_million_tokens_by_bucket` (their own price) | Covered in arithmetic. No recorded provider response with cache tokens: Gemini's implicit cache has not appeared in a live run |
| 4 | Missing usage | `test_missing_usage_is_not_zero` | Covered |
| 5 | Failed call cost | `test_failed_attempts_are_recorded_and_charged_only_when_the_provider_may_have_worked` | Covered |
| 6 | Budget reservation | `test_a_run_is_metered_and_nothing_stays_on_hold`, `test_settle_and_reap_are_compare_and_set` | Covered |
| 7 | Concurrent reservations | `test_the_hard_limit_holds_when_twenty_holds_race_for_room_for_five` | Covered |
| 8 | Hard budget | `test_a_refused_hold_stops_the_run_before_any_model_is_called`, `test_a_tenant_administrator_limits_its_people` | Covered |
| 9 | Soft budget alert | `test_only_the_platform_administrator_sets_a_tenants_limit` (event `budget.warning`, the run is answered) | Covered for the event. No metric and no alert rule yet (Phase 5, observability) |
| 10 | Model routing | `test_a_task_is_sorted_by_the_cheap_model_and_answered_by_the_profile_of_its_category`, `tests/unit/test_catalogue.py` | Covered. Switched off in `agents/support.yaml`: see the measurement in the test report |
| 11 | Provider fallback | `test_retries_are_bounded_and_then_the_next_model_answers`, `test_a_model_that_keeps_failing_is_left_alone_for_a_while`, `test_an_error_that_a_retry_cannot_fix_goes_straight_to_the_next_model` | Covered |
| 12 | Budget-triggered fallback | `test_cost_12_over_a_soft_limit_the_cheaper_model_answers` | Covered on the mock model with two model names. Not run on real models |
| 13 | No fallback on non-retryable errors | `test_cost_13_a_request_refused_as_invalid_is_not_sent_to_another_model` | Covered, as we read it: a request refused as invalid (400, 413, 422) goes to no other model. A key or model that one provider refuses (401, 403, 404) still falls to the next: that is #11 |
| 14 | No duplicate tool execution | `test_t12_a_write_happens_once_when_the_executor_dies_right_after_it`, `test_an_approved_call_runs_once_even_if_the_executor_dies_at_the_interrupt` | Covered for tools that write. A tool that reads runs again on a replay, by design |
| 15 | Recovery after restart | `test_a_hold_left_by_a_dead_executor_is_charged_in_full_and_flagged`; live `tasks.py failover` | Covered |
| 16 | Attribution by tenant | `test_cost_16_what_was_used_is_reported_per_tenant_and_person`, `test_an_administrator_reads_what_the_tenant_spent`; `agent_rls.sql` in `platform-db` | Covered |
| 17 | Gateway and Langfuse reconciliation | `test_cost_17_the_ledger_and_the_tracer_agree_or_the_difference_is_named`; live `tasks.py trace-check` (the day's ledger against Langfuse while the run exists), `tasks.py reconcile [date]` | **Partly, and now for a measured reason**: Langfuse only. See "The gateway's own figure" below |

## Reading a reconciliation

`uv run tasks.py reconcile` compares, model by model, the calls, tokens and cost of the runs that both the ledger and Langfuse know for one UTC day, and names each difference. It reads only.

- Deleting a conversation deletes its runs and their invocation rows, and leaves the trace. Such traces are counted in a `note` line and are not a difference. The balance a limit is held against is not reduced by a deletion.
- With no run of that day left in the ledger the command fails with "nothing to compare" instead of reporting agreement.
- Cost may differ by less than a millionth of a dollar a call: Langfuse keeps it as a float.

## Simulated cost report

**Simulated. Mock model, invented volumes, priced with `agents/prices.yaml` version 2026-12-19 by `Prices.cost`. Not provider expenditure.** The shape is what `GET /api/v1/admin/costs` returns per tenant.

| Tenant | Day | Model | Outcome | Calls | Input tokens | Output tokens | Cache-read tokens | Cost (USD) |
|---|---|---|---|---|---|---|---|---|
| A | 2026-12-19 | mock | OK | 120 | 96,000 | 14,400 | 0 | 0.16800000 |
| A | 2026-12-19 | mock | FAILED | 3 | 0 | 0 | 0 | 0.00000000 |
| B | 2026-12-19 | mock | OK | 40 | 20,000 | 6,000 | 12,000 | 0.05120000 |

Real expenditure is whatever `model_invocation` holds for a model other than `mock`; the live checks of 2026-12-19 are in the test report with their amounts (fractions of a cent each).

## Not covered

- An invoice from the provider against the ledger: provider-reported usage is trusted.
- RAGFlow's embedding calls: they go through the gateway under RAGFlow's own key and are in no tenant's ledger.
- Monthly periods, conversation and per-model limits, the platform-wide budget: not built (ADR-0013).


## The gateway's own figure

The third side of a reconciliation would be LiteLLM's own cost for each call. Two ways in were tried on
2026-12-21, against the running gateway (LiteLLM 1.108.33) with `include_response_headers=True`:

| Path | `x-litellm-response-cost` |
|---|---|
| Not streaming (`ainvoke`) | `3.4e-06`, with `-input` and `-output` broken out |
| Streaming (`astream`, which is what the agent does) | **absent**; every cost header reads `0.0` |

The headers go out with the first byte of the response, before any usage is known, so a streamed answer
cannot carry its own cost. The agent streams every answer (ADR-0007: the person sees the words as they are
written), so this is not a switch that can simply be turned on.

What streaming does carry is `x-litellm-call-id`, the gateway's own id for the attempt. Recording it beside
each ledger row would let a later reconciliation join to the proxy's spend log by id instead of by
timestamp and model, but the ledger has no column for it and the schema belongs to `platform-db`.

So #17's gateway half still needs LiteLLM's spend log, which needs its database `litellm`, which
`platform-db` and `platform-infra` own (ADR-0004). The reason has changed from "not wired" to "the
streaming path does not expose it", and the work is still in another repository.

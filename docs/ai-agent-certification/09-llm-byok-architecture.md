# 09. LLM, provider and BYOK architecture

Read-only assessment, 2026-12-23. No service, test or live check was run for this document. Test ids were confirmed with `pytest --collect-only` (366 tests).

Marks: **VC** = VERIFIED IN CODE, **VT** = VERIFIED BY TEST (the test exists; not run here), **CNV** = CONFIGURED BUT NOT VERIFIED, **MISSING**, **UNKNOWN** = UNKNOWN / NOT ACCESSIBLE. Paths are under `src/agent_platform/` unless they start with another folder.

## 1. How a model call works

`runtime/graph.py` names a profile → `models/router.py` walks its chain → `models/metering.py` holds money in `persistence/ledger.py` → `ChatOpenAI` (`models/catalogue.py:29-36`) → LiteLLM container `model-gateway` (`gateway/config.yaml`) → provider. The graph names no vendor or model (**VC**).

| Setting | Value | Where | Configurable | Mark |
|---|---|---|---|---|
| Attempt timeout (whole stream) | 60 s | `models/router.py:89` | No (constructor default; `api/app.py:85` passes none) | VC |
| Retries per model | 2, only transient errors | `router.py:87`, `:56` | No | VT `tests/unit/test_router.py::test_retries_are_bounded_and_then_the_next_model_answers` |
| Backoff | 0.2/0.4 s; 429: 2/4 s; no jitter, `Retry-After` ignored | `router.py:180-183` | No | VT `::test_a_rate_limit_is_waited_out_longer_than_a_dropped_connection` |
| Circuit breaker | 3 failures, 30 s, per process, per tenant copy | `router.py:90-91`, `:172-175` | No | VT `::test_a_model_that_keeps_failing_is_left_alone_for_a_while` |
| Gateway retries and fallbacks | 0, none; `request_timeout` 120 s | `gateway/config.yaml:29-35` | File | VC |
| SDK retries | 0 (judge: 2) | `catalogue.py:35`, `judge.py:45` | No | VT `tests/unit/test_catalogue.py::test_with_a_gateway_every_model_goes_through_it_and_has_a_price` |
| Output tokens | answer 1024 (agent definition), sorting 400, memory note 300 | `agents/support.yaml`, `runtime/graph.py:227`, `runtime/agent.py` | Answer only | VC |
| Context | 12,000 tokens, ceiling 64,000, estimated from characters | `agents/support.yaml`, `runtime/validate.py:23` | Per agent | VT `tests/unit/test_prompts.py::test_a_full_context_loses_parts_in_a_fixed_order_and_keeps_the_question` |
| Calls per run | 6 model, 8 tool | `agents/support.yaml` | Per agent | VT `tests/integration/test_agent.py::test_t17_a_model_that_never_stops_calling_tools_is_stopped_at_the_limits` |
| Concurrency | 8 runs per instance, 20 per tenant | `settings.py:35` | Env | VT `tests/integration/test_lifecycle.py::test_messages_arriving_together_do_not_pass_the_limit_of_runs_an_instance_executes` |
| Provider rate or concurrency limit (rpm, tpm, semaphore) | none | | | MISSING |
| Run-level time limit | none found; only per attempt and per tool. Worst case is 6 calls × 6 attempts × 60 s plus backoff | `runtime/` | | MISSING |

## 2. Provider inventory

`.env` on this machine was read for key names only. `GEMINI_API_KEY` and `LITELLM_MASTER_KEY` are set. `ANTHROPIC_API_KEY`, `LITELLM_DB_PASSWORD`, `LITELLM_SALT_KEY` and `COMPOSE_FILE` are absent, so BYOK is off here.

| Provider | Models (profiles) | Where configured | Credential alias | Set here | Verified how |
|---|---|---|---|---|---|
| Google Gemini | `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite` (`balanced`, `economy`; the first is also the judge) | `gateway/config.yaml:5-12`, `agents/models.yaml:4-5`, `agents/prices.yaml:8-9` | `GEMINI_API_KEY` | Yes | CNV. A live `eval-live` and `model-check` are recorded in `docs/PROJECT_STATUS.md:65,203`; not repeated here |
| Google Gemini (embeddings, used by RAGFlow only) | `gemini-embedding-001` | `gateway/config.yaml:24-27`, `knowledge/ragflow/bootstrap.py:22,61-67` | `GEMINI_API_KEY`; RAGFlow authenticates with `LITELLM_MASTER_KEY` | Yes | CNV |
| Anthropic | `claude-sonnet-5-5`, `claude-haiku-5-5` (`claude-balanced`, `claude-economy`) | `gateway/config.yaml:15-22`, `agents/models.yaml:7-8`, `agents/prices.yaml:13-14` | `ANTHROPIC_API_KEY` or a tenant key | No | CNV. `docs/PROJECT_STATUS.md:24`: never answered |
| Mock | `mock` | `models/mock.py`, `catalogue.py:47-48`; only with no gateway, local only (`settings.py:93`) | none | n/a | VT `tests/unit/test_app.py::test_the_mock_model_answers_nobody_outside_a_developers_machine` |

`claude-sonnet-5-5` is now listed by Anthropic as a legacy model (still active). Its model id and price match `agents/prices.yaml` (docs page read 2026-12-23).

### Capabilities per model

| Model | Streaming | Tool calling | Structured output | Sampling (`temperature`, `top_p`) | Context window | Mark |
|---|---|---|---|---|---|---|
| Gemini (both) | used | used | `response_format` sent | sent when an agent sets it | not recorded | streaming and tools CNV; structured output UNKNOWN on the real model (tested on the mock only) |
| Claude (both) | assumed | assumed | assumed through the gateway | **rejected with 400 by the vendor** | not recorded (vendor: 1M) | UNKNOWN |

**There is no capability registry** (**MISSING**). The only checks are: the model has a price, the profile exists, and one agent uses one provider (`runtime/validate.py:112-134`). `docs/architecture/MODEL_ROUTING.md` lists declared capabilities as not built, although ADR-0012 and `AI_COST_GOVERNANCE.md` section 3 ask for them.

Concrete failure this allows: `agents/examples/billing.yaml` shows that an agent may set `sampling.temperature`. The same definition with `profile: claude-balanced` passes publication. The provider answers 400, `our_fault` (`router.py:65-69`) stops without fallback, and every run of that agent fails with "model unavailable". Vendor behaviour: Anthropic's model pages for Sonnet 5.5 and Haiku 5.5. Not reproduced here.

## 3. Routing, selection, fallback

| Item | Mark | Evidence |
|---|---|---|
| Profile chosen by the agent definition; optional sorting by category (off) | VT | `tests/integration/test_agent.py::test_a_task_is_sorted_by_the_cheap_model_and_answered_by_the_profile_of_its_category` |
| Over a soft budget the cheaper profile answers | VT | `tests/integration/test_ledger.py::test_cost_12_over_a_soft_limit_the_cheaper_model_answers` |
| 400/413/422 stops; 401/403/404 goes to the next model; no switch after shown text | VT | `tests/unit/test_router.py::test_cost_13_a_request_refused_as_invalid_is_not_sent_to_another_model`, `::test_nothing_is_retried_after_text_was_shown` |
| Fallback stays inside one provider, so no silent change of data-processing party | VT | `tests/unit/test_validate.py::test_everything_an_agent_asks_a_model_goes_to_one_provider`. Checked at publication only; versions published earlier are not rechecked (ADR-0024) |
| Fallback checks the required capabilities | MISSING | |
| Cross-provider failover | MISSING by design. A provider outage or exhausted quota fails every run of the agents on it | |

## 4. Coupling to vendors

Low. No model or provider name appears in `src/` outside `models/mock.py` (**VC**). Coupling points: every model is spoken to with `ChatOpenAI` on the gateway's OpenAI route (`catalogue.py:30`, `judge.py:41`), so Anthropic prompt-cache control is unavailable; `vault.py:84-104` uses LiteLLM's `/model/new`, `/model/update`, `/model/delete`, `/model/info`, so replacing the gateway means replacing BYOK.

## 5. Credential handling end to end

| Question | Answer | Mark |
|---|---|---|
| Where provider keys live | Git-ignored `.env` → environment of `model-gateway` only (`compose.yaml:107-110`); tenant keys in the gateway's database `litellm` | VT `tests/unit/test_app.py::test_t21_only_the_model_gateway_is_given_a_provider_key` |
| What the agent holds | The gateway **master** key (`compose.yaml:38`), which can also register and delete models | VC |
| Who else holds it | RAGFlow: `bootstrap.py:61-64` registers `MODEL_GATEWAY_KEY` as RAGFlow's provider key, and RAGFlow is on network `models`. A third-party appliance therefore holds the gateway's admin key | VC |
| Secrets in prompts, graph state, checkpoints | Keys never enter the agent except the one PUT request; the graph carries only tenant id and provider names (`runtime/agent.py:118-123`) | VC |
| Secrets in logs, traces, errors | Router logs and traces the error class only (`router.py:162-169`); vault errors drop the cause; validation errors do not echo input (`api/errors.py`) | VT `tests/unit/test_vault.py::test_t21_a_gateway_that_fails_is_reported_without_the_key` |
| Gateway's own logs when `/model/new` fails | Only message logging is off | UNKNOWN |
| Keys a user types into chat | Pattern filter removes many secret shapes (`safety.py:15`) | VT `tests/unit/test_safety.py` (all cases) |
| `.gitignore` | `.env` and `knowledge/ragflow/secrets.env` ignored | VC |
| Secret scan | gitleaks runs in `tasks.py check` only. `.github/workflows/ci.yml` has no gitleaks step | VC; scan in CI MISSING |

## 6. BYOK against spec lines 570-594

| Requirement | State | Evidence or gap | Proving test |
|---|---|---|---|
| References, not raw secrets | Implemented | `persistence/credentials.py` stores provider, last four characters, who, when; agent definitions name profiles only | `tests/integration/test_credentials.py::test_t21_a_key_is_given_to_the_gateway_and_only_its_last_four_characters_stay` (**VT**, fake gateway) |
| Resolution at execution time | Implemented | Read per segment (`runtime/agent.py:118`), router asks the tenant's copy (`router.py:140-141`) | `::test_a_run_of_the_tenant_that_gave_a_key_is_answered_with_it_and_no_other_tenants_is` (**VT**) |
| Tenant or workspace scope | Implemented per tenant | Forced RLS (`platform-db` `V74.2`); gateway name `tenant-<id>-<model>` (`vault.py:14`). The separation in the gateway is a naming convention: the master key can call any tenant's copy | same test; `tests/unit/test_catalogue.py::test_a_tenants_own_copy_of_a_model_is_asked_for_by_a_name_with_the_tenant_in_it` (**VT**) |
| Encrypted storage in a secret manager | Partly | LiteLLM database encrypted with `LITELLM_SALT_KEY` from an environment variable (`compose.byok.yaml:14-16`). No test reads the stored value | **CNV** |
| No secrets in prompts, state, logs, traces | Implemented | Section 5 | `tests/unit/test_vault.py::test_t21_a_gateway_that_fails_is_reported_without_the_key` (**VT**); no end-to-end log and trace test with a tenant key |
| Key rotation | Partly | Tenant key replaced in place (`vault.py:84`). Salt key and master key rotation: none | `tests/unit/test_vault.py::test_a_key_is_replaced_in_place_so_that_no_model_is_ever_without_one` (**VT**) |
| Revocation | Implemented, partly | Record first, then gateway (`api/routes.py:1035`); unfinished removal is visible and repeatable. A segment already running still asks for the removed copy; the outcome is **UNKNOWN**. Nothing retries a failed removal | `::test_a_gateway_that_does_not_answer_leaves_nothing_half_done`, `::test_what_the_gateway_holds_is_shown_beside_what_we_recorded` (**VT**) |
| Provider allowlist | Partly | Release-wide list in `agents/models.yaml` (unknown provider: 404). No per-tenant allowlist: any tenant administrator may publish an agent on any profile, including Claude on the platform's key | `::test_what_is_refused` (**VT**) |
| Tenant model configuration | Partly | A tenant's agent picks among release profiles (ADR-0020). No tenant-level model policy, models or endpoints | `tests/integration/test_agents.py::test_the_catalogue_names_what_a_definition_may_use` (**VT**) |
| Tenant rate and spending budgets | Partly | Spend: per tenant, user, run (section 8). Rate: messages per minute, counted without a lock (`persistence/runs.py:144`). No token or provider rate budget | `tests/integration/test_ledger.py`, `tests/integration/test_api_runs.py::test_a_tenant_administrator_limits_its_people` (**VT**) |
| Usage attribution without exposing credentials | Implemented | `model_invocation.own_key`; `GET /admin/costs` | `tests/unit/test_router.py::test_an_attempt_answered_with_the_tenants_key_is_recorded_as_such` (**VT**) |
| Audit of credential use | Partly | `model_credential.set` and `.removed` audited (`credentials.py:46,58`). Use is only the `own_key` flag, which is deleted with its conversation. A refused or failed PUT is logged, not audited. Orphaned and reaped holds are recorded as the platform's | `::test_t21_a_key_is_given_...` (**VT**) |
| Local: developer keys, out of source control, never printed | Implemented | Section 5 | **VT** (`test_t21_only_...`) |
| VPS/cloud: secret manager or KMS, no `.env` in production | MISSING | `compose.stage.yaml:6-7` takes every key from the server's `.env`; `docs/operations/DEPLOYMENT.md:51` omits `compose.byok.yaml`; never run on a server | |
| No silent switch between tenant and platform key | **Violated in one configuration** | See below | |

**Silent switch to the platform key (critical, VC).** `Runs` reads a tenant's key records only when the router is keyed (`runtime/agent.py:118-121`). The router is keyed only when `MODEL_CREDENTIALS=true` (`models/catalogue.py:40-43`), which comes only from the override file `compose.byok.yaml`. Start the service once without that file (the default `docker compose up -d`, `tasks.py up`, or the documented stage `COMPOSE_FILE`) and every tenant that gave its own key is answered with the platform's key, with no error or log. The rows stay in `agent.model_credential`. No test covers this. Smallest fix: always read the tenant's providers; if a provider is recorded and the router is not keyed, fail the run.

A refused tenant key does not fall back to the platform key for that provider: **VT** `tests/unit/test_router.py::test_a_refused_tenant_key_never_falls_back_to_the_platforms_key_for_that_provider`. Two documented, non-silent limits: a provider the tenant has no key for uses the platform's key; and knowledge embeddings of a BYOK tenant's documents and questions always go to Gemini on the platform's key (`knowledge/ragflow/bootstrap.py`), which matters for that tenant's data-processing terms.

Live BYOK: `docs/PROJECT_STATUS.md:25` records a run against the real gateway with a made-up key. No real tenant key has answered (**CNV**). There is no `tasks.py` command that repeats it (**MISSING**).

## 7. Model abstraction: smallest proposal

The abstraction is adequate (`BaseChatModel`, profiles, one gateway). Do not rewrite it. Add only:

1. In `agents/models.yaml`, a map the release must complete for every model:
   ```yaml
   capabilities:
     claude-sonnet-5-5: {tools: true, structured_output: true, sampling: false, context_tokens: 1000000, max_output_tokens: 128000}
   ```
2. In `models/catalogue.py:chains`, refuse to start when a model of a profile has no entry (same pattern as the existing `missing` check).
3. In `runtime/validate.py`, next to the price check (line 118), refuse a definition when any model of a named profile lacks what it uses: tools, `response_schema`, `sampling`, `max_context_tokens`, `max_output_tokens`.
4. One unit test per refusal. Extend `tasks.py model-check` to send one tool call and one structured answer, so the declarations are proven on the real models.

Separately: make `timeout` and `retries` settings only if a provider needs other values.

## 8. Cost control

| Control | Mark | Evidence / gap |
|---|---|---|
| Money held before every attempt; refusal means no call | VT | `tests/integration/test_ledger.py::test_a_refused_hold_stops_the_run_before_any_model_is_called` |
| Atomic under concurrency | VT | `::test_the_hard_limit_holds_when_twenty_holds_race_for_room_for_five` |
| Crash, timeout, missing usage charged at the hold | VT | `::test_a_hold_left_by_a_dead_executor_is_charged_in_full_and_flagged`, `::test_failed_attempts_are_recorded_and_charged_only_when_the_provider_may_have_worked` |
| Unpriced model not called | VT | `tests/unit/test_cost.py::test_a_model_without_a_price_is_refused` |
| Scopes: run $0.50 (agent), user $5/day, tenant $50/day | VT | `settings.py:79-80`, `agents/support.yaml` |
| Platform-wide, monthly, conversation, per-model limits | MISSING | Total spend grows with the number of tenants × $50 a day. The only platform ceiling would be one set in the provider's console (UNKNOWN) |
| Knowledge embedding calls (ingestion and search) | MISSING | Not in the ledger or any budget (`docs/testing/COST_TESTING.md`, "Not covered") |
| Judge calls | VC | Priced and printed, not in the ledger, no budget (`models/judge.py`); manual eval only |
| Worst-case estimate | VC | `router.py:137` counts message text and tool definitions; it leaves out earlier tool-call arguments and the `response_format` schema, so a hold can be too small. The full cost is still recorded |
| Own-key spend counts against platform limits | VC | Open product decision (ADR-0024) |
| Comparison with the provider invoice or gateway spend log | MISSING | `tasks.py reconcile` compares with Langfuse only |
| Anthropic cache-token mapping through the OpenAI route | UNKNOWN | No recorded response |
| Effect of default thinking on `max_tokens` (1024/400/300): truncated or empty answers | UNKNOWN | No code reads the stop reason |

## 9. Provider reliability test plan

Run on the mock or a local stub provider behind the real client, unless marked live.

| # | Case | Expected | Exists |
|---|---|---|---|
| 1 | Transient error, bounded retry, fallback | As section 1 | Yes (`test_router.py`) |
| 2 | 429 with `Retry-After` | Wait or move on within a bound | Backoff only |
| 3 | Provider hangs (no first byte; stalls mid-stream) | Cut at 60 s, hold charged, run ends | **No** timeout test in the router. Add one with `timeout=0.1` |
| 4 | Whole provider down | Run `FAILED` `model unavailable`, person told | Partly (`::test_when_no_model_answers_the_caller_is_told`) |
| 5 | Gateway down | Same | Recorded manual injection (`docs/testing/FAILURE_INJECTION.md:14`), not automated |
| 6 | Capability mismatch (Claude profile with `temperature`, `response_schema`) | Refused at publication | **No** |
| 7 | Start with `MODEL_CREDENTIALS=false` while a tenant has a key | Run fails, platform key not used | **No** |
| 8 | Key removed during a run; gateway database restored without the tenant's models | Run fails closed, never the platform key | **No** |
| 9 | Gateway master key cannot be used by RAGFlow to manage models | 401/403 | **No** (fails today) |
| 10 | Live, each provider: plain, streamed, tool call, structured answer, price equals gateway's | `tasks.py model-check` | Plain and streamed only. It calls every profile (`tasks.py:427-431`), so without `ANTHROPIC_API_KEY` it should fail at the first Claude model |
| 11 | Live: a real tenant key, wrong key, rotated key | Attribution and failure as ADR-0024 | **No** |
| 12 | Load at provider limits, 429 storm across instances | Bounded queueing, no retry storm (no jitter today) | **No** |

## 10. Remediation, in order

1. Fail closed when a tenant has a key record and credentials are off (section 6).
2. Give RAGFlow a key that can only embed, and keep model management on a key only `vault.py` uses. Needs the gateway database; LiteLLM virtual keys on the pinned version are unverified.
3. Capability map (section 7).
4. Platform-wide daily ceiling, and a provider-console spend limit until then.
5. gitleaks in CI.
6. Secret manager for the server; `compose.byok.yaml` in the stage instructions; salt-key backup.
7. Tests 3, 6, 7, 8 of section 9.

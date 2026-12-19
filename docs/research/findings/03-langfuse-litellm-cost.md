# 03 — Langfuse, LiteLLM and cost governance (Phase 0 research)

Date checked for everything below: **2026-12-19**. Research only, no code.

Marking: **[V]** = verified today against the primary source in the register (section D). **[I]** = inferred from a verified source, not stated by it. **[U]** = unverified (fetch failed, page did not cover it, or from memory only) and must be tested before it drives a decision.

---

## A. Findings

### Q1. Langfuse self-hosted

- **[V]** Current major is **v4**; latest release **v4.101.0** (17 Dec). Release cadence is several per week (v4.97.0 on 10 Dec to v4.101.0 on 17 Dec).
- **[V]** Official `docker-compose.yml` (main branch) has **seven** services:
  - `langfuse-web` — `docker.langfuse.com/langfuse/langfuse:${LANGFUSE_IMAGE_TAG:-4}`, port `3000`
  - `langfuse-worker` — `docker.langfuse.com/langfuse/langfuse-worker:${LANGFUSE_IMAGE_TAG:-4}`, `127.0.0.1:3030`
  - `langfuse-ai-gateway` — `docker.langfuse.com/langfuse/ai-gateway:...`, port `3031` (new; optional; starts unconfigured and returns 503 without `LANGFUSE_AI_GATEWAY_SERVICE_KEY`)
  - `clickhouse` — `docker.io/clickhouse/clickhouse-server:26.3.62.3`, user `101:101`
  - `minio` — `cgr.dev/chainguard/minio` (unpinned tag), API published on host `9090`, console `127.0.0.1:9091`
  - `redis` — `docker.io/redis:7`, `--requirepass ... --maxmemory-policy noeviction`
  - `postgres` — `docker.io/postgres:${POSTGRES_VERSION:-17}`, `TZ: UTC`, `PGTZ: UTC`
- **[V]** Required env vars (configuration page): `DATABASE_URL` (or `DATABASE_HOST`/`DATABASE_USERNAME`/`DATABASE_PASSWORD`/`DATABASE_NAME`/`DATABASE_ARGS`), `CLICKHOUSE_MIGRATION_URL` (`clickhouse://host:9000`), `CLICKHOUSE_URL` (`http://host:8123`), `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD`, `REDIS_CONNECTION_STRING` (or `REDIS_HOST`, `REDIS_PORT`, `REDIS_AUTH`), `NEXTAUTH_URL`, `NEXTAUTH_SECRET` (`openssl rand -base64 32`), `SALT` (same on web and worker), `ENCRYPTION_KEY` (64 hex chars, `openssl rand -hex 32`), `LANGFUSE_S3_EVENT_UPLOAD_BUCKET`, `LANGFUSE_S3_MEDIA_UPLOAD_BUCKET`, `LANGFUSE_S3_BATCH_EXPORT_BUCKET`.
- **[V]** S3 vars used by the compose file, per purpose `EVENT_UPLOAD` / `MEDIA_UPLOAD` / `BATCH_EXPORT`: `LANGFUSE_S3_<P>_BUCKET`, `_REGION`, `_ACCESS_KEY_ID`, `_SECRET_ACCESS_KEY`, `_ENDPOINT`, `_FORCE_PATH_STYLE`, `_PREFIX`; plus `LANGFUSE_S3_MEDIA_UPLOAD_INTERNAL_ENDPOINT` (web), `LANGFUSE_S3_BATCH_EXPORT_ENABLED`, `LANGFUSE_S3_BATCH_EXPORT_EXTERNAL_ENDPOINT`. The media endpoint on `langfuse-web` must be reachable **from the browser** (default `http://localhost:9090`).
- **[V]** Optional: `SHADOW_DATABASE_URL` (only if the DB user lacks `CREATE DATABASE`), `DIRECT_URL` (migrations; defaults to `DATABASE_URL`), `LANGFUSE_AUTO_POSTGRES_MIGRATION_DISABLED`, `TELEMETRY_ENABLED` (default `true`), `REDIS_TLS_*`, `LANGFUSE_BULLMQ_SKIP_REDIS_VERSION_CHECK`.
- **[V]** Headless init (`langfuse-web`): `LANGFUSE_INIT_ORG_ID` (req), `LANGFUSE_INIT_ORG_NAME`, `LANGFUSE_INIT_PROJECT_ID` (req), `LANGFUSE_INIT_PROJECT_NAME`, `LANGFUSE_INIT_PROJECT_RETENTION`, `LANGFUSE_INIT_PROJECT_PUBLIC_KEY` (must start `pk-lf-`), `LANGFUSE_INIT_PROJECT_SECRET_KEY` (must start `sk-lf-`), `LANGFUSE_INIT_USER_EMAIL`, `LANGFUSE_INIT_USER_NAME`, `LANGFUSE_INIT_USER_PASSWORD`. Resources are created on startup "if they don't already exist". Do not wrap values in double quotes in compose. **[U]** behaviour when values change after first start.
- **[V]** Minimum resources (Docker Compose VM guide): **"at least 4 cores, 16 GiB memory, 100 GiB disk"**. The same page says Compose "is for local use and for a single test VM" and "has no high availability, scaling or backup"; production guidance is Kubernetes/Helm or cloud guides.
- **[V]** Postgres: v4 requires **PostgreSQL >= 15** (16 recommended); Langfuse "uses the `public` schema in the selected database"; infrastructure must default to **UTC** ("Postgres and ClickHouse settings that overwrite the UTC default are not supported").
- **[I]** A separate *database* on a shared Postgres server works (only `DATABASE_URL` is needed, schema is `public` of the selected database). The docs do **not** state this explicitly, nor the required privileges. A separate *schema* inside an application database is not supported by the documented model.
- **[V]** Licence: repository is MIT ("MIT Expat") except `ee/`, `web/src/ee/`, `worker/src/ee/`, `packages/shared/src/server/ee/` (own `ee/LICENSE`). Copyright line is now "ClickHouse, Inc.". "All core Langfuse features and APIs are available in the open-source edition without a license key."
- **[V]** EE-only when self-hosting (key in `LANGFUSE_EE_LICENSE_KEY`, on web and worker): project-level roles; protected prompt labels; data retention policies; server-side data masking; audit logs (incl. read-access logs); UI customization; organization creation restrictions; Organization Management API and SCIM; Instance Management API; external media storage; IAM role auth for S3; IAM role auth for Bedrock LLM connections.
- **[V]** **Langfuse AI Gateway** (new fact, not in the brief): Rust, "core gateway is MIT-licensed", **public beta announced 2026-11-09**, needs Langfuse > v4.75.0 and the v4 data model, forwards requests in the **provider's native format** (no translation; e.g. `.../anthropic/v1/messages`), budgets per key/user/group/org enforced via Redis 7+ (HTTP `429`, code `spend_limit_exceeded`), virtual models with weighted load balancing and ordered fallbacks (changelog 2026-12-08), regex/external guardrails, every call logged as a Langfuse generation. Known limitations page: no response caching; direct connection calls not retried; **OpenAI `cache_write_tokens` priced at $0; Anthropic 1-hour cache writes priced 37.5% too low**; streaming spend partly estimated.

### Q2. Langfuse Python SDK

- **[V]** PyPI `langfuse` latest **5.3.0** (2026-12-02). Majors: 3.0.0 on 2025-06-05, 4.0.0 on 2026-03-10, 5.0.1 on 2026-10-14. OTel-based (depends on `opentelemetry-api/sdk>=1.45.0`, `opentelemetry-exporter-otlp-proto-http`).
- **[V]** v5 requirements: **Python >= 3.11**; **Langfuse server >= v4.59.0** (self-hosted v3 unsupported); `langchain-core>=1`; `openai>=1.0`.
- **[V]** LangChain/LangGraph handler: `from langfuse.langchain import CallbackHandler`; `CallbackHandler()` takes no trace attributes (the `update_trace` parameter was removed in v4); pass via `config={"callbacks": [handler]}`. Client via `from langfuse import get_client`; env `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`.
- **[V]** Trace attributes now: (a) `with propagate_attributes(user_id=..., session_id=..., tags=..., metadata=..., version=..., trace_name=..., environment=...)` (from `langfuse import propagate_attributes`), or (b) LangChain config metadata keys `langfuse_user_id`, `langfuse_session_id`, `langfuse_tags`. `update_current_trace()` is gone (split in v4). Constraints: propagated `metadata` is `dict[str, str]`, values <= 200 chars; `user_id`/`session_id` <= 200 chars; oversize values are **dropped with a warning**.
- **[V]** v5: trace input/output come from the root observation (`set_current_trace_io()` removed); `start_as_current_observation(as_type="span"|"generation", ...)` replaces `start_as_current_span/generation`; `handler.last_trace_id`; `Langfuse.create_trace_id(seed=...)` for deterministic ids.
- **[V]** Usage/cost model: `usage_details` (keys `input`, `output`, `total` + arbitrary e.g. `cache_read_input_tokens`, `input_cached_tokens`, `output_reasoning_tokens`) and `cost_details` (USD, same keys), on `generation`/`embedding` observations only. **Ingested cost wins over inferred cost.** Inferred cost = model definition matched by `match_pattern` (Postgres regex) on the model name, resolution project > organization > Langfuse default; price keys must match usage keys exactly; pricing tiers supported (e.g. > 200k input).
- **[V]** Buckets **must be mutually exclusive** (`input` excludes `input_*`). Langfuse subtracts details only when the object is a *strict* OpenAI-shaped usage; "if the object contains any extra key, such as a `cost` field some gateways add, it is stored as flat keys with no mapping or subtraction" → double counting risk behind gateways. OTel `gen_ai.usage.*` gets cache reads/writes subtracted from `input`.
- **[V]** No tokenizer inference any more: "If neither usage nor cost is submitted, no cost is calculated." Default prices ship with each release; self-hosted instances keep the prices of the installed version; stored costs are never recalculated.
- **[V]** Unreachable server: SDK queues and batches in the background; `flush_at`/`LANGFUSE_FLUSH_AT`, `flush_interval`/`LANGFUSE_FLUSH_INTERVAL`; `flush()` "will never throw an exception" (logs and retries); `shutdown()` flushes at exit. Span batches gzip-compressed (`LANGFUSE_OTEL_COMPRESSION=none` to disable). **[U]** retry count, queue bound, drop policy and export timeout.
- **[V]** Prompts: `langfuse.get_prompt(name, type="chat", label=..., cache_ttl_seconds=..., fallback=...)`; client cache default TTL **60 s**, stale-while-revalidate (stale returned immediately, background refresh); `cache_ttl_seconds=0` disables; `prompt.is_fallback`; `get_prompt()` raises only when no cached copy (fresh or stale) exists and the fetch fails. Default label is `production` (**[I]** from the example comment). Protected labels are EE.
- **[V]** Datasets/experiments: `langfuse.get_dataset(name)`; `dataset.run_experiment(name=, task=, evaluators=, run_evaluators=, ...)`; `langfuse.run_experiment(name=, data=, task=, evaluators=, run_evaluators=, max_concurrency=, metadata=, run_name=, description=)`; task signature `def task(*, item, **kwargs)`; evaluators return `Evaluation(name=, value=, comment=)`; `result.format()`. v5 removed `get_dataset_runs()` etc. in favour of `langfuse.api.experiments.list(...)`/`.list_items(...)`. **[U]** `create_dataset`/`create_dataset_item` signatures (page did not cover them).
- **[V]** Scores: `langfuse.create_score(name=, value=, trace_id=, observation_id=, session_id=, data_type="NUMERIC"|"CATEGORICAL"|"BOOLEAN"|"TEXT", comment=, score_id=, config_id=)`; `score_id` is an idempotency key; `span.score(...)`, `span.score_trace(...)`, `langfuse.score_current_span(...)`, `langfuse.score_current_trace(...)`. Browser feedback via `@langfuse/browser` with a scores-only public key.
- **[V]** LLM-as-a-judge runs **in the Langfuse worker**, needs an LLM connection whose model supports structured output; targets observations, traces, experiments; sampling rate; concurrency `LANGFUSE_LLM_AS_JUDGE_EXECUTION_WORKER_CONCURRENCY` (default 5). Not in the EE list → **[I]** available in OSS self-host. Code evaluators exist (separate queue/sandbox; `LANGFUSE_CODE_EVAL_*`). **The worker calls the LLM provider itself** — see design implications.
- **[V]** Dashboards: managed dashboards Home, Cost, Latency, Usage, Agent; custom dashboards with formulas. **[U]** explicit OSS statement for custom dashboards (not in the EE list).
- **[V]** Alerting: "Monitors and Alerts" (changelog 2026-06-19) on self-hosted v4+, "no alert limit" self-hosted; metrics such as average cost per trace, p95 latency, scores; destinations Slack, webhook, GitHub Actions (PagerDuty mentioned for some sources). "Spend Alerts" are **Cloud-bill only, not available self-hosted**. **Langfuse has no native hard budget on your own LLM spend** except AI-Gateway key budgets (beta). **[U]** whether a monitor can use *sum* of cost over a window (changelog shows average cost per trace only).
- **[V]** Metrics API: `GET /api/public/v2/metrics` with `view` (`observations`, `scores-numeric`, `scores-categorical`, `scores-boolean`, `billable-units`), `metrics` (`{"measure":"totalCost","aggregation":"sum"}`), `dimensions` (e.g. `providedModelName`), `filters`, `fromTimestamp`, `toTimestamp`, `config.row_limit` (default 100, max 1000). `userId`/`sessionId`/`traceId` only as top-N dimensions. `/api/public/metrics/daily` is deprecated. Data from old SDKs/raw OTel exporters can lag up to 15 minutes.
- **[V]** OTLP ingestion: `/api/public/otel` (traces: `/api/public/otel/v1/traces`), OTLP/HTTP JSON or protobuf, **no gRPC**; header `x-langfuse-ingestion-version: 4` for real-time; attributes `langfuse.user.id`, `langfuse.session.id`, `langfuse.observation.usage_details`, `langfuse.observation.cost_details`. Note: the auth header format returned by the fetch ("Bearer sk-lf-... plus `langfuse-project-id`") differs from the Basic-auth form I remember → **[U]**, confirm on the page before use.

### Q3. LiteLLM proxy vs in-process Router

- **[V]** Latest: PyPI `litellm` **1.114.2** (2026-12-19), `requires_python >=3.10,<3.16`, licence MIT. Parallel lines today: `1.108.33` (**LTS**), `1.112.9`, `1.113.7`, `1.114.2`, `1.115.0rc2`, `1.116.0.dev1`. Docker tag `ghcr.io/berriai/litellm:lts` points at the latest LTS.
- **[V]** Images: `ghcr.io/berriai/litellm:<tag>` (also `docker.litellm.ai/berriai/litellm:<tag>`); from v1.111.0 the standard image runs non-root (UID/GID 65532); before that `litellm-non_root`. Docs: pin a tag or digest, never `:latest`; GHCR images are cosign-signed since v1.83.0.
- **[V]** Licence split: MIT except `litellm/enterprise/` (own licence); key via `LITELLM_LICENSE`. Enterprise-only: SSO beyond 5 users, audit logs, JWT auth, automated key rotation, tag-based budgets, per-model budgets per key, organization/project budgets, temporary budget increases, team soft-budget email alerts, IP allowlists, secret-manager integrations, several built-in guardrail integrations and per-key/team guardrails, `/global/spend/report`. **OSS:** virtual keys, key/user/team/customer budgets and rate limits, spend logs, custom guardrails, Presidio.
- **[U]** Prometheus tier: the Prometheus page no longer carries an Enterprise label on the callback (only "Managed Batch Metrics" is Enterprise) and the Enterprise page does not list it → probably OSS now, not explicitly stated.
- **[V]** DB: virtual keys, budgets and spend tracking require **PostgreSQL** (`DATABASE_URL`, Prisma-managed schema; `DISABLE_SCHEMA_UPDATE=true` to stop auto-migration; `USE_PRISMA_MIGRATE` no longer has any effect). Without a DB the proxy still routes from `config.yaml`, but virtual keys fail ("No connected db.") and `litellm_settings.max_budget` is not enforced. Env: `LITELLM_MASTER_KEY` (must start `sk-`), `LITELLM_SALT_KEY` (cannot be rotated), `LITELLM_MODE="PRODUCTION"`. Sizing: "1 vCPU and 4Gi of memory per worker". Redis only needed for more than one instance.
- **[V]** `config.yaml` keys:
  - `model_list[].model_name`, `model_list[].litellm_params.{model, api_key: os.environ/X, timeout, stream_timeout}`, `model_list[].model_info` (pricing overrides, `disable_background_health_check`)
  - `router_settings`: `routing_strategy` (`simple-shuffle` default, `least-busy`, `usage-based-routing`, `latency-based-routing`), `fallbacks`, `content_policy_fallbacks`, `enable_pre_call_checks`, `allowed_fails`, `allowed_fails_policy`, `cooldown_time`, `disable_cooldowns`, `retry_policy`, `model_group_retry_policy`, `redis_host`/`redis_port`/`redis_password`, `enable_mid_stream_fallback_continuation`
  - `litellm_settings`: `num_retries`, `request_timeout` (default 6000 s; docs recommend 600), `default_fallbacks`, `context_window_fallbacks`, `callbacks`, `success_callback`, `failure_callback`, `drop_params`, `turn_off_message_logging`, `max_budget`, `cache`/`cache_params`, `custom_pricing_overrides_provider_returned_cost`
  - `general_settings`: `master_key`, `database_url`, `database_connection_pool_limit` (10), `proxy_batch_write_at` (default 10 s; prod doc says 60), `allow_requests_on_db_unavailable`, `disable_spend_logs`, `disable_error_logs`, `always_include_stream_usage`, `background_health_checks`, `health_check_interval` (300), `trusted_proxy_ranges`, `disable_budget_reservation` (default false)
  - **Conflict between two official pages:** the reliability page shows `context_window_fallbacks` under `router_settings`; the settings reference (first 100k chars read) lists it under `litellm_settings` only. **[U]** which is authoritative for 1.108/1.114 — test.
- **[V]** Budgets: `max_budget`, `budget_duration` (e.g. `"1mo"`) on `/key/generate`, `/key/update`; scopes proxy, team, team member (`team_member_budget`, `max_budget_in_team`), key, internal user, customer, tag (EE), session (`max_budget_per_session`). Exceeded → HTTP **422** type `budget_exceeded` (router-enforced: 429; spend unreadable with fail-closed: 503). Spend per key in `LiteLLM_VerificationTokenTable`, per request in `LiteLLM_SpendLogs`.
- **[V]** LiteLLM budgets are **not a hard ceiling**: docs describe reservation as something that "reduces concurrent overspend without making the cap a hard ceiling"; v1.112.0 release notes fix a reservation bug that "let parallel calls overspend a key, broken since v1.102.0". Spend writes are batched (`proxy_batch_write_at`).
- **[V]** Spend endpoints: `/spend/logs` (10,000-row cap), `/spend/logs/v2` (paginated), `/user/daily/activity`, `/key/info`, `/spend/tags`, `/global/spend/report` (EE). The request `user` field is caller-settable and "shouldn't be relied on for attribution".
- **[V]** Custom pricing under `model_info`: `input_cost_per_token`, `output_cost_per_token`, `cache_creation_input_token_cost`, `cache_read_input_token_cost`, `output_cost_per_reasoning_token`, `_above_200k_tokens` variants, `cost_per_second`. Traps: setting only one of input/output bills the other at **$0**; setting both to `0` **skips all budget checks** for that model.
- **[V]** Cost/usage return: response header `x-litellm-response-cost`; OpenAI-shaped `usage`; streaming usage via `stream_options={"include_usage": true}` or proxy-forced `general_settings.always_include_stream_usage: true`.
- **[V]** Prometheus: `litellm_settings.callbacks: ["prometheus"]`, `/metrics` (auth required by default since v1.85.0; `require_auth_for_metrics_endpoint: false`). Metrics: `litellm_spend_metric`, `litellm_input_tokens_metric`, `litellm_output_tokens_metric`, `litellm_total_tokens_metric`, `litellm_remaining_api_key_budget_metric`, `litellm_remaining_team_budget_metric`, `litellm_deployment_state`, `litellm_request_total_latency_metric`, `litellm_llm_api_latency_metric`, `litellm_overhead_latency_metric`, `litellm_deployment_successful_fallbacks`, `litellm_deployment_failed_fallbacks`, `litellm_deployment_cooled_down`.
- **[V]** Langfuse callback: `litellm_settings.success_callback: ["langfuse"]`, env `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`; request `metadata` keys `trace_id` (must be 32-char lowercase hex for Langfuse v4, otherwise LiteLLM **hashes it** so the id differs), `trace_user_id`, `generation_name`, `generation_id`, `tags`. The integration requires **`langfuse>=4.7,<5`** → incompatible with an app venv on SDK v5 if LiteLLM runs in-process. **[U]** `langfuse_otel` callback (page fetched empty); `existing_trace_id`/`parent_observation_id` (not on the page).
- **[V]** Health: `GET /health/liveliness` (alias `/health/liveness`) and `GET /health/readiness` — no auth, no provider calls; `GET /health` — auth, **makes a paid test call to every deployment** unless `background_health_checks` is on.

### Q4. LiteLLM risk assessment and alternatives

- **[V]** Cadence: 25 PyPI uploads between 2026-12-10 and 2026-12-19 across five version lines. An LTS line exists (1.108.x).
- **[V]** **Supply-chain compromise:** PyPI `litellm` **1.82.7 and 1.82.8** were malicious (credential stealer; 1.82.8 added a `litellm_init.pth` that runs on every Python start), live 2026-03-24 from 10:39 UTC ~40 min (conservative window to 16:00 UTC); attacker uploaded directly to PyPI, suspected origin a compromised Trivy step in CI. Official statement: **users of the official proxy Docker image were not affected**; v1.83.0 (2026-03-30) came from a rebuilt pipeline; GHCR images signed with cosign since.
- **[V]** **Advisory volume:** the repo's security advisories span 6 pages, oldest dated 2026-04-03, ten published 16–18 Dec 2026 alone. Examples: GHSA-pr9m-xfj5-j534 (Critical 9.8, **unauthenticated** admin takeover via spend-log query injection; fixed 1.108.21 / 1.111.1); GHSA-6g5v-v6mm-qqfv (Critical 9.9, any virtual key can exfiltrate provider keys and env incl. master key; fixed 1.108.33 / 1.112.9 / 1.113.7 / 1.114.1, published 2026-12-18); GHSA-r75f-5x8p-qvmc (Critical, SQL injection in key verification, Apr 2026); GHSA-jjhc-v7c2-5hh6 (Critical, OIDC auth bypass). Most hit the proxy's management/DB/MCP/pass-through/UI surface, not the routing core. **[I]** ~58 advisories in ~8.5 months.
- **[V]** Regression example touching money: budget reservation broken v1.102.0 → fixed v1.112.0.
- **[V]** Overhead (vendor benchmark): v1.110.0, one pod 4 vCPU / 8 GiB / 4 workers with Postgres+Redis+spend tracking: p99 overhead 47 ms at 100 RPS, 91 ms at 150 RPS, 651 ms at 200 RPS; planning figure ~100 RPS per pod. Irrelevant next to LLM latency at support-desk volumes; the 4 GiB per worker is the real cost on one VPS.
- Alternatives (all **[V]** from each project's own page unless marked):
  - **LangChain-native providers + `with_fallbacks` + own metering ("neither")** — no extra container, native provider features, smallest attack surface. No network chokepoint: enforcement is by convention (one module holds the keys). Does not cover LLM calls made by other containers (Langfuse evaluators).
  - **Langfuse AI Gateway** — already in the mandated stack, MIT core, native formats, auto-traced, key budgets. Public beta since 2026-11-09, known pricing bugs for cache writes, no caching, retries only via virtual models.
  - **Portkey gateway (OSS)** — MIT, Node/TS (**[I]**), fallbacks/retries/load-balancing/guardrails in OSS; logging/tracing and governance are hosted/enterprise; budgets not mentioned; a 2.0 branch is merging the enterprise gateway into OSS (in flux).
  - **Bifrost** — Apache-2.0, Go (**[I]**), README claims 11 µs added latency on t3.xlarge; virtual keys, hierarchical budgets, failover; OpenAI-compatible plus `/anthropic` drop-in; clustering/guardrails/adaptive LB are enterprise. **[U]** OSS vs enterprise line for budgets; release version.
  - **OpenRouter** — hosted only (not a self-hosted gateway); returns `usage.cost` by default; adds a third party to the data path. **[U]** fee model (page did not cover it).
  - **Envoy AI Gateway** — **renamed "Agent Router"** (repo `theagentrouter/agent-router`, site theagentrouter.ai, Agentic AI Foundation), Apache-2.0; Kubernetes + Envoy Gateway is the main path; standalone `aigw run` serves `http://localhost:1975/v1`. Kubernetes-shaped; poor fit for one Compose host. **[U]** latest version.

### Q5. LiteLLM proxy from LangChain

- **[V]** LangChain's `ChatOpenAI` docs: it "targets official OpenAI API specifications only"; non-standard fields from third parties such as `reasoning_content` "are not extracted or preserved"; for OpenRouter, **LiteLLM**, vLLM, DeepSeek "use a provider-specific package instead". With a custom base URL, `stream_usage` defaults **off** → set `stream_usage=True` (or force with the proxy's `always_include_stream_usage`).
- **[V]** LiteLLM proxy also exposes a **native Anthropic `/v1/messages`** endpoint (Anthropic SDK `base_url=<proxy>`, key in `x-api-key`), with streaming, `tools`/`tool_choice`, `thinking`, `cache_creation_input_tokens`/`cache_read_input_tokens` in usage, cost tracking, fallbacks and load balancing. Distinct from the `/anthropic/...` pass-through.
- **[I]** Therefore the fidelity-preserving path for Claude is `ChatAnthropic` pointed at the proxy's `/v1/messages`, and `ChatOpenAI(base_url=<proxy>/v1)` only for OpenAI-family models. **[U]** the exact `ChatAnthropic` parameter for the base URL (page section not read; from memory `base_url` / `anthropic_api_url`), and whether `x-litellm-response-cost` is returned on `/v1/messages`.
- **[V]** On the OpenAI-compatible path LiteLLM passes `cache_control` content-block markers to Anthropic and returns OpenAI-shaped usage where **`prompt_tokens` includes cache hits**, with `prompt_tokens_details.cached_tokens` and an Anthropic-only `cache_creation_input_tokens` extra key. That extra key makes the usage object non-strict-OpenAI — exactly the case where Langfuse stores flat keys without subtraction (Q2).
- **[V]** `ChatLiteLLM` lives in `langchain-litellm` (0.12.0, 2026-11-29; community-maintained, `langchain` listed as co-maintainer); LiteLLM's own docs still import from `langchain_community.chat_models`. It runs LiteLLM **in-process** → no gateway boundary, and pulls the pip package that was the supply-chain target.
- **[V]** `ChatAnthropic.usage_metadata` exposes `input_token_details` with `cache_read`, `cache_creation`, `ephemeral_5m_input_tokens`, `ephemeral_1h_input_tokens`. **[U]** whether `usage_metadata["input_tokens"]` is the Anthropic exclusive count or the sum incl. cache tokens (docs example is ambiguous; from memory it is the sum) — **must be pinned by a test**, it decides whether to subtract.
- **[V]** `ChatOpenAI.usage_metadata`: `input_token_details.cache_read` / `cache_creation`; on priority/flex tiers the keys get prefixes (`priority_cache_read`, `flex_reasoning`...) — "code that reads only the standard keys can miscount".

### Q6. Provider usage semantics and pricing sources

- **[V] Anthropic:** `input_tokens` = only tokens **after the last cache breakpoint**; `total_input_tokens = cache_read_input_tokens + cache_creation_input_tokens + input_tokens`; `cache_creation.ephemeral_5m_input_tokens` + `ephemeral_1h_input_tokens` = `cache_creation_input_tokens`. Multipliers: 5m write 1.25x, 1h write 2x, read 0.1x (0.05x Opus 5.5 / Sonnet 5.5; 0.025x Fable/Mythos 5.1–5.2). Thinking tokens are output tokens (**[I]**, no separate price row). Claude 4.7+ tokenizer yields ~30% more tokens for the same text. Haiku 5.5 has a >100k-prompt price tier counted on all input incl. cache.
- **[V] OpenAI:** cached tokens are **inside** the input total (billing example "12000 - 4000 - 7000"); **OpenAI now also has cache-write tokens** that must be subtracted too; reasoning tokens "are billed as output tokens" and sit inside `output_tokens` (example: 1186 output incl. 1024 reasoning, under `output_tokens_details`). Langfuse docs independently state "OpenAI reports them inclusively". **[U]** Chat Completions field names (`prompt_tokens_details.cached_tokens`, `completion_tokens_details.reasoning_tokens`) — today's pages use Responses API names only. Long-context (>272K) rates apply to the whole request; Fast/Flex/Batch tiers change price.
- **[V/U] Gemini:** pricing rows read "Output price (including thinking tokens)"; cached content has its own lower rate plus (on some models) hourly storage. The token docs now describe `total_cached_tokens`, `total_output_tokens`, `total_thought_tokens` as separate usage categories. **[U]** whether prompt totals include cached tokens and whether output totals include thought tokens — the page did not say; test before supporting Gemini.
- Normalisation rule that follows: convert every provider response to **exclusive buckets** before pricing — `input_uncached`, `cache_read`, `cache_write_5m`, `cache_write_1h`, `output` (reasoning included, never added again).
- **[V] Pricing-page URLs** (see register): Anthropic `https://platform.claude.com/docs/en/about-claude/pricing` (canonical marketing page `https://claude.com/pricing`); OpenAI `https://developers.openai.com/api/docs/pricing`; Google `https://ai.google.dev/gemini-api/docs/pricing` (301 → `https://aistudio.google.com/docs/pricing`).
- **[V] Prices read today (2026-12-19), USD per MTok, standard tier** — examples only, re-read before use:
  - Anthropic (input / 5m write / 1h write / cache read / output): Opus 5.5 4 / 5 / 8 / 0.20 / 20; Sonnet 5.5 2 / 2.50 / 4 / 0.10 / 10; Haiku 5.5 (<=100k prompt) 0.10 / 0.125 / 0.20 / 0.01 / 0.50; Haiku 4.5 1 / 1.25 / 2 / 0.10 / 5. Batch -50%. `inference_geo: "us"` x1.1.
  - OpenAI (input / cached input / output): gpt-6.2-sol 2.00 / 0.10 / 10.00; gpt-6.1-terra 1.00 / 0.05 / 5.00; gpt-6-luna 0.10 / 0.01 / 0.50.
  - Google (input / output / caching): gemini-4-carbon 4.00 / 20.00 / 0.20; gemini-4-neon 3.00 / 15.00 / 0.15.
- **[V] LiteLLM `model_prices_and_context_window.json`:** 7,632 entries; ~3,334 commits touching the file; three commits within one hour today (head `0862d514db`, 2026-12-19T02:10Z). Spot check against Anthropic's page today matched for `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`, `claude-haiku-4-5` (incl. `cache_creation_input_token_cost_above_1hr`). Useful as a **seed and cross-check**, not as authority: community-maintained, high churn, tier/discount coverage uneven. Version it by **pinning the commit SHA** and copying the needed rows into our own price table with `effective_from`. **[U]** the env vars for a local/offline cost map (`LITELLM_LOCAL_MODEL_COST_MAP`, `LITELLM_MODEL_COST_MAP_URL` — from memory, not confirmed today).

### Q7. Concurrency-safe budget reservation in PostgreSQL

- **[V] Single-statement conditional UPDATE is safe under Read Committed.** Docs: a would-be updater "will wait for the first updating transaction to commit or roll back"; then "The search condition of the command (the `WHERE` clause) is re-evaluated to see if the updated version of the row still matches". So `UPDATE budget SET reserved = reserved + :amt WHERE id = :id AND spent + reserved + :amt <= limit_amount RETURNING ...` cannot oversubscribe; zero rows returned = denied. One round trip, no explicit lock, no retry loop.
- **[V] Do not run it under Repeatable Read / Serializable** without a retry wrapper: those levels raise `could not serialize access due to concurrent update` (SQLSTATE `40001`) and "must be prepared to retry transactions".
- **[V] `SELECT ... FOR UPDATE`** gives the same guarantee with two statements; needed only when the decision reads several rows. Holding the lock across the LLM call is wrong: "it is a bad idea for applications to hold transactions open for long periods of time". With several budget rows (tenant + conversation), lock/update in a **consistent order** ("best defense against deadlocks").
- **[V] Advisory locks**: "the system does not enforce their use"; transaction-level ones release at transaction end, session-level ones survive rollback. No advantage over a row lock when a balance row already exists; use only for serialising the reaper job.
- **[V] Idempotency**: `INSERT ... ON CONFLICT (idempotency_key) DO NOTHING RETURNING ...` returns no row on a duplicate ("Only rows that were successfully inserted, updated, or selected will be returned"); `ON CONFLICT DO UPDATE` "guarantees an atomic INSERT or UPDATE outcome ... even under high concurrency".
- **[V] Reaping**: `SELECT ... FOR UPDATE SKIP LOCKED` is the documented fit for "multiple consumers accessing a queue-like table" — use it to claim expired reservations.
- **[I] Pattern (design sketch, not from the docs):** balance row (`limit_amount`, `spent`, `reserved`, `CHECK (spent >= 0 AND reserved >= 0)`) + append-only ledger of reservations/settlements. Reserve = conditional UPDATE + ledger INSERT in one short transaction. Reconcile = one transaction: mark reservation settled (guarded by `WHERE state = 'held'`, so a second settle is a no-op), `reserved -= held`, `spent += actual`. Reaper = settle `held` rows past `expires_at`. Fail-closed = any DB error or zero rows → no LLM call.
- Money type: `numeric` (or integer micro-USD), never float — prices go down to $0.01/MTok = 1e-8 USD per token.

---

## B. Design implications

### Gateway recommendation

**Use the LiteLLM _proxy_ (not the in-process SDK, not `ChatLiteLLM`) as an internal-only egress chokepoint, with the application's PostgreSQL ledger as the only budget authority.** LiteLLM's own budgets are a coarse second backstop, never the control.

Why the proxy rather than "neither":
- "No component may bypass the gateway" can only be *enforced* at the network: provider API keys exist in exactly one container. More than one container makes LLM calls — the agent service **and the Langfuse worker** (LLM-as-a-judge, playground). An in-app wrapper cannot govern the second one.
- The March 2026 compromise hit the **pip package**, i.e. the in-process path; the official Docker image was not affected. In-process also drags in `langfuse<5` for LiteLLM's Langfuse callback, which conflicts with SDK v5.

Why it must be hardened and replaceable:
- ~58 advisories since April 2026, including unauthenticated admin takeover and provider-key exfiltration fixed **this week**. Conditions for use: no Traefik route and no published port (reachable only on the internal Docker network); pin an **LTS** tag by digest and verify the cosign signature; patch within days of an advisory; Admin UI, MCP, pass-through endpoints, SSO and guardrail plugins unused; one virtual key per consumer (agent, Langfuse worker); provider keys only in the proxy's environment; `/health/readiness` for probes, never `/health`.
- The agent talks to it through LangChain's stock `ChatAnthropic` / `ChatOpenAI` with a base URL. Nothing LiteLLM-specific in agent code, so swapping the gateway (Langfuse AI Gateway at GA, Bifrost) is a config change.
- If Phase 1 decides that **only the agent service calls models** (judges run from the app via `run_experiment`, no Langfuse LLM connection), then "neither" — LangChain providers + `with_fallbacks` behind one module — is the simpler and safer choice. The decision hinges on that one question.

Re-evaluate **Langfuse AI Gateway** when it leaves beta: it is already in the mandated stack, MIT, native-format, auto-traced. Today its cache-write pricing bugs and beta status rule it out for a money path.

### Metering data flow

1. **Estimate** worst-case cost: counted input tokens x input price + `max_tokens` x output price, from our own versioned price table.
2. **Reserve** in the ledger (single conditional `UPDATE ... RETURNING`, Read Committed, tenant-scoped under `app.tenant_id`), with an idempotency key (run id + node + attempt) and `expires_at`. Zero rows or DB error → refuse the call (fail closed).
3. **Call** through the gateway with `max_tokens` always set (bounds the reservation) and streaming usage enabled.
4. **Normalise** provider usage to exclusive buckets (Q6), price it with the pinned table version, and **reconcile** in one transaction (settle reservation, `reserved -= held`, `spent += actual`).
5. **Report** to Langfuse with explicit `usage_details` **and `cost_details`** (ingested cost wins), so Langfuse shows the ledger's numbers instead of inferring from stale bundled prices. Langfuse is observability, not authority.
6. **Reap** expired `held` reservations (`FOR UPDATE SKIP LOCKED`); when the outcome is unknown, settle at the reserved amount (conservative) and flag for reconciliation.
7. **Reconcile nightly**, three ways: ledger vs Langfuse `GET /api/public/v2/metrics` (`totalCost` sum by model) vs LiteLLM `/spend/logs/v2`; monthly vs provider invoices.

Tracing without double counting: trace **from the app only** (`langfuse.langchain.CallbackHandler` + `propagate_attributes`). Leave the proxy's `langfuse` callback **off** — it would create a second generation with its own cost for every call.

### Other implications

- **Langfuse footprint:** official minimum is 4 cores / 16 GiB / 100 GiB for Langfuse alone, and Langfuse says Compose has "no high availability, scaling or backup". Size the VPS for that plus the platform, and own ClickHouse/MinIO/Postgres backups ourselves.
- **Platform contracts** (root `CLAUDE.md`): Langfuse's bundled `postgres` must not run (no second Postgres) → a separate `langfuse` **database** on the shared server, PostgreSQL >= 15, UTC; LiteLLM likewise needs its own database with a Prisma-managed schema. Both are third-party schemas without `tenant_id`/RLS and with their own migrators — an explicit exception that `DB\platform-db` and `INFRA\platform-infra` must own and record. ClickHouse, MinIO and the Langfuse Redis are new shared infrastructure for `INFRA\platform-infra`; whether the existing Valkey can serve Langfuse (needs Redis 7+ semantics, `noeviction`) is untested.
- **Langfuse and the browser:** `langfuse-web` (3000) and MinIO media endpoint (9090) must be reachable by operators' browsers → Traefik routes; the compose default binds both to all interfaces, which must not reach production as-is.
- **SDK pin:** Python >= 3.11, `langfuse` 5.x, server >= 4.59.0, `langchain-core>=1`. Budget for churn: three SDK majors in 16 months.
- **Prompt availability:** `get_prompt(..., fallback=...)` with fallbacks committed in the repo, so a Langfuse outage cannot stop the agent; record `is_fallback` on the trace.
- **Alerting:** Langfuse monitors (Slack/webhook) cover quality/latency/average-cost drift; **budget alerts come from the ledger**, since Langfuse has no self-hosted hard budget or summed-spend alert we could verify.

---

## C. Open risks

1. **LiteLLM security velocity.** Critical advisories weekly; an exposed or stale proxy leaks every provider key. Mitigated only by network isolation + fast patching; residual risk is real.
2. **LiteLLM cost numbers are not authoritative.** Reservation regressions (v1.102–v1.112), batched spend writes, `$0` pricing traps. Never gate on them.
3. **Usage-shape drift → silent double counting.** Anthropic exclusive vs OpenAI inclusive, new OpenAI cache-write tokens, LangChain tier-prefixed keys, Langfuse's strict-shape rule. Needs contract tests per provider/model against recorded real responses.
4. **Unverified `usage_metadata` semantics** for `ChatAnthropic` (inclusive or exclusive `input_tokens`) and all Gemini fields.
5. **Reservation under-estimation.** Thinking/reasoning tokens are output; if `max_tokens` is unset or tool loops run long, actual > reserved. Policy needed: allow bounded overdraft or cap per call.
6. **Price table staleness.** Prices changed materially this year (cache-read multipliers now differ per model; long-context tiers). Needs an owner, `effective_from` rows and a diff job against the pinned LiteLLM map.
7. **Langfuse on Compose in production** is against the vendor's own guidance; ClickHouse + MinIO are new stateful systems with no backup story out of the box. `cgr.dev/chainguard/minio` is unpinned in the official file.
8. **Langfuse evaluator spend** is outside the ledger unless routed through the gateway with its own key and budget.
9. **Trace loss is silent.** The SDK never raises; queue bounds/drop policy unverified. Do not use Langfuse data as an audit record.
10. **Langfuse ownership/licence drift.** Copyright now ClickHouse, Inc.; fast feature movement (AI Gateway, Halo, billable units). EE boundary may move; re-check at each upgrade.
11. **Platform-contract exceptions** (two third-party databases, three new infra services) need sign-off from the owning repositories before design proceeds.

---

## D. Source register

All checked 2026-12-19.

| URL | Source type | Date checked | What it establishes | Why it applies | Limitations / uncertainty |
|---|---|---|---|---|---|
| https://raw.githubusercontent.com/langfuse/langfuse/main/docker-compose.yml | Official compose file (raw) | 2026-12-19 | Services, images, tags, every env var name and default | Basis for our Langfuse deployment | `main` branch, not a release tag; changes often |
| https://github.com/langfuse/langfuse/releases | Official releases | 2026-12-19 | v4.101.0 latest; cadence | Version pinning | Page shows day/month only; year inferred; first 100k chars read |
| https://langfuse.com/self-hosting/deployment/docker-compose | Official docs | 2026-12-19 | 4 cores/16 GiB/100 GiB; Compose not for production | VPS sizing, risk | Read via summarising fetcher |
| https://langfuse.com/self-hosting/configuration | Official docs | 2026-12-19 | Required env vars | Deployment config | Does not state shared-Postgres support |
| https://langfuse.com/self-hosting/deployment/infrastructure/postgres | Official docs | 2026-12-19 | PG >= 15, `public` schema, UTC | Shared-server decision | Privileges not documented |
| https://langfuse.com/self-hosting/administration/headless-initialization | Official docs | 2026-12-19 | `LANGFUSE_INIT_*` | Reproducible bootstrap | Update-on-change behaviour not stated |
| https://langfuse.com/self-hosting/license-key | Official docs | 2026-12-19 | EE-only feature list, `LANGFUSE_EE_LICENSE_KEY` | Licence scope | List can change per release |
| https://github.com/langfuse/langfuse/blob/main/LICENSE | Licence file | 2026-12-19 | MIT except `ee/` dirs; copyright holder | Licence | `ee/LICENSE` text not read |
| https://langfuse.com/self-hosting/configuration/ai-gateway | Official docs | 2026-12-19 | AI Gateway requirements and env vars | Alternative gateway | No licence/maturity statement on this page |
| https://langfuse.com/blog/introducing-gateway | Vendor blog | 2026-12-19 | Public beta 2026-11-09, Rust, MIT core, native formats | Alternative gateway | Marketing source |
| https://langfuse.com/docs/gateway/features/budgets | Official docs | 2026-12-19 | Budget scopes, 429 `spend_limit_exceeded`, estimation on streaming | Alternative gateway | Atomicity not stated |
| https://langfuse.com/faq/all/ai-gateway-known-limitations | Official FAQ | 2026-12-19 | Pricing bugs, no caching, retry limits | Rules out for money path now | May lag the feature set |
| https://langfuse.com/docs/gateway/features/virtual-models | Official docs (via search result) | 2026-12-19 | Fallbacks/load balancing via virtual models | Alternative gateway | Seen through search summary only, page not fetched |
| https://pypi.org/pypi/langfuse/json | Package registry | 2026-12-19 | 5.3.0, dates of majors, Python >= 3.11, OTel deps | SDK pin | — |
| https://langfuse.com/integrations/frameworks/langchain | Official docs | 2026-12-19 | Handler import, metadata keys, `propagate_attributes` | LangGraph integration | Prompt linking not covered |
| https://langfuse.com/docs/observability/sdk/upgrade-path/python-v4-to-v5 | Official docs | 2026-12-19 | v5 breaking changes, server >= 4.59.0 | SDK pin | — |
| https://langfuse.com/docs/observability/sdk/upgrade-path/python-v3-to-v4 | Official docs | 2026-12-19 | `propagate_attributes`, renames, metadata limits | SDK usage | — |
| https://langfuse.com/docs/observability/features/token-and-cost-tracking | Official docs | 2026-12-19 | `usage_details`/`cost_details`, inference rules, exclusivity | Cost accounting | — |
| https://langfuse.com/docs/observability/features/queuing-batching | Official docs | 2026-12-19 | Background batching, `flush()` never throws | Failure behaviour | Retry/drop limits not stated |
| https://langfuse.com/docs/prompt-management/features/caching | Official docs | 2026-12-19 | TTL 60 s, `cache_ttl_seconds`, SWR | Prompt availability | Label args not documented here |
| https://langfuse.com/docs/prompt-management/features/guaranteed-availability | Official docs | 2026-12-19 | `fallback`, `is_fallback`, when it throws | Prompt availability | — |
| https://langfuse.com/docs/evaluation/experiments/experiments-via-sdk | Official docs | 2026-12-19 | `run_experiment`, `Evaluation` | Evals | Dataset creation API not covered |
| https://langfuse.com/docs/evaluation/evaluation-methods/llm-as-a-judge | Official docs | 2026-12-19 | Runs in worker, needs LLM connection | Gateway scope | No explicit licence statement |
| https://langfuse.com/docs/evaluation/evaluation-methods/scores-via-sdk | Official docs | 2026-12-19 | `create_score` and friends | Feedback | — |
| https://langfuse.com/docs/metrics/features/metrics-api | Official docs | 2026-12-19 | `/api/public/v2/metrics` | Reconciliation | Measure list not enumerated |
| https://langfuse.com/docs/metrics/features/custom-dashboards | Official docs | 2026-12-19 | Managed + custom dashboards | Dashboards | No availability statement |
| https://langfuse.com/changelog/2026-06-19-monitors | Vendor changelog | 2026-12-19 | Monitors/alerts on self-hosted v4, destinations | Alerting | Only average cost per trace shown |
| https://langfuse.com/docs/administration/spend-alerts | Official docs (via search result) | 2026-12-19 | Spend alerts are Cloud-bill only | No native budget alert | Search summary only |
| https://langfuse.com/integrations/native/opentelemetry | Official docs | 2026-12-19 | OTLP endpoint, attributes, no gRPC | OTLP ingestion | Auth header format needs re-check |
| https://pypi.org/pypi/litellm/json | Package registry | 2026-12-19 | 1.114.2, release cadence, licence | Version/risk | Removed (malicious) versions do not appear |
| https://github.com/BerriAI/litellm/releases | Official releases | 2026-12-19 | Version lines, LTS, image names | Pinning | Year inferred |
| https://github.com/BerriAI/litellm/blob/main/LICENSE | Licence file | 2026-12-19 | MIT except `litellm/enterprise/` | Licence | Enterprise licence text not read |
| https://docs.litellm.ai/docs/enterprise | Official docs | 2026-12-19 | Enterprise-only features | Licence scope | Prometheus not mentioned |
| https://docs.litellm.ai/docs/proxy/enterprise | Official docs | 2026-12-19 | — | — | **Fetch failed: HTTP 404** |
| https://docs.litellm.ai/docs/proxy/prometheus | Official docs | 2026-12-19 | Metric names, `/metrics` auth | Monitoring | Tier not stated |
| https://docs.litellm.ai/docs/proxy/reliability | Official docs | 2026-12-19 | Fallback/retry/cooldown keys | Config | Conflicts with settings reference on key placement |
| https://docs.litellm.ai/docs/proxy/config_settings | Official docs | 2026-12-19 | Settings reference | Config | Only first 100k of 286k chars read |
| https://docs.litellm.ai/docs/proxy/prod | Official docs | 2026-12-19 | Production checklist, sizing | Deployment | — |
| https://docs.litellm.ai/docs/proxy/docker_quick_start | Official docs | 2026-12-19 | Images, env, DB-less behaviour | Deployment | — |
| https://docs.litellm.ai/docs/proxy/virtual_keys | Official docs | 2026-12-19 | Postgres requirement, key params | Keys | — |
| https://docs.litellm.ai/docs/proxy/budgets | Official docs | 2026-12-19 | Budget scopes, error codes, reservation "not a hard ceiling" | Why ledger is authority | Timing details thin |
| https://docs.litellm.ai/docs/proxy/users | Official docs | 2026-12-19 | — | — | **Fetch returned empty content** |
| https://docs.litellm.ai/release_notes/v1.112.0/v1-112-0 | Release notes (via search result) | 2026-12-19 | Reservation overspend bug v1.102–v1.112 | Regression evidence | Search summary only |
| https://docs.litellm.ai/docs/proxy/cost_tracking | Official docs | 2026-12-19 | Spend logs, endpoints, headers | Reconciliation | Write path not described |
| https://docs.litellm.ai/docs/proxy/custom_pricing | Official docs | 2026-12-19 | Pricing keys, $0 traps | Pricing | Cost-map env vars not covered |
| https://docs.litellm.ai/docs/proxy/health | Official docs | 2026-12-19 | Health endpoints, paid `/health` | Probes | — |
| https://docs.litellm.ai/docs/proxy/logging | Official docs | 2026-12-19 | Langfuse callback, `langfuse>=4.7,<5`, metadata | Tracing decision | — |
| https://docs.litellm.ai/docs/observability/langfuse_otel_integration | Official docs | 2026-12-19 | — | — | **Fetch returned empty content** |
| https://docs.litellm.ai/docs/completion/usage | Official docs | 2026-12-19 | Streaming usage, `always_include_stream_usage` | Metering | — |
| https://docs.litellm.ai/docs/completion/prompt_caching | Official docs | 2026-12-19 | `cache_control` passthrough, inclusive `prompt_tokens` | Double-count risk | — |
| https://docs.litellm.ai/docs/anthropic_unified | Official docs | 2026-12-19 | Native `/v1/messages` on the proxy | Claude fidelity path | Caching behaviour not spelled out |
| https://docs.litellm.ai/docs/langchain/ | Official docs | 2026-12-19 | LangChain usage, `extra_body` metadata | Integration | Still references `langchain_community` |
| https://docs.litellm.ai/docs/benchmarks | Vendor benchmark | 2026-12-19 | Overhead figures | Performance | Vendor-run, mock upstream |
| https://docs.litellm.ai/blog/security-update-march-2026 | Vendor security notice | 2026-12-19 | 1.82.7/1.82.8 compromise, Docker unaffected | Supply-chain risk | "Investigation active" as last updated 2026-03-27 |
| https://github.com/BerriAI/litellm/security/advisories | Security advisories | 2026-12-19 | Volume and severity of advisories | Risk | Pages 2–5 not read; count inferred |
| https://github.com/BerriAI/litellm/security/advisories/GHSA-pr9m-xfj5-j534 | Security advisory | 2026-12-19 | Unauth admin takeover, fixed versions | Risk, patch floor | No CVE assigned |
| https://github.com/BerriAI/litellm/security/advisories/GHSA-6g5v-v6mm-qqfv | Security advisory | 2026-12-19 | Key exfiltration, fixed versions | Risk, patch floor | No CVE assigned |
| https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json | Data file | 2026-12-19 | Structure, entry count, sample prices | Pricing seed | Community-maintained, high churn |
| https://pypi.org/project/langchain-litellm/ | Package registry | 2026-12-19 | 0.12.0, maintainers | `ChatLiteLLM` option | Classes not listed on page |
| https://docs.langchain.com/oss/python/integrations/chat/openai | Official docs | 2026-12-19 | `ChatOpenAI` is OpenAI-spec only; `stream_usage`; tier-prefixed keys | Q5 decision | — |
| https://docs.langchain.com/oss/python/integrations/chat/anthropic | Official docs | 2026-12-19 | Caching, thinking, `usage_metadata` shape | Q5 decision | First 100k chars; base-URL param and inclusive/exclusive not confirmed |
| https://platform.claude.com/docs/en/build-with-claude/prompt-caching | Official docs | 2026-12-19 | Usage field semantics, multipliers | Normalisation | First 100k chars read |
| https://platform.claude.com/docs/en/about-claude/pricing | Official pricing | 2026-12-19 | Anthropic prices | Price table | Page defers to claude.com/pricing as most current |
| https://developers.openai.com/api/docs/pricing | Official pricing | 2026-12-19 | OpenAI prices, tiers | Price table | Reasoning billing not on this page |
| https://developers.openai.com/api/docs/guides/prompt-caching | Official docs | 2026-12-19 | Cached + cache-write tokens inside input | Normalisation | Responses API names only |
| https://developers.openai.com/api/docs/guides/reasoning | Official docs | 2026-12-19 | Reasoning billed as output | Normalisation | Inclusion implied by example |
| https://ai.google.dev/gemini-api/docs/pricing → https://aistudio.google.com/docs/pricing | Official pricing | 2026-12-19 | Gemini prices; output incl. thinking | Price table | 301 redirect; first 100k chars |
| https://ai.google.dev/gemini-api/docs/tokens → https://aistudio.google.com/docs/tokens | Official docs | 2026-12-19 | Usage categories | Normalisation | Inclusive/exclusive not stated |
| https://www.postgresql.org/docs/current/transaction-iso.html | PostgreSQL docs | 2026-12-19 | Read Committed re-evaluates WHERE; 40001 retry | Reservation correctness | "current" = PG 19 docs; behaviour long-standing |
| https://www.postgresql.org/docs/current/explicit-locking.html | PostgreSQL docs | 2026-12-19 | Row locks, advisory locks, deadlock guidance | Pattern choice | — |
| https://www.postgresql.org/docs/current/sql-select.html | PostgreSQL docs | 2026-12-19 | `SKIP LOCKED` for queue-like tables | Reaper | — |
| https://www.postgresql.org/docs/current/sql-insert.html | PostgreSQL docs | 2026-12-19 | `ON CONFLICT` atomicity, RETURNING | Idempotency | — |
| https://github.com/maximhq/bifrost | Project README | 2026-12-19 | Bifrost features, licence, overhead claim | Alternative | Vendor claims; OSS/enterprise line unclear |
| https://github.com/Portkey-AI/gateway | Project README | 2026-12-19 | Portkey OSS scope | Alternative | 2.0 in flux |
| https://github.com/envoyproxy/ai-gateway | Project README | 2026-12-19 | Renamed Agent Router; K8s-first; `aigw run` | Alternative | Docs site redirect (theagentrouter.ai) not followed |
| https://openrouter.ai/docs/use-cases/usage-accounting | Official docs | 2026-12-19 | Usage/cost in response | Alternative | Fees/data handling not covered |

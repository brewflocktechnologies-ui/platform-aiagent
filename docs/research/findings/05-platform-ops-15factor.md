# 05 - Platform, operations and the "15-factor" question

Role: Platform / DevOps Engineer. Phase 0, research only. Date checked for every source: **2026-12-19**.

How to read the marks:

- **Verified** - read today from a primary source (vendor docs, spec, PyPI JSON API, GitHub API or raw repository file).
- **Unverified** - from prior knowledge, from a secondary source, or the fetch failed. Treat as a hypothesis to confirm before it carries a decision.
- **Estimate** - my own sizing judgement; nobody published it.

Versions are "latest release on the registry today", read from `pypi.org/pypi/<pkg>/json` and `api.github.com/repos/<repo>/releases/latest`. They are a snapshot, not a pin recommendation; pin in the lockfile.

---

## (a) Findings

### Q1. "15-factor app": provenance

- **Verified** - The Twelve-Factor App (12factor.net) has exactly twelve factors: I Codebase, II Dependencies, III Config, IV Backing services, V Build/release/run, VI Processes, VII Port binding, VIII Concurrency, IX Disposability, X Dev/prod parity, XI Logs, XII Admin processes. The site still shows "Last updated 2017" for the factor text.
- **Verified** - It was open-sourced on 12 Nov 2024 (blog post by Yehuda Katz on 12factor.net; Heroku announcement). Governance: maintainers, changes land on a `next` branch until a round of updates is agreed.
- **Verified** - Current status: no revised set of factors has been published. Newest post on 12factor.net/blog is 03 Apr 2025. GitHub API: `twelve-factor/twelve-factor` last push 2025-08-21; `heroku/12factor` last push 2026-11-19; neither archived. Read this as "open, slow, no new canonical text".
- **Verified** - Kevin Hoffman, *Beyond the Twelve-Factor App*, defines 15 factors. Chapter titles in order, from the ebook table of contents: 1 One Codebase, One Application; 2 API First; 3 Dependency Management; 4 Design, Build, Release, Run; 5 Configuration, Credentials, and Code; 6 Logs; 7 Disposability; 8 Backing Services; 9 Environment Parity; 10 Administrative Processes; 11 Port Binding; 12 Stateless Processes; 13 Concurrency; 14 Telemetry; 15 Authentication and Authorization. The three additions over Heroku's twelve are API first, Telemetry, and Authentication and authorization. The order in the brief is correct.
- **Unverified** - Publisher and year (O'Reilly, for Pivotal, 2016): the O'Reilly catalogue page returned HTTP 403; the copy read is the one hosted on vmware.com, which shows no date.
- **Verified (by absence)** - "15-factor" is not a standard. There is no standards body, no versioned specification and no conformance test; it is one author's book, repeated by vendors (IBM, Dynatrace, VMware). Cite it as "Hoffman's 15 factors".
- **Our own extensions, not Hoffman's:** "security and secrets", "reliability and resilience", "deployment and release management". Hoffman covers credentials inside factor 5 and identity inside factor 15; he has no factor for resilience, release strategy, backups or supply chain. Label these "project extensions" wherever they appear.

What compliance means for a containerised FastAPI + LangGraph service with durable agent state in Postgres:

| # | Factor (Hoffman) | Concrete meaning here |
|---|---|---|
| 1 | One codebase, one application | One repository builds one image. API and any later worker are the same image with a different command, not a second codebase. |
| 2 | API first | The OpenAPI document and the SSE event schema (event names, payloads, sequence id) are written and reviewed before the console; contract tests run against them. |
| 3 | Dependency management | `pyproject.toml` + `uv.lock`; image built with `uv sync --locked`; nothing installed at container start; base image pinned by tag and digest. |
| 4 | Design, build, release, run | CI builds one immutable image per commit; a release is image digest + environment; running containers are never patched. Schema migration is a release step (one-shot container), not app startup. |
| 5 | Configuration, credentials and code | All settings from the environment through one `pydantic-settings` class; `.env` git-ignored, `.env.example` without values; secrets as Compose secrets or env on the VPS, never in the image or the repository. |
| 6 | Logs | JSON lines to stdout only; no log files, no rotation in the app; Docker rotates; every line carries `trace_id`, `run_id`, `tenant_id`. |
| 7 | Disposability | Fast start; on SIGTERM stop accepting, let in-flight graph steps reach a checkpoint, release run leases, exit inside the stop grace period. A killed process loses nothing that was checkpointed. |
| 8 | Backing services | Postgres, the LLM gateway, RAGFlow and Langfuse are URLs plus credentials; swapping local for hosted is a config change. Langfuse or RAGFlow being down must not fail a run. |
| 9 | Environment parity | The same Compose files and image digests on Windows and on the VPS; the same Postgres major version; tests run against real Postgres (testcontainers), not SQLite. |
| 10 | Administrative processes | Migrations, the recovery sweep, re-index and retention run as one-off commands of the same image (`docker compose run --rm`), never by hand in a shell on the server. |
| 11 | Port binding | Uvicorn binds a port inside the container; only Traefik publishes ports; the service publishes none. |
| 12 | Stateless processes | No conversation, run or stream state in process memory that a second instance needs. Agent state is in the LangGraph Postgres checkpointer; stream events are in a table; an in-memory map of live tasks is a cache of work this instance owns, nothing more. |
| 13 | Concurrency | Scale by adding containers. One asyncio event loop per container; blocking calls go to threads; the connection pool is sized per instance against Postgres `max_connections`. |
| 14 | Telemetry | OpenTelemetry traces and metrics, health and readiness endpoints, LLM traces to Langfuse; token, cost and latency metrics per tenant. |
| 15 | Authentication and authorization | Every endpoint, including the event stream, authenticates; `tenant_id` comes from the verified identity, never from the request body; row-level security enforces it in Postgres. |

### Q2. Reverse proxy: Traefik v3 vs Caddy v2

- **Verified** - Traefik latest is **v3.8.3** (2026-12-17). Caddy latest is **v2.11.9** (2026-11-05).
- **Verified** - Traefik rate limiting is built in (`RateLimit` middleware: `average`, `period`, `burst`, `sourceCriterion`). Counters are in memory per instance by default; a `redis` option makes them distributed.
- **Verified** - Caddy rate limiting is a third-party module, `mholt/caddy-ratelimit`, which needs a custom build (`xcaddy build --with ...`); it is "not an official Caddy organization repository"; only tag is v0.1.0; last push 2026-06-12. That means maintaining our own Caddy image.
- **Verified** - Docker-label routing: native in Traefik (Docker provider). In Caddy it needs another third-party project, `lucaslorentz/caddy-docker-proxy` (v2.13.1, active), again a custom image.
- **Verified** - Traefik streaming: no response buffering unless the opt-in `Buffering` middleware is attached; that middleware "conflicts with streaming responses such as Server-Sent Events". `responseForwarding.flushInterval` defaults to 100 ms and is ignored for responses recognised as streaming (written through immediately). The docs do not name `text/event-stream` on that page (**Unverified** that SSE is what "recognised as streaming" means, though it is the standard Go `ReverseProxy` behaviour).
- **Verified** - Traefik entry point timeouts: `readTimeout` 60 s, `writeTimeout` 0 (none), `idleTimeout` 180 s. A long SSE response is not cut by default; setting a non-zero `writeTimeout` would cut it.
- **Verified** - Caddy streaming: "By default, the proxy partially buffers the response", but responses with `Content-Type: text/event-stream` are flushed immediately; `flush_interval -1` forces it. No stream timeout by default.
- **Verified** - Traefik metrics backends: Prometheus, OpenTelemetry (OTLP), Datadog, InfluxDB v2, StatsD. Per-router labels are off by default (`addRoutersLabels`).
- **Unverified in detail** (documentation pages exist and returned HTTP 200, content not re-read today): Traefik ACME certificate resolvers, `ForwardAuth` middleware, access logs; Caddy automatic HTTPS, `forward_auth`, `log`, `/metrics`. Both products have all four features; the difference is rate limiting and Docker labels.
- **Context** - The surrounding platform already runs Traefik in `INFRA\platform-infra`, with `<service>.platform.localhost` host names, and forbids a second gateway.

### Q3. SSE vs WebSocket

- **Verified** (WHATWG HTML, server-sent events) - `EventSource(url, {withCredentials})` is the whole API: no method choice (GET), no custom request headers. On reconnect the browser sends `Last-Event-ID` with the last `id` seen. `retry:` sets the reconnect delay. Lines starting with `:` are comments; the spec advises "a comment line ... every 15 seconds or so" against proxies that drop idle connections. The spec warns about a per-server connection limit when several tabs open streams, and that any status other than 200 stops reconnection.
- **Unverified by fetch today** - the number "6 connections per browser per origin on HTTP/1.1, about 100 streams on HTTP/2" comes from MDN and browser behaviour; the MDN page is reachable but my text extraction did not return the sentence.
- **Verified** - FastAPI has native SSE since **0.135.0**: `fastapi.sse.EventSourceResponse` and `ServerSentEvent`. It sends a keep-alive comment every 15 s, sets `Cache-Control: no-cache` and `X-Accel-Buffering: no`, works with any HTTP method including POST, and the tutorial shows resuming from the `Last-Event-ID` header. FastAPI latest is **0.168.3** (2026-12-17), on Starlette **1.11.1**.
- **Verified** - `sse-starlette` latest is **4.0.1** (2026-12-15), repository pushed 2026-12-16, not archived; adds `send_timeout`, cooperative shutdown (`shutdown_event`, `shutdown_grace_period`), configurable ping. It is maintained, but no longer required.
- **Verified** (Starlette source, `responses.py`) - `StreamingResponse` listens for `http.disconnect` and cancels the response task group; `request.is_disconnected()` is the documented polling check. So a generator is cancelled when the client goes away. The FastAPI SSE tutorial itself does not document disconnect handling.
- **Verified** - Proxy pitfalls documented by `sse-starlette`: Nginx buffers by default (fix: `X-Accel-Buffering: no`); CDNs (Cloudflare, Akamai, F5) may buffer; load-balancer idle timeouts must exceed the ping interval.
- **Context** - The platform rule is that no token reaches a browser; browsers call `/bff` with a session cookie. `EventSource` sends cookies, so its "no custom headers" limit does not bite here. The BFF (Spring) then sits in the stream path and must proxy without buffering - **Unverified**, owned by `BE\platform-bff`.
- WebSocket: bidirectional, but no automatic reconnect, no `Last-Event-ID`, its own auth handshake, and separate proxy handling. Nothing in v1 needs client-to-server messages on the same socket (cancel is an ordinary POST).

### Q4. Python toolchain

Versions (all **Verified**, PyPI/GitHub today):

| Tool | Latest | Released | Note |
|---|---|---|---|
| CPython | 3.15.3 (bugfix), 3.14.11 (bugfix), 3.13.18 (security only), 3.12.16 (security only) | - | 3.13 and 3.12 no longer get bugfix releases |
| uv | 0.14.0 | 2026-12-17 | still 0.x |
| Ruff | 0.17.8 | 2026-12-17 | |
| mypy | 2.5.0 | 2026-12-16 | |
| Pyright | 1.1.414 | 2026-09-10 | no release for three months; reason **Unverified** |
| ty (Astral) | 1.5.0 | - | PyPI classifier "Production/Stable"; not evaluated |
| pytest / pytest-asyncio | 9.2.0 / 1.5.0 | 2026-10 / 2026-11 | |
| testcontainers | 4.15.0 | 2026-07-24 | |
| pip-audit | 2.10.1 | 2026-06-10 | |
| Bandit | 1.9.4 | 2026-02-25 | slow cadence; Ruff `S` rules cover most of it |
| Semgrep | 1.190.0 | 2026-12-17 | |
| Trivy / Grype | v0.77.0 / v0.124.0 | 2026-12 | |
| FastAPI | 0.168.3 | 2026-12-17 | requires Python >= 3.11; depends on `opentelemetry-api` |
| Pydantic / pydantic-settings | 2.14.4 / 2.16.4 | | |
| SQLAlchemy | 2.1.10 | 2026-12-04 | |
| psycopg | 3.3.10 | 2026-12-08 | classifiers 3.10 to 3.15 |
| asyncpg | 0.32.0 | 2026-10-06 | classifiers up to 3.14 |
| Alembic | 1.20.1 | 2026-10-22 | |
| LangGraph | 1.3.5 | 2026-12-18 | requires >= 3.11; classifiers 3.11 to 3.13; CI matrix 3.11 to 3.14 |
| langgraph-checkpoint-postgres | 3.3.0 | 2026-12-10 | depends on `psycopg>=3.2.0`, `psycopg-pool>=3.2.0` |
| import-linter | 2.18 | 2026-12-17 | |

- **Verified** - Python version compatibility: LangGraph declares support for 3.11 to 3.13 in its classifiers and tests 3.14 in CI, but excludes `langgraph-cli` from its own dev dependencies on 3.14 (`python_version < '3.14'`). psycopg, Pydantic, SQLAlchemy and FastAPI list 3.14 and 3.15. Nothing declares a 3.15 problem, but LangGraph does not test it.
- **Verified** - The LangGraph Postgres checkpointer depends on psycopg 3 and psycopg-pool; it does not use asyncpg. Its connection is opened with `autocommit=True, prepare_threshold=0, row_factory=dict_row`.
- **Verified** - The checkpointer owns its own DDL: a `MIGRATIONS` list creating `checkpoint_migrations`, `checkpoints`, `checkpoint_blobs`, `checkpoint_writes` and `CREATE INDEX CONCURRENTLY` statements, applied by `setup()`. Those tables have no `tenant_id` column and no row-level security. This collides with three platform contracts: schema is owned by `platform-db` (Flyway), services connect as a role without DDL rights, every table carries `tenant_id` with forced RLS.
- **Verified** - uv official Docker guidance: copy the binary from a pinned image (`COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/`, digest pin "considered best practice" for reproducible builds); first layer `uv sync --frozen --no-install-project` with only `uv.lock`/`pyproject.toml` mounted, then copy source and `uv sync --locked`; `UV_COMPILE_BYTECODE=1`, `UV_LINK_MODE=copy`, cache mount on `/root/.cache/uv`; multi-stage with `uv sync --locked --no-editable` and copy only `/app/.venv` into the final stage; `.venv` in `.dockerignore`. Note the guide says `--locked` for the final sync and `--frozen` only for the layer where `pyproject.toml` is not yet complete. The guide does not cover a non-root user; add it ourselves.
- **Verified** - uv workspaces: one lockfile, one `requires-python` (the intersection), editable inter-member dependencies, and "uv can't ensure that packages don't import dependencies declared by another workspace member". Workspaces give packaging separation, not import isolation.
- Alembic in the service vs Flyway owned by `platform-db` (analysis, no single source):
  - Alembic in service: migrations version with the code and can autogenerate from SQLAlchemy models; one pull request per change. Costs: a second migration tool and history table in one database, the service needs a DDL-capable role at release time, and it breaks the platform ownership rule.
  - Flyway in `platform-db`: one owner for schema, roles, grants and RLS; the service keeps least privilege; consistent with every other service. Costs: every schema change is a two-repository change merged in order (`platform-db` first), no autogenerate, and the ORM models can drift from the schema unless a test checks them.

### Q5. Observability

- **Verified** - OpenTelemetry Python: `opentelemetry-sdk` / `-api` **1.46.2** (2026-12-17). Signal status on opentelemetry.io: Traces **Stable**, Metrics **Stable**, Logs **Development**. Python 3.10+.
- **Verified** - Instrumentation packages are still beta-versioned: `opentelemetry-instrumentation-fastapi`, `-httpx`, `-psycopg`, `-sqlalchemy` all **0.67b2**; `opentelemetry-semantic-conventions` **0.67b2**.
- **Verified** - `opentelemetry-bootstrap` "can be difficult" with uv (the docs have a troubleshooting section). Prefer explicit instrumentation packages in `pyproject.toml` and programmatic setup.
- **Verified** - GenAI semantic conventions have moved out of the main semantic-conventions site into their own repository, `open-telemetry/semantic-conventions-genai`; the old pages read "moved and is no longer maintained in this repository". Neither location showed a "Stable" label, and the schema asset is named `manifest-dev.yaml`.
- **Unverified** - The exact status word. My reading is "still Development, not stable"; do not build dashboards that assume `gen_ai.*` attribute names are frozen.
- **Verified** - Langfuse Python SDK **5.3.0** is OpenTelemetry-based (depends on `opentelemetry-sdk>=1.45`, `opentelemetry-exporter-otlp-proto-http`). Langfuse documents two ways to coexist with an existing setup: (A) add `LangfuseSpanProcessor` to the shared global `TracerProvider`; (B) give Langfuse an isolated provider, `Langfuse(tracer_provider=TracerProvider())`, not registered globally.
- **Verified** - Since Python SDK v4 the default export filter keeps only Langfuse SDK spans, spans with `gen_ai.*` attributes and known LLM scopes, and drops HTTP, database and framework spans. `should_export_span` replaces that default (compose with `is_default_export_span` to extend it). `blocked_instrumentation_scopes` was removed in SDK v5.
- **Verified** - Documented caveats: isolated providers still share OTel context, so a Langfuse span can have a parent from the other provider and appear orphaned; filtering out a parent makes its children top-level traces; every exported span is a billable observation on Langfuse Cloud.
- **Verified** - FastAPI itself now depends on `opentelemetry-api>=1.44.0`.
- **Verified** - Prometheus libraries: `prometheus-client` 0.27.0, `prometheus-fastapi-instrumentator` 8.1.1 (both released Dec 2026). Backends: Prometheus v3.17.0, Tempo v3.1.2, Loki v3.7.11, Grafana Alloy v1.23.0, OpenTelemetry Collector v0.167.0.
- **Verified** - structlog latest is **26.1.0** (2026-06-06).
- **Verified** - Docker logging: with the default `json-file` driver "no log-rotation is performed"; "the `local` logging driver is recommended as it performs log-rotation by default". Options are set in `daemon.json` (`log-driver`, `log-opts` as strings) or per container, and apply only to newly created containers.
- **Unverified** - default sizes of the `local` driver (from memory: 20 MB x 5 files, compressed).

### Q6. Compose practice

- **Verified** - Docker Compose latest is **v5.8.1** (2026-11-27).
- **Verified** - `include:` loads each included file "as an individual Compose application model, with its own project directory", so relative paths resolve next to the included file; it errors on conflicting resource names; a global `compose.override.yaml` can still override the merged model. This is the right tool for vendor stacks shipped as their own Compose files.
- **Verified** - `depends_on` conditions: `service_healthy` (needs a `healthcheck`), `service_completed_successfully` (the dependency must run to successful completion - the one-shot migration pattern), and `restart: true`.
- **Verified** - `docker compose up --wait` waits "for services to be running|healthy"; `--wait-timeout` bounds it; `--no-deps`, `--pull`, `--remove-orphans` exist as described.
- **Unverified in detail** (pages reachable, not re-read): profiles, Compose secrets, `deploy.resources.limits`.
- **Verified** - Windows: Docker's WSL guidance is to keep bind-mounted files in the Linux filesystem, not under `/mnt/c`, both for performance and because file-change events only reach containers from the Linux side. CPU and memory limits for Docker Desktop on WSL2 are set in `.wslconfig`.
- **Verified** - Elasticsearch: Elastic now recommends `vm.max_map_count` **1048576** or higher (9.0 to 9.5 packages set 262144), set "on the host, not in the container". RAGFlow's README still says at least 262144. On Windows the "host" is the WSL2 VM.
- **Unverified** - the persistent way to set it for Docker Desktop on WSL2 (from memory: `kernelCommandLine = "sysctl.vm.max_map_count=1048576"` under `[wsl2]` in `.wslconfig`, or `wsl -d docker-desktop sysctl -w ...` after each restart).
- **Unverified** - WSL2's default memory cap (from memory: 50 % of host RAM).
- **Verified** - `just` latest is **1.59.0** (2026-10-15), a single binary that runs on Windows.
- **Verified** - Langfuse self-hosted is now **v4** (server v4.101.0, 2026-12-17), not v3. Its Compose file has seven services: `langfuse-web`, `langfuse-worker`, `langfuse-ai-gateway`, ClickHouse 26.3, MinIO (Chainguard image), Redis 7, Postgres 17. Vendor minimum: 4 cores, 16 GiB RAM, 100 GiB disk. The vendor says the Compose setup "has no high availability, scaling or backup" and points production users to Kubernetes.
- **Unverified** - what the Langfuse AI Gateway does and whether it overlaps LiteLLM. It must be checked before adding LiteLLM as a third stack.
- **Verified** - RAGFlow latest is **v1.1.0** (2026-12-07). Vendor starting point: 4 cores, 16 GB RAM, 50 GB disk, Docker >= 24.0.0, Compose >= v2.26.1. Default `DOC_ENGINE` is `elasticsearch` (8.19.4); alternatives in the Compose file include Infinity, OpenSearch and others. `MEM_LIMIT=8073741824` (about 7.5 GiB) for the document engine. The base stack also runs MySQL 8.0.40, a MinIO-compatible store (`pgsty/silo`), **Kvrocks 2.16.0** (Redis protocol) and **its own NATS 2.14.2**.
- **Verified** - LiteLLM latest is **1.114.2** (2026-12-19; it releases almost daily). Vendor sizing: "1 vCPU and 4Gi of memory per worker". Postgres is needed for keys, teams and spend logs; Redis only with more than one proxy instance. `DISABLE_SCHEMA_UPDATE` exists so migrations can run separately.

### Q7. Background execution

- **Verified** - LangGraph durability modes are `"exit"`, `"async"` and `"sync"`, passed per run. `"exit"` saves only when the run ends; `"async"` writes checkpoints in the background with "a small risk" of losing one on a crash; `"sync"` writes each checkpoint before the next step. Default per the Python reference is `"async"` (taken from a search result summary, not read on the page itself).
- **Unverified** - resuming a run by invoking with the same `thread_id` and `None` input: the documentation page did not return this text today. It is the documented mechanism as I know it.
- **Verified (by absence)** - nothing in the open-source LangGraph documentation read today resumes a run automatically after a process crash; the docs attribute managed persistence and run handling to the Agent Server. A recovery sweep is ours to write.
- **Verified** - procrastinate **3.12.0** (2026-11-19; repository pushed 2026-11-30; Python 3.11+, PostgreSQL 13+; depends on `psycopg[pool]`; async recommended; retries, periodic tasks, locks, cancellation, "retry stalled jobs"). Runs its own schema migrations.
- **Verified** - pgqueuer **2.3.1** (2026-12-04; repository pushed 2026-12-12; Python 3.11+, PostgreSQL 14+; LISTEN/NOTIFY wake-up with polling fallback, `FOR UPDATE SKIP LOCKED`, transactional enqueue; drivers asyncpg and psycopg). Stalled-job recovery not stated on the page read.
- **Verified** (PostgreSQL 19 docs) - `NOTIFY`: payload "must be shorter than 8000 bytes"; delivered only on commit and in commit order; identical payloads in one transaction are folded; the queue is 8 GB and a session that listens and then sits in a long transaction blocks cleanup. Delivery is only to sessions currently listening, so a notification is a wake-up hint, not a durable message.
- **Verified** - NATS server latest is v2.15.4; Valkey 9.2.2. The platform already runs NATS JetStream in `platform-infra`.

### Q8. Backups, VPS, load testing

- **Verified** - pgBackRest: the repository was announced as archived on 27 April 2026 after the maintainer lost sponsorship; a sponsor coalition (AWS, Supabase, pgEdge, Tiger Data, Percona and others) funded it again; **2.60.1** was released 2026-11-16. Usable, with a recent bus-factor scare.
- **Verified** - Langfuse backup guide: Postgres is "critical" (`pg_dump` or snapshots); ClickHouse holds traces, observations and scores (native `BACKUP`/`RESTORE` to S3, or stop the container and archive the volume); blob storage by `mc mirror` or replication. The guide does not explain how to make the three consistent with each other, nor restore order. Redis is not covered.
- **Verified** - RAGFlow ships `docker/migration.sh backup|restore`, which archives the MySQL, MinIO, Redis and Elasticsearch volumes with the stack stopped. The docs state it "is not a complete backup method" for the current (Go) deployment because it omits Kvrocks and optional volumes.
- **Verified** - Docker and ufw: "Packets are routed before the firewall rules can be applied, effectively ignoring your firewall configuration" for published ports. The nftables backend is marked experimental. `chaifeng/ufw-docker` is the usual community workaround (last push 2026-05-12).
- **Unverified in detail** - CIS Docker Benchmark (page reachable; the benchmark PDF is behind a registration form and was not downloaded). SSH hardening and `unattended-upgrades` are from general knowledge, no source fetched.
- **Verified** - k6 latest is **v2.4.0** (2026-11-12). There is no built-in SSE client. `xk6-sse` (phymbert, v0.2.0, pushed 2026-12-12) is in the official extension catalogue at **Community** tier; it supports POST with a body and custom headers, and is imported as `k6/x/sse` without a custom build. Reported limitation (Grafana forum, not the README): it blocks the event loop while a connection is open. A fork, `vladislav-chentsov/xk6-sse`, was flagged in a supply-chain compromise report; use only the catalogued one.
- **Verified** - Locust latest is **2.48.0** (2026-12-02), Python, so an SSE client is plain `httpx`/`requests` streaming code.

---

## (b) Design implications

**Q1 - Use Hoffman's 15 factors as a named checklist, plus a separate "project extensions" list.** Write "Hoffman's 15 factors (2016 book, not a standard)" once in the architecture document, use the table above as the acceptance checklist, and keep security/secrets, resilience, and release management in a second list that is explicitly ours. Do not claim "15-factor compliant" externally.

**Q2 - Traefik. Do not introduce Caddy.** The platform already runs Traefik v3 and forbids a second gateway; Traefik has rate limiting and Docker labels built in, while Caddy needs two third-party modules and a self-built image for the same. Required settings for the stream route: no `Buffering` middleware, no `Compress` middleware on `text/event-stream` (**Unverified** whether Traefik's compress excludes it by default; exclude it explicitly), leave `writeTimeout` at 0, apply `RateLimit` to the run-creation route rather than to the stream route. This service adds labels or a route file; it does not ship a proxy.

**Q3 - SSE, served by FastAPI's built-in `EventSourceResponse`. No WebSocket, no `sse-starlette`.**

- Two endpoints: `POST /runs` creates the run and returns its id; `GET /runs/{id}/events` streams. The stream is a pure read of stored events, so it is resumable, cacheable in nothing, and replayable.
- Every event has a monotonically increasing per-run sequence number as its SSE `id`. On reconnect the server replays everything after `Last-Event-ID` (or `?after=`), then follows live.
- Client: native `EventSource` works because auth is a BFF session cookie. If the console is ever served without the BFF, switch to `fetch()` + `ReadableStream` with an `Authorization` header and re-implement reconnect by hand; the server does not change.
- Keep the 15 s keep-alive (built in). Serve over HTTP/2 at Traefik so the per-origin connection limit is not a concern.
- A client disconnect cancels the stream generator only. It must not cancel the run. Cancellation is an explicit `POST /runs/{id}/cancel`.
- Open item for `platform-bff`: confirm it proxies `text/event-stream` without buffering and without a response timeout.

**Q4 - Toolchain.**

- **Python 3.14.** It is in bugfix support, LangGraph tests it in CI, and every driver lists it. 3.13 is already security-only; 3.15 is not tested by LangGraph. Re-check when LangGraph adds the 3.14 classifier.
- **uv** with a committed `uv.lock`; Dockerfile exactly as the official guide (pinned uv image, `--frozen --no-install-project` layer, then `--locked --no-editable`, multi-stage, plus a non-root user).
- **Ruff** for lint and format, including the `S` (Bandit) rules; skip standalone Bandit.
- **Type checker: mypy 2.x in CI.** Pyright has had no release since September; treat that as a risk until explained. ty is worth a spike, not a commitment.
- **pytest + pytest-asyncio + testcontainers** against real Postgres. **pip-audit** on the lockfile and **Trivy** on the image in CI. Semgrep is optional; add it when there is a rule we actually want.
- **One Postgres driver: psycopg 3.** The checkpointer requires it; use SQLAlchemy 2.1 async on `postgresql+psycopg` (or plain psycopg) for our own tables. Do not add asyncpg.
- **Schema: Flyway in `platform-db`, no Alembic in the service.** The platform rule decides it. Consequences to design for: (1) the checkpointer's tables must be created by a Flyway migration that copies the library's DDL for the pinned version, and the service must never call `setup()`; upgrading `langgraph-checkpoint-postgres` then becomes a two-repository change - read its `MIGRATIONS` list on every bump. (2) The checkpoint tables have no `tenant_id`; decide with the database owner between adding a `tenant_id` column with a default from `current_setting('app.tenant_id')` plus RLS, or a documented exception with tenant encoded in `thread_id` and access only through our own tenant-checked tables. This is the largest open architecture question in this file. (3) Add a CI test that boots Postgres, applies the Flyway migrations and checks the SQLAlchemy models against the result.
- **One package, with import-linter contracts. No uv workspace of small packages.** A workspace gives no import isolation (uv says so), still has one lockfile and one Python version, and adds a `pyproject.toml` per package. The property wanted - "domain does not import FastAPI, adapters do not import each other" - is exactly what import-linter enforces in one package, in CI, in a few lines. Split a package out only when something else needs to install it separately.

**Q5 - Observability.**

- One global `TracerProvider` for the application (FastAPI, httpx, psycopg instrumentation), exporting OTLP to one collector process. Use **Grafana Alloy or the OpenTelemetry Collector, not both**; either forwards to Tempo, Prometheus and Loki.
- **Langfuse on an isolated `TracerProvider`** (option B), default export filter left alone. Result: LLM spans go only to Langfuse, infrastructure spans go only to Tempo, nothing is duplicated and no prompt text leaks into the general tracing backend. Accept that Langfuse traces start at the agent run rather than at the HTTP request; put `run_id`, `tenant_id` and the application `trace_id` on the Langfuse trace so the two can be joined by id.
- **Metrics: OpenTelemetry metrics API, pushed over OTLP** to the collector, which exposes them to Prometheus. One SDK instead of two; no `/metrics` endpoint to protect. Use `prometheus-client` only if a library we depend on already exposes metrics that way.
- **Logs: structlog rendering JSON to stdout**, with a processor that adds `trace_id`/`span_id` from the current span and `run_id`/`tenant_id` from context variables. Do not use the OTel logs SDK (status: Development); let Alloy or the Docker Loki path collect stdout.
- Do not hard-code `gen_ai.*` attribute names into dashboards or alerts; the conventions are not stable.
- Docker: set `"log-driver": "local"` in `daemon.json` on the VPS, or `max-size`/`max-file` per service in Compose. Without one of them, disks fill.

**Q6 - Compose.**

- One root `compose.yaml` for this service with **profiles** `core`, `knowledge`, `observability` (and `full` as all three), and **`include:`** for vendor stacks kept as close to upstream as possible (Langfuse, RAGFlow), each in its own directory with its own `.env`.
- Shared infrastructure (Postgres, Traefik, NATS) stays in `platform-infra`; this service joins the external `platform-local` network and defines none of them.
- `healthcheck` on everything long-running; app `depends_on` the migration job with `service_completed_successfully` and on Postgres with `service_healthy`.
- Pin images as `tag@sha256:digest`. Set `mem_limit`/`cpus` on every vendor container; the JVM, ClickHouse and MySQL will otherwise take what they find.
- Secrets: Compose `secrets:` from files outside the repository on the VPS; plain `.env` locally.
- **Do not share Redis, MinIO, MySQL or Postgres between vendor stacks.** They pin different engines and versions (Langfuse: Redis 7, Postgres 17, ClickHouse; RAGFlow: Kvrocks, MySQL 8.0, its own NATS), each runs its own migrations, and a shared store couples their upgrades and their backups. The RAM saved is a few hundred MB. Two exceptions worth a decision by the platform owner, because the platform says "never a second Postgres": Langfuse's and LiteLLM's Postgres could be separate *databases* on the platform server, but both run their own migrations as a DDL-capable user, which contradicts "platform-db owns all schema". Recommended: treat vendor-internal databases as part of the vendor appliance and record that as an explicit exception.
- Check whether the Langfuse AI Gateway removes the need for LiteLLM before adding LiteLLM.
- Windows: `.gitattributes` with `*.sh text eol=lf`; keep bind mounts to a minimum (config files only, data in named volumes); raise `vm.max_map_count` in the WSL2 VM for Elasticsearch, or run RAGFlow with Infinity locally to avoid it; cap WSL2 memory deliberately in `.wslconfig`.
- Task runner: **one PowerShell script (`tasks.ps1`) that works in PowerShell 7 on both Windows and Linux**, or `just`. Not Make. The platform's operations are already documented as PowerShell; a second bash copy of every task is a second thing to keep right.

**Q7 - No worker process and no queue library in v1.** Runs execute as asyncio tasks in the API process, detached from the HTTP request that started them.

- State: LangGraph checkpointer in Postgres, `durability="sync"` for steps with side effects (or globally, until measured).
- Events: each emitted event is inserted into a `run_events(run_id, seq, type, payload)` table. The stream endpoint reads from that table. This is what makes a second instance possible: any instance can serve any run's stream.
- Wake-up: `NOTIFY run_events, '<run_id>:<seq>'` after insert; each instance holds one dedicated `LISTEN` connection and wakes local subscribers. Payload is an id only (8000-byte limit). Subscribers also poll every second or two, so a missed notification costs latency, not correctness.
- Ownership: a `runs` row carries `owner_instance` and `lease_expires_at`, renewed by heartbeat. On startup, and on a timer, each instance claims expired leases with `FOR UPDATE SKIP LOCKED` and resumes those runs from their last checkpoint. That is the recovery sweep, and it is also what makes deploys safe.
- Consequences to accept: token-level events become a database write each (batch them, e.g. flush every 50 to 100 ms); node side effects must be idempotent because a resumed step re-runs; the `LISTEN` connection cannot go through a transaction-pooling proxy.
- When to add more: a queue library (pgqueuer or procrastinate, both active, both psycopg-capable) when runs must be started without an HTTP request or need scheduling and retries policy; NATS JetStream instead of LISTEN/NOTIFY when another platform service needs to consume the events. Not Valkey streams: the platform's messaging choice is NATS.

**Q8 - Backups, deploy, hardening, load test.**

- **Application Postgres: nightly `pg_dump -Fc` plus a scripted restore test** into a scratch database, with off-host copy. Add pgBackRest (WAL archiving, point-in-time recovery) when losing up to a day of conversations stops being acceptable; that decision belongs to `platform-infra`, which owns the server.
- **Langfuse and RAGFlow: cold volume backups** - stop the stack, archive the named volumes, start it - on a schedule. It is the only method that is consistent across their stores, and both vendors document it. For RAGFlow, archive all volumes including Kvrocks, since `migration.sh` does not. Treat RAGFlow indexes as rebuildable from source documents, and say so in the runbook; treat Langfuse history as valuable but not critical.
- **Deploy:** build and push an image tagged with the commit; on the VPS set the tag in `.env`, `docker compose pull`, run the migration job, `docker compose up -d --wait`. Rollback is the previous tag plus the same command. This restarts the container: expect seconds of downtime and dropped streams, which the recovery sweep and `Last-Event-ID` absorb. True zero downtime needs two app replicas behind Traefik and a rolling restart; defer it.
- **Migrations are expand-then-contract**, and the previous image must run against the new schema, or rollback is not real. With Flyway in another repository this is a rule the pull-request template has to carry.
- **Host:** only Traefik publishes ports (80/443); every other `ports:` entry binds `127.0.0.1` or is removed. Do not rely on ufw to hide a published port - Docker bypasses it. Put the provider's network firewall in front as well. SSH keys only, no root login; `unattended-upgrades` for security patches; Docker `live-restore` and the `local` log driver; run CIS Docker Benchmark checks (docker-bench-security, **Unverified** currency) once before go-live.
- **Load test: k6 v2 with the catalogued `xk6-sse`** for stream concurrency and time-to-first-token; use a stub LLM so the test measures the platform, not the provider. If the event-loop limitation distorts results at the connection counts needed, fall back to Locust with an `httpx` streaming client.

---

## (c) Resource budget per Compose profile

Assumptions: one VPS, x86-64, SSD; one tenant-scale pilot (tens of concurrent conversations, thousands of documents, weeks of traces); LLM inference is remote (no local models, no GPU); RAGFlow on Elasticsearch with the vendor's 7.5 GiB limit; one LiteLLM worker; 30 % headroom included in "Provision". Rows marked *vendor* use a published figure; everything else is an **Estimate** and should be replaced by `docker stats` after the first week.

| Profile | Contents | Steady RAM (estimate) | Provision RAM | vCPU | Disk | Basis |
|---|---|---|---|---|---|---|
| **core** | app API (1 instance), Postgres, Traefik, static console | 1.5 to 2.5 GB | 4 GB | 2 | 20 GB | Estimate. Postgres and Traefik are actually provided by `platform-infra`. |
| **knowledge** | core + RAGFlow (server, Elasticsearch, MySQL, MinIO-compatible store, Kvrocks, NATS) | 10 to 13 GB | 16 GB | 4 | 50 GB + document volume | *vendor*: RAGFlow 4 cores / 16 GB / 50 GB; document engine limit 7.5 GiB |
| **observability** | core + Langfuse v4 (web, worker, AI gateway, ClickHouse, Postgres, Redis, MinIO) + Alloy or Collector, Prometheus, Tempo, Loki, Grafana + LiteLLM (1 worker) | 9 to 13 GB | 16 GB | 4 | 100 GB | *vendor*: Langfuse 4 cores / 16 GiB / 100 GiB as a standalone VM; LiteLLM 1 vCPU / 4 Gi per worker. Grafana stack about 2 to 3 GB (estimate). |
| **full** | everything | 20 to 27 GB | **32 GB** | **8** | **200 GB** | Sum, not vendor-published. The two vendor minimums alone add to 32 GB. |

Breakdown used for the estimates (GB RAM): app 0.5 to 1; Postgres 1; Traefik 0.1; RAGFlow server 2 to 4; Elasticsearch up to 7.5 (limit); MySQL 0.5 to 1; object store 0.3; Kvrocks 0.2; NATS 0.1; Langfuse web 0.7, worker 1, gateway 0.3; ClickHouse 2 to 4; Langfuse Postgres 0.5; Redis 0.2; MinIO 0.3; LiteLLM 0.5 to 1 idle (vendor says plan 4); Prometheus 0.5 to 1; Tempo 0.5; Loki 0.5; Grafana 0.2; Alloy 0.2.

Consequences:

- A 16 GB VPS runs `core` plus one of the two heavy stacks, not both. `full` needs a 32 GB / 8 vCPU machine, or Langfuse on its hosted service.
- On a Windows 11 developer machine, WSL2 gets only part of host RAM by default; `full` realistically needs a 64 GB host, or developers run `core` and point at a shared Langfuse/RAGFlow.
- Disk grows in three places: ClickHouse (traces), Elasticsearch (indexes), and Docker logs if rotation is not configured.

---

## (d) Source register

All sources checked 2026-12-19.

| URL | Source type | What it establishes | Why it applies | Limitations / uncertainty |
|---|---|---|---|---|
| https://12factor.net/ | Primary (methodology site) | The twelve factors and their names; "Last updated 2017" | Baseline for Q1 | Does not describe its own open-source status on the home page |
| https://12factor.net/blog | Primary | Posts from 12 Nov 2024 to 03 Apr 2025; open-sourcing; no revised factors | Current status of the modernisation | Silence after April 2025 is evidence of slow progress, not of abandonment |
| https://12factor.net/blog/open-source-announcement | Primary | Open-sourced 12 Nov 2024 | Q1 | Seen via search result, not fetched separately |
| https://api.github.com/repos/twelve-factor/twelve-factor , https://api.github.com/repos/heroku/12factor | Primary (GitHub API) | Last push dates, not archived | Activity signal | Which repository is canonical was not confirmed |
| https://www.vmware.com/docs/ebook-beyond-the-12-factor-app | Primary (the book, vendor-hosted copy) | Hoffman's 15 chapter titles in order | Defines "15 factors" | No publication date or publisher on the copy |
| https://www.oreilly.com/library/view/beyond-the-twelve-factor/9781492042631/ | Primary (publisher) | Intended source for publisher and year | Q1 | **Fetch failed: HTTP 403.** Year 2016 unverified |
| https://developer.ibm.com/articles/15-factor-applications/ | Secondary (vendor article) | "15-factor" is repeated by vendors as Hoffman's revision | Shows it is a convention, not a standard | Search result only |
| https://api.github.com/repos/traefik/traefik/releases/latest (and the same endpoint for caddy, uv, k6, trivy, grype, langfuse, ragflow, litellm, alloy, collector, just, pgbackrest, compose, prometheus, tempo, loki, nats-server, valkey) | Primary (GitHub API) | Latest release tags and dates | Versions in Q2 to Q8 | "Latest" may be a patch release of a non-default line; snapshot only |
| https://pypi.org/pypi/&lt;package&gt;/json (fastapi, starlette, uvicorn, pydantic, pydantic-settings, langgraph, langgraph-checkpoint-postgres, psycopg, asyncpg, sqlalchemy, alembic, sse-starlette, ruff, pyright, mypy, ty, pytest, pytest-asyncio, testcontainers, pip-audit, bandit, semgrep, opentelemetry-*, structlog, prometheus-client, prometheus-fastapi-instrumentator, langfuse, litellm, procrastinate, pgqueuer, import-linter, locust, uv) | Primary (registry API) | Versions, release dates, `requires_python`, classifiers, dependencies | Q4, Q5, Q7 | Classifiers lag real support; dependencies are for the latest version only |
| https://doc.traefik.io/traefik/reference/routing-configuration/http/middlewares/ratelimit/ | Primary (v3.8 docs) | Built-in rate limit, options, Redis for distributed | Q2 | - |
| https://doc.traefik.io/traefik/reference/routing-configuration/http/middlewares/buffering/ | Primary | Buffering is opt-in and conflicts with SSE | Q2, Q3 | - |
| https://doc.traefik.io/traefik/reference/routing-configuration/http/load-balancing/service/ | Primary | `flushInterval` 100 ms, ignored for streaming responses | Q2, Q3 | Does not name `text/event-stream` |
| https://doc.traefik.io/traefik/reference/install-configuration/entrypoints/ | Primary | Timeouts 60 s / 0 / 180 s | SSE lifetime | - |
| https://doc.traefik.io/traefik/reference/install-configuration/observability/metrics/ | Primary | Metrics backends | Q2, Q5 | - |
| https://doc.traefik.io/traefik/reference/routing-configuration/http/middlewares/forwardauth/ ; .../install-configuration/providers/docker/ ; .../tls/certificate-resolvers/acme/ ; .../observability/logs-and-accesslogs/ | Primary | Existence of ForwardAuth, Docker provider, ACME, access logs | Q2 feature parity | HTTP 200 confirmed; **content not re-read** |
| https://caddyserver.com/docs/caddyfile/directives/reverse_proxy | Primary | Partial buffering by default; immediate flush for `text/event-stream`; timeouts | Q2, Q3 | - |
| https://github.com/mholt/caddy-ratelimit | Primary (module repository) | Rate limiting needs xcaddy build; not an official Caddy repository | Q2 | "Not built in" is inferred from the need for a module |
| https://github.com/lucaslorentz/caddy-docker-proxy | Primary (GitHub API metadata) | Docker-label routing for Caddy is third-party; v2.13.1 | Q2 | README not read |
| https://caddyserver.com/docs/automatic-https ; /docs/caddyfile/directives/forward_auth ; /docs/metrics ; /docs/caddyfile/directives/log | Primary | Existence of the features | Q2 | HTTP 200 confirmed; **content not re-read** |
| https://html.spec.whatwg.org/multipage/server-sent-events.html | Primary (specification) | EventSource API limits, `Last-Event-ID`, `retry`, comment keep-alive, connection-limit warning | Q3 | Gives no numeric connection limit |
| https://developer.mozilla.org/en-US/docs/Web/API/EventSource | Secondary (reference) | Intended source for "6 per origin on HTTP/1.1" | Q3 | Page reachable; **sentence not extracted** |
| https://fastapi.tiangolo.com/tutorial/server-sent-events/ ; https://fastapi.tiangolo.com/reference/sse/ | Primary | Native SSE since 0.135.0, 15 s ping, headers, POST, `Last-Event-ID` | Removes the need for `sse-starlette` | Does not document disconnect handling |
| https://github.com/sysid/sse-starlette | Primary | Features, proxy pitfalls, maintenance | Q3 alternative | - |
| https://raw.githubusercontent.com/Kludex/starlette/main/starlette/responses.py ; https://github.com/Kludex/starlette/blob/main/docs/requests.md | Primary (source) | `StreamingResponse` cancels on `http.disconnect`; `request.is_disconnected()` | Q3 cancellation | Read by pattern match on `main`, not the pinned release. starlette.io did not respond |
| https://www.python.org/downloads/ | Primary | Release series status and latest versions | Q4 Python choice | - |
| https://raw.githubusercontent.com/langchain-ai/langgraph/main/libs/langgraph/pyproject.toml ; .../.github/workflows/_test.yml | Primary (source) | LangGraph classifiers 3.11 to 3.13; CI matrix includes 3.14 | Q4 Python choice | `main` branch, may differ from 1.3.5 |
| https://raw.githubusercontent.com/langchain-ai/langgraph/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/base.py ; .../aio.py | Primary (source) | Checkpointer DDL, `setup()`, connection options | Flyway ownership and tenancy conflict | `main` branch; re-read at the pinned version |
| https://docs.astral.sh/uv/guides/integration/docker/ | Primary | Official Docker pattern for uv | Q4 image build | No non-root guidance |
| https://docs.astral.sh/uv/concepts/projects/workspaces/ | Primary | Workspace properties and limits | Monorepo question | - |
| https://import-linter.readthedocs.io/en/stable/ | Primary | Tool exists and is current | Module boundaries | HTTP 200 only; content not re-read |
| https://opentelemetry.io/docs/languages/python/ | Primary | Traces Stable, Metrics Stable, Logs Development | Q5 | - |
| https://opentelemetry.io/docs/zero-code/python/ | Primary | Distro, bootstrap, uv caveat | Q5 | - |
| https://opentelemetry.io/docs/specs/semconv/gen-ai/ ; https://github.com/open-telemetry/semantic-conventions-genai | Primary | GenAI conventions moved to their own repository; no "Stable" label seen | Q5 | **Exact stability status not stated on either page** |
| https://langfuse.com/faq/all/existing-otel-setup ; https://langfuse.com/faq/all/unwanted-http-database-spans | Primary (vendor) | Shared vs isolated provider, default filter, caveats | Q5 coexistence | Vendor guidance; behaviour not tested here |
| https://docs.docker.com/engine/logging/configure/ | Primary | `json-file` does not rotate; `local` recommended | Q5, Q8 | Default `local` sizes not on this page |
| https://docs.docker.com/compose/how-tos/multiple-compose-files/include/ | Primary | `include` semantics | Q6 | No minimum version stated |
| https://docs.docker.com/compose/how-tos/startup-order/ | Primary | `depends_on` conditions | Q6 | - |
| https://docs.docker.com/reference/cli/docker/compose/up/ | Primary | `--wait` and related flags | Q6, Q8 deploy | - |
| https://docs.docker.com/compose/how-tos/profiles/ ; /compose/how-tos/use-secrets/ ; /reference/compose-file/deploy/ | Primary | Profiles, secrets, resource limits | Q6 | HTTP 200 only; **content not re-read** |
| https://docs.docker.com/desktop/features/wsl/best-practices/ | Primary | Bind mounts in the Linux filesystem; `.wslconfig` | Windows pitfalls | No numbers |
| https://www.elastic.co/docs/deploy-manage/deploy/self-managed/vm-max-map-count | Primary | 1048576 recommended, set on host | RAGFlow on Elasticsearch | No Docker Desktop/WSL2 instructions |
| https://langfuse.com/self-hosting/deployment/docker-compose ; https://raw.githubusercontent.com/langfuse/langfuse/main/docker-compose.yml | Primary (vendor) | v4, seven services, 4 cores / 16 GiB / 100 GiB, no HA or backup | Q6 budget | Minimum is for Langfuse alone on a VM |
| https://github.com/infiniflow/ragflow ; https://raw.githubusercontent.com/infiniflow/ragflow/main/docker/.env ; .../docker/docker-compose-base.yml | Primary (vendor) | v1.1.0, 4 cores / 16 GB / 50 GB, default Elasticsearch, 7.5 GiB limit, MySQL, Kvrocks, NATS | Q6 budget, sharing question | README and tag disagree (1.0.0 vs v1.1.0); `main` branch files |
| https://docs.litellm.ai/docs/proxy/prod | Primary (vendor) | 1 vCPU / 4 Gi per worker; Postgres and Redis roles | Q6 budget | Sizing is a load-test starting point |
| https://reference.langchain.com/python/langgraph/types/Durability ; https://docs.langchain.com/oss/python/langgraph/durable-execution | Primary | Durability modes | Q7 | Modes read via search summary; **the docs page returned persistence overview text, resume-with-None not confirmed** |
| https://procrastinate.readthedocs.io/en/stable/ | Primary | Features, requirements | Q7 option | - |
| https://github.com/janbjorge/pgqueuer | Primary | Features, drivers, LISTEN/NOTIFY + SKIP LOCKED | Q7 option | Stalled-job handling not stated |
| https://www.postgresql.org/docs/current/sql-notify.html | Primary (PostgreSQL 19) | Payload limit, commit semantics, queue | Q7 fan-out | "Lost without a listener" is implied, not stated |
| https://docs.nats.io/nats-concepts/jetstream | Primary | JetStream exists as the durable option | Q7 alternative | HTTP 200 only; content not re-read |
| https://pgbackrest.org/news.html ; https://www.percona.com/blog/ensuring-postgresql-backup-continuity-a-pgbackrest-update/ | Primary / vendor blog | Archive announcement April 2026, sponsor revival, 2.60.1 | Q8 backup tool choice | Read via search summary |
| https://www.postgresql.org/docs/current/app-pgdump.html | Primary | `pg_dump` reference | Q8 | HTTP 200 only |
| https://langfuse.com/self-hosting/configuration/backups | Primary (vendor) | Per-store backup methods; no cross-store consistency guidance | Q8 | Kubernetes-oriented examples |
| https://ragflow.io/docs/guides/migration/migrate_from_docker_compose ; https://ragflow.io/docs/migration | Primary (vendor) | `migration.sh`; incomplete for the current deployment | Q8 | Read via search summary; https://ragflow.io/docs/dev/migration returned 404 |
| https://docs.docker.com/engine/network/packet-filtering-firewalls/ | Primary | Published ports bypass ufw; nftables experimental | Q8 hardening | `DOCKER-USER` chain not described on the page read |
| https://github.com/chaifeng/ufw-docker | Community | Common workaround | Q8 | Metadata only; not reviewed |
| https://www.cisecurity.org/benchmark/docker | Primary (benchmark landing page) | The benchmark exists | Q8 checklist | PDF behind registration; **not read** |
| https://grafana.com/docs/k6/latest/extensions/explore/ ; https://github.com/phymbert/xk6-sse | Primary | No native SSE; `xk6-sse` Community tier; POST and headers supported | Q8 load test | Event-loop limitation from a forum thread, not the README |
| https://grafana.com/blog/k6-2-0-release/ | Primary (vendor blog) | k6 2.0 automatic extension resolution | Q8 | Search result only |

### Not verified - carry forward as open questions

1. Publication year and publisher of Hoffman's book (O'Reilly page returned 403).
2. Exact stability label of the OpenTelemetry GenAI semantic conventions after their move to a separate repository.
3. The "6 connections per origin on HTTP/1.1" figure (MDN sentence not extracted).
4. LangGraph "resume with the same `thread_id` and `None` input" wording, and the default durability mode, on the official page.
5. Whether Traefik's `Compress` middleware skips `text/event-stream` by default.
6. Whether `platform-bff` streams SSE without buffering or timeout.
7. What the Langfuse v4 AI Gateway covers, and whether it replaces LiteLLM.
8. Why Pyright has had no release since 2026-09-10.
9. WSL2 default memory cap and the persistent `vm.max_map_count` setting under Docker Desktop.
10. Default sizes of Docker's `local` log driver; currency of docker-bench-security; CIS benchmark contents.
11. All RAM figures not marked *vendor*.

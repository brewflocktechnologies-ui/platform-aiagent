# Research report (Phase 0)

Consolidates the five findings files in `docs/research/findings/` and links them to the ADRs in `docs/adr/`. It adds no fact of its own. Where this report and a findings file differ, the findings file is right.

## 1. Method and limits

- Date checked for every source: **2026-12-19**.
- Five researchers worked in parallel, one findings file each: 01 agent runtime and MCP, 02 RAGFlow, 03 Langfuse, LiteLLM and cost, 04 security and reliability, 05 platform and operations.
- Primary sources were preferred: package registries, source code, specifications, vendor documentation, advisories. Vendor blogs and secondary summaries are marked as such in each register.
- Many pages were read through a fetch tool that summarises. Exact wording, defaults and parameter names must be re-read on the page before they are quoted or pinned. File 01 separates "verified raw" from "verified summarised"; this report keeps that split.
- Long pages were often read in part (first 100k characters, or with middle parts missing). Several repository files were read on `main`, not on the release tag.
- Nothing was run. No finding is a test result.
- Versions move weekly. `langgraph` had four patch releases in eleven days; LiteLLM had 25 uploads in ten days. Every version here is a snapshot, not a pin.
- Status marks used below: verified, unverified, inferred (file 03 `[I]`), third-party (file 02 `[3P]`), estimate (file 05), judgement (the researcher's design reasoning, not a sourced fact).

## 2. Findings by topic

### A. Agent architecture

- OpenAI's guide says to maximise a single agent first and to split only for complex branching logic or overlapping tools. (01, verified raw)
- Anthropic reports agents use about 4x the tokens of chat and multi-agent about 15x. (01, verified summarised)
- `langgraph.prebuilt.create_react_agent` is deprecated; the replacement is `langchain.agents.create_agent` with middleware. Custom `StateGraph`, checkpointers, `interrupt()` and `Command` are unchanged in v1. (01, verified summarised)
- The default recursion limit in `langgraph` 1.3.5 is 10007, and `create_agent` sets 9,999 steps. The framework default is not a loop or cost guard. (01, verified raw for 10007; verified summarised for 9,999)
- `langchain` 1.7.0 pins `langgraph>=1.3.2,<1.4.0`. `stream_events` v3, introduced in May 2026, was deprecated on 15 Dec 2026. (01, verified raw for the pin; verified summarised for the deprecation)
- Anthropic's Managed Agents post describes session (append-only log), harness (stateless loop) and sandbox, with credentials kept away from model-run code. It describes a hosted product, not a requirement to run sandboxes. (01, verified summarised)
- The MCP specification in force is `2026-07-28`: stateless, stdio and Streamable HTTP transports, HTTP+SSE deprecated, tool annotations are untrusted hints. (01, verified raw; 04, verified)
- `langchain-mcp-adapters` is archived and capped at `mcp<2`. Its successor `langchain.mcp` is beta. The `mcp` SDK is at 2.4.0. (01, verified raw)
- LangMem 0.0.30 was last released 2025-10-27. Whether `PostgresStore` semantic search needs pgvector or supports TTL was not established. (01, verified raw for the release; unverified for pgvector and TTL)
- A uv workspace gives packaging separation, not import isolation. (05, verified)

Decisions: ADR-0001, ADR-0003, ADR-0009, ADR-0010, ADR-0015.

### B. Reliability

- A checkpoint is written per super-step. Durability modes are `exit`, `async`, `sync`; the default is `async`, which can lose the latest checkpoint on a crash. (01, verified raw for the default; 05, verified via search summary; 04, unverified)
- A node runs at least once. On resume after `interrupt()` the node restarts from its beginning; multiple interrupts in one node are matched by index. (01, verified summarised; 04, verified)
- Open-source LangGraph does not resume a crashed run by itself. A recovery sweep is ours to write. (05, verified by absence)
- An MCP call that timed out may still have run on the server. (01, verified summarised)
- The checkpointer has `adelete_thread` and `aprune` but no TTL. Every super-step stores the full value of each changed channel. (01, verified raw)
- The IETF `Idempotency-Key` header is still an Internet-Draft (-09, 2026-11-21), not an RFC. (04, verified)
- FastAPI has built-in SSE since 0.135.0 with a 15 s keep-alive and `Last-Event-ID` support. Traefik does not buffer unless the `Buffering` middleware is attached, and `writeTimeout` defaults to 0. (05, verified)
- PostgreSQL `NOTIFY` payloads must be under 8000 bytes and reach only sessions listening at that moment. It is a wake-up hint, not a durable message. (05, verified)
- Library status: `tenacity` 9.2.1 alive; `aiobreaker` dead since 2021; `purgatory` 3.0.2 alive; `slowapi` low activity with an in-memory default store. (04, verified for versions and dates; unverified for purgatory's and pybreaker's async feature detail)
- `procrastinate` 3.12.0 and `pgqueuer` 2.3.1 are active Postgres queue libraries. (05, verified)

Decisions: ADR-0005, ADR-0006, ADR-0007, ADR-0011, ADR-0019.

### C. Safety

- Two OWASP lists apply: "OWASP GenAI LLM Top 10 2026" (published 2026-08-04 per its README) and "OWASP Top 10 for Agentic Applications for 2026" (2025-12-09). (04, verified; full PDFs not read)
- "The Attacker Moves Second" (arXiv 2510.09023) reports 12 defences bypassed, most above 90% attack success under adaptive attack. (04, verified via search summary; PDF not read)
- Meta's "Agents Rule of Two" (2025-10-31): an agent that processes untrusted input, has access to private data and can change state needs human approval or equivalent validation. (04, verified)
- EchoLeak (CVE-2025-32711) exfiltrated data through auto-fetched markdown images and bypassed the injection classifier. (04, verified via search summary and case study)
- LLM Guard is archived (read-only since 2026-07-09). Llama Prompt Guard 2 exists and its model card warns of adaptive attacks. Presidio moved to the Data Privacy Stack organisation. (04, verified; licence terms and Presidio footprint unverified)
- PostgreSQL: table owners bypass RLS without `FORCE`; superusers and `BYPASSRLS` roles always bypass; `set_config(name, value, true)` applies for the current transaction only. (04, verified)
- The checkpoint tables have no `tenant_id` and `setup()` runs DDL. (01, verified raw; 04, verified; 05, verified)
- Two deserialization advisories affect checkpoints (CVE-2025-64439, fixed in `langgraph-checkpoint` 3.0.0; CVE-2026-48775). Write access to checkpoint rows is code execution in the API process. (04, verified via search summary; patched version of the second unverified)
- The MCP spec says servers must not accept tokens not issued for them, and that clients must treat annotations as untrusted. Tool poisoning and rug pulls are described by Invariant Labs, not by the spec. (01, verified raw; 04, verified)
- FastAPI's own JWT tutorial uses PyJWT. `python-jose` has had no release in about 19 months. Whether Keycloak populates `aud` for a new client was not read. (04, verified; Keycloak audience behaviour unverified)

Decisions: ADR-0005, ADR-0009, ADR-0011, ADR-0014, ADR-0017, ADR-0019.

### D. Agent quality (evaluation)

- Anthropic's evals guidance: start with 20 to 50 tasks from real failures, grade the outcome and not the path, use `pass^k` for customer-facing consistency. (01, verified summarised)
- For support agents: check end state, constraints and interaction quality; verify tool use such as identity verification before a refund. (01, verified summarised)
- LLM judges: one judge per dimension, an "Unknown" option, calibration against human labels. (01, verified summarised)
- `agentevals` 0.0.9 was last released 2025-07-24. It is still the package the LangChain test docs recommend. Its compatibility with `langgraph` 1.3 is not established. (01, verified raw for the release; unverified for compatibility)
- Langfuse SDK offers `run_experiment`, datasets and `create_score` with an idempotent `score_id`. (03, verified; `create_dataset` signatures unverified)
- Langfuse LLM-as-a-judge runs in the Langfuse worker and calls the provider itself, outside the application. (03, verified; availability in the open-source edition inferred)
- RAGFlow documents a UI retrieval test page only; no batch evaluation tool was found. (02, verified)
- Retrieval evaluation method (golden set of 50 to 150 questions, 15 to 20% no-answer, recall@k, MRR, nDCG@k, no-answer rate) is standard practice proposed by the researcher. (02, judgement; ragas version and API unverified)

Decisions: ADR-0018.

### E. Operations

- "15-factor" is Kevin Hoffman's book *Beyond the Twelve-Factor App*, not a standard. Security, resilience and release management are project extensions, not Hoffman's. (05, verified; publisher and year unverified)
- Traefik has rate limiting and Docker-label routing built in. Caddy needs two third-party modules and a custom image for the same. (05, verified)
- CPython 3.14 is in bugfix support; 3.13 is security-only. LangGraph's classifiers list 3.11 to 3.13 and its CI tests 3.14. (05, verified)
- The checkpointer depends on psycopg 3 and does not use asyncpg. (05, verified; 01, verified raw)
- OpenTelemetry Python: traces and metrics stable, logs in development. Instrumentation packages are beta-versioned. GenAI conventions moved to their own repository with no "Stable" label seen. (05, verified; exact GenAI status unverified)
- Langfuse SDK v5 is OpenTelemetry-based and can run on an isolated tracer provider; its default filter drops HTTP and database spans. (05, verified)
- Docker's default `json-file` log driver does not rotate. Published ports bypass ufw. (05, verified)
- Compose `include:` loads a vendor file as its own application model with its own project directory. (05, verified)
- The full stack is estimated at 32 GB RAM, 8 vCPU, 200 GB disk. The two vendor minimums alone add to 32 GB. (05, estimate, built on vendor figures)
- pgBackRest was announced unmaintained in April 2026 and then funded again; 2.60.1 was released 2026-11-16. Langfuse and RAGFlow both document stop-and-archive volume backups. (04 and 05, verified)

Decisions: ADR-0002, ADR-0003, ADR-0004, ADR-0016, ADR-0019.

### F. Knowledge (RAGFlow)

- Latest stable is v1.1.0 (7 Dec 2026), Apache-2.0. v1.0.0 was a Go rewrite of the backend. Five releases in ten weeks. (02, verified)
- The default Compose stack runs RAGFlow, Elasticsearch 8.19.4, MySQL 8.0.40, a MinIO-compatible store, Kvrocks and its own NATS. Redis is gone. (02, verified; 05, verified)
- PostgreSQL cannot replace MySQL in 1.x (issue #22198). (02, verified)
- A Community Edition API key authenticates as the user who created it. There is no per-dataset or read-only key. Key creation is documented as UI only. (02, verified for the PR text and the docs; exact reach unverified)
- Eight security advisories are published, five critical. RAGFlow's own tenant checks have failed before. Which are fixed in v1.1.0 is not known. (02, verified for the list; unverified for fixes)
- Retrieval is `POST /api/v1/retrieval`, hybrid full-text plus vector, with optional reranker. HTTP 200 can carry a failing body `code`. (02, verified; exact shape of `positions` and `metadata_condition.conditions` unverified)
- GraphRAG and RAPTOR are now Knowledge Compilation templates run by an LLM at ingestion. `use_kg` does not enable multi-hop retrieval on the retrieval endpoint. (02, verified)
- `ragflow-sdk` 1.1.0 requires Python >=3.13,<3.14 and trails the HTTP API. (02, verified)
- The image holds no embedding model. Vendor starting size is 4 cores, 16 GB RAM, 50 GB disk; no measured figures were found. (02, verified for the vendor figure; measured footprint unverified)
- Native retrieval is judged enough for help-centre content in v1. (02, judgement, marked unverified by the researcher)

Decisions: ADR-0008.

### G. Cost and model gateway

- LiteLLM 1.114.2 is latest; 1.108.33 is the LTS line. PyPI releases 1.82.7 and 1.82.8 were malicious (2026-03-24); the official Docker image was not affected. (03, verified)
- LiteLLM's advisories span six pages, ten published 16 to 18 Dec 2026, including unauthenticated admin takeover and provider-key exfiltration. (03, verified; the total of about 58 is inferred)
- LiteLLM budgets are documented as not a hard ceiling. Reservation was broken from v1.102.0 to v1.112.0. (03, verified; release note read via search summary)
- LiteLLM's Langfuse callback requires `langfuse>=4.7,<5`, which conflicts with SDK v5 in one environment. (03, verified)
- Self-hosted Langfuse has no hard budget on LLM spend except AI Gateway key budgets. The AI Gateway is in public beta since 2026-11-09 and misprices cache writes. (03, verified)
- Langfuse no longer infers tokens. Ingested cost wins over inferred cost. Usage buckets must be mutually exclusive, and an extra key in the usage object stops Langfuse subtracting. (03, verified)
- Anthropic `input_tokens` excludes cache tokens. OpenAI's input total includes cached and cache-write tokens, and reasoning sits inside output. (03, verified; Gemini inclusion rules and Chat Completions field names unverified)
- `ChatOpenAI` targets the OpenAI specification only and drops non-standard fields. The LiteLLM proxy has a native Anthropic `/v1/messages` route. (03, verified; the `ChatAnthropic` base URL parameter unverified)
- A single conditional `UPDATE ... WHERE ... RETURNING` under Read Committed cannot oversubscribe a balance row. (03, verified)
- Whether `ChatAnthropic.usage_metadata["input_tokens"]` includes cache tokens is not established and decides whether to subtract. (03, unverified)

Decisions: ADR-0012, ADR-0013, ADR-0016.

## 3. PRD claims checked

| Claim | Result | Evidence file |
|---|---|---|
| RAGFlow latest is 1.1.0 of 7 Dec 2026 | Confirmed | 02 (also 05) |
| LightRAG 1.5.9rc2 | Not checked. No findings file mentions LightRAG | none |
| OpenAI guide of 15 Jan 2026 | Confirmed for the web page. The PDF of the same guide was created 7 Apr 2025 | 01 |
| Anthropic Managed Agents post of 8 Apr 2026 | Confirmed | 01 |
| RAGFlow release notes call the Team/Me permission model unsupported | Corrected. True only for v1.0.0-rc1; rc2 added it. The real limit is that a key acts as its user | 02 |
| Checkpoint encryption is available as configuration | Confirmed that `EncryptedSerializer.from_pycryptodome_aes()` exists and reads `LANGGRAPH_AES_KEY`. Not tested; cost and limits not recorded. File 04 could not confirm the API | 01 (04 unverified) |
| "Redact before storing" is available as configuration | Not checked as a checkpoint feature. File 01 records `PIIMiddleware` and a streaming caveat only | 01 |
| MCP client through the LangChain adapter | Corrected. `langchain-mcp-adapters` is archived and capped at `mcp<2` | 01 |
| MCP security: "session hijacking" | Corrected. The current spec has no protocol sessions; the section is "State Handle Hijacking" | 01, 04 |
| MCP: OAuth 2.1, resource indicators, no token passthrough | Confirmed. Authorization is optional in the spec; Dynamic Client Registration is deprecated | 01, 04 |
| Tool poisoning and rug-pull mitigations as MCP standards | Corrected. They come from a security vendor, not the spec | 01, 04 |
| LangGraph interrupt and resume workflows | Confirmed, with the caveat that the node re-runs from its start on resume | 01, 04 |
| SSE for browser streaming is affected by MCP's SSE deprecation | Corrected. The deprecation concerns the MCP transport only | 01 |
| RAGFlow stack includes Redis or Valkey | Corrected. Queue is NATS, cache is Kvrocks | 02 |
| Retrieval fields `vector_similarity_weight`, `top_k` | Corrected. Legacy; use `keywords_similarity_weight` and `knn_top_k` | 02 |
| `use_kg` gives graph retrieval | Corrected | 02 |
| GraphRAG and RAPTOR as named features | Corrected. Knowledge Compilation templates in 1.x | 02 |
| Slim and full images, bundled embedding models | Corrected. No split documented for 1.x; no embedding models in the image | 02 |
| PostgreSQL could replace MySQL in RAGFlow | Corrected. Not supported | 02 |
| RAGFlow Python SDK is a natural fit | Corrected. Needs Python 3.13 exactly and trails the HTTP API | 02 |
| RAGFlow GPU option | Corrected. DeepDoc is CPU-only; GPU applies to the optional TEI container | 02 |
| "15-factor" as a standard (brief) | Corrected. One author's book; cite as Hoffman's 15 factors | 05 |
| Langfuse self-hosted version (brief assumed v3) | Corrected. Current major is v4 | 03, 05 |

## 4. Where researchers disagreed and how it was resolved

| Topic | Positions | Resolution |
|---|---|---|
| PostgreSQL for Langfuse and LiteLLM | 03: separate databases on the shared platform server, recorded as an exception (support inferred, not stated by Langfuse). 05: keep vendor databases inside the vendor appliance | ADR-0004 and ADR-0012 put `litellm` on the platform server. ADR-0016 puts `langfuse` there if a Phase 2 hands-on check passes, otherwise the bundled one as a recorded exception. ADR-0002 leaves the whole mode to the owner |
| ClickHouse, MinIO and Redis of Langfuse | 03: new shared infrastructure for `platform-infra`. 05: do not share stores between vendor stacks | ADR-0016: private to the Langfuse appliance |
| SSE library | 04: `sse-starlette` with cooperative shutdown. 05: FastAPI built-in, no `sse-starlette` | ADR-0007 and ADR-0019: built-in. The ADRs do not say how a live stream is closed on shutdown; ADR-0006 covers the run, and reconnect replays from stored events |
| Agent construction | 01: `create_agent` with middleware, including `HumanInTheLoopMiddleware`. 04: own approval record bound to an action hash, side effects in a node after the interrupt | ADR-0001 and ADR-0011: own `StateGraph`, own approval, no middleware |
| MCP client library | 01: `langchain.mcp` behind our own port. 04: no library named | ADR-0009: the official `mcp` SDK directly |
| MCP server allow-list scope | 01: per tenant. 04: static per deployment, not tenant-supplied | ADR-0009: configuration only |
| Long-term memory | 01: LangGraph Store on Postgres, profile written in the background. 04: no cross-thread long-term memory in v1 | ADR-0015: plain tables, no Store; facts written only by a tool that needs user confirmation. File 04's "none in v1" is not adopted |
| Checkpoint tenancy | 01: open question. 04: mapping table now, spike RLS. 05: `tenant_id` column with RLS, or a documented exception | ADR-0005: mapping through `conversation`, RLS spike in Phase 2 |
| Circuit breaker | 04: `purgatory` or `pybreaker` | ADR-0019: `purgatory` |
| Retry library | 04: `tenacity` or `stamina` | ADR-0019: `tenacity` |
| Per-tenant rate-limit store | 04: `limits` with a shared store, or a Postgres counter; PostgreSQL or Valkey. 05: Traefik on the run-creation route | ADR-0019: Traefik for coarse limits plus a PostgreSQL window counter |
| Python version | 01: 3.11 floor, ceiling not checked. 02: `ragflow-sdk` needs 3.13 exactly. 05: 3.14 | ADR-0019: 3.14, fall back to 3.13. ADR-0008 avoids the SDK |
| Injection detector | 04: optional Prompt Guard 2 as a logged signal | ADR-0019: none in v1 |
| Langfuse AI Gateway | 05: unknown, check before adding LiteLLM. 03: checked, beta with pricing bugs | ADR-0012: LiteLLM now, re-evaluate at general availability |
| Durability default and resume with `None` | 04 and 05 could not confirm on the page. 01 confirmed the default in the wheel source | Settled by 01; ADR-0001 uses `sync` for runs that can write |
| `vm.max_map_count` for Elasticsearch | 02: at least 262144 (RAGFlow). 05: Elastic recommends 1048576 | Not resolved in any ADR |
| Task runner | 05: one PowerShell 7 script or `just`, not Make | ADR-0019 chooses `tasks.py` plus a Makefile. This goes against the finding |

Two ADR statements differ from the findings and should be corrected or justified. ADR-0005 calls checkpoint encryption "not verified in current documentation"; file 01 verified the serializer in the package README and wheel. ADR-0019 gives "asyncio-native" as a reason for `purgatory`; file 04 marks that feature detail unverified.

## 5. Version table

| Component | Version found | Date | Source file |
|---|---|---|---|
| `langgraph` | 1.3.5 | 2026-12-18 | 01, 04, 05 |
| `langgraph-checkpoint` | 4.4.1 | 2026-12-16 | 01 |
| `langgraph-checkpoint-postgres` | 3.3.0 | 2026-12-10 | 01, 04, 05 |
| `langgraph-prebuilt` | 1.2.0 | 2026-12-18 | 01 |
| `langchain` | 1.7.0 | 2026-12-15 | 01 |
| `langchain-core` | 1.9.5 | 2026-12-14 | 01 |
| `mcp` (Python SDK) | 2.4.0; v1 line 1.30.0 | 2026-12-18; 2026-09-07 | 01, 04 |
| MCP specification | `2026-07-28` | 2026-07-28 | 01, 04 |
| `langchain-mcp-adapters` | 0.3.2 (archived) | 2026-08-06 | 01 |
| `fastmcp` | 4.2.10 | 2026-12-15 | 01 |
| `langmem` | 0.0.30 | 2025-10-27 | 01 |
| `agentevals` | 0.0.9 | 2025-07-24 | 01 |
| `openevals` | 0.2.6 | 2026-12-06 | 01 |
| RAGFlow | v1.1.0 | 2026-12-07 | 02, 05 |
| `ragflow-sdk` | 1.1.0 | 2026-12-07 | 02 |
| Elasticsearch (RAGFlow) | 8.19.4 | not stated | 02, 05 |
| MySQL (RAGFlow) | 8.0.40 | not stated | 02, 05 |
| Kvrocks (RAGFlow) | 2.16.0 | not stated | 02, 05 |
| NATS (RAGFlow) | 2.14.2 | not stated | 02, 05 |
| OpenSearch (RAGFlow profile) | 3.9.0 | not stated | 02 |
| Langfuse server | v4.101.0 | 17 Dec (year inferred in 03; 2026-12-17 in 05) | 03, 05 |
| `langfuse` (Python SDK) | 5.3.0 | 2026-12-02 | 03, 05 |
| ClickHouse (Langfuse) | 26.3.62.3 | not stated | 03 |
| LiteLLM | 1.114.2; LTS 1.108.33 | 2026-12-19 | 03, 05 |
| `langchain-litellm` | 0.12.0 | 2026-11-29 | 03 |
| `presidio-analyzer` | 2.2.366 | 2026-10-27 | 04 |
| `llm-guard` | 0.3.16 (archived) | 2025-05-19 | 04 |
| `tenacity` | 9.2.1 | 2026-10-07 | 04 |
| `stamina` | 26.2.0 | 2026-11-15 | 04 |
| `pybreaker` | 1.4.1 | 2025-09-21 | 04 |
| `aiobreaker` | 1.2.0 | 2021-05-17 | 04 |
| `purgatory` | 3.0.2 | 2026-11-11 | 04 |
| `circuitbreaker` | 2.3.0 | 2026-12-15 | 04 |
| `anyio` | 4.16.0 | 2026-11-01 | 04 |
| `slowapi` | 0.1.10 | 2026-06-13 | 04 |
| `limits` | 5.8.0 | 2026-02-05 | 04 |
| `fastapi-limiter` | 0.2.0 | 2026-02-06 | 04 |
| `aiolimiter` | 1.3.0 | 2026-09-07 | 04 |
| `sse-starlette` | 4.0.1 | 2026-12-15 | 04, 05 |
| `uvicorn` | 0.58.0 | 2026-12-16 | 04 |
| `PyJWT` | 2.15.1 | 2026-09-28 | 04 |
| `joserfc` | 1.8.0 | 2026-11-03 | 04 |
| `Authlib` | 1.9.12 | 2026-12-16 | 04 |
| `python-jose` | 3.5.0 | 2025-05-28 | 04 |
| `psycopg` | 3.3.10 | 2026-12-08 | 04, 05 |
| Keycloak (docs) | 26.8.3 | not stated | 04 |
| PgBouncer | 1.26.2 | not stated | 04 |
| pgBackRest | 2.60.1 | 2026-11-16 | 04, 05 |
| CPython | 3.15.3, 3.14.11 (bugfix); 3.13.18, 3.12.16 (security only) | not stated | 05 |
| uv | 0.14.0 | 2026-12-17 | 05 |
| Ruff | 0.17.8 | 2026-12-17 | 05 |
| mypy | 2.5.0 | 2026-12-16 | 05 |
| Pyright | 1.1.414 | 2026-09-10 | 05 |
| pytest / pytest-asyncio | 9.2.0 / 1.5.0 | 2026-10 / 2026-11 | 05 |
| testcontainers | 4.15.0 | 2026-07-24 | 05 |
| pip-audit | 2.10.1 | 2026-06-10 | 05 |
| Trivy / Grype | v0.77.0 / v0.124.0 | 2026-12 | 05 |
| FastAPI | 0.168.3 | 2026-12-17 | 05 |
| Starlette | 1.11.1 | not stated | 05 |
| Pydantic / pydantic-settings | 2.14.4 / 2.16.4 | not stated | 05 |
| SQLAlchemy | 2.1.10 | 2026-12-04 | 05 |
| asyncpg | 0.32.0 | 2026-10-06 | 05 |
| Alembic | 1.20.1 | 2026-10-22 | 05 |
| import-linter | 2.18 | 2026-12-17 | 05 |
| `opentelemetry-sdk` / `-api` | 1.46.2 | 2026-12-17 | 05 |
| OpenTelemetry instrumentation packages | 0.67b2 | not stated | 05 |
| structlog | 26.1.0 | 2026-06-06 | 05 |
| Traefik | v3.8.3 | 2026-12-17 | 05 |
| Caddy | v2.11.9 | 2026-11-05 | 05 |
| Docker Compose | v5.8.1 | 2026-11-27 | 05 |
| `just` | 1.59.0 | 2026-10-15 | 05 |
| procrastinate | 3.12.0 | 2026-11-19 | 05 |
| pgqueuer | 2.3.1 | 2026-12-04 | 05 |
| k6 | v2.4.0 | 2026-11-12 | 05 |
| `xk6-sse` | v0.2.0 | pushed 2026-12-12 | 05 |
| Locust | 2.48.0 | 2026-12-02 | 05 |
| Grafana Alloy / OpenTelemetry Collector | v1.23.0 / v0.167.0 | not stated | 05 |
| Prometheus / Tempo / Loki | v3.17.0 / v3.1.2 / v3.7.11 | not stated | 05 |

## 6. Not verified: carry forward

"When" is this report's reading of the ADRs and findings, not a statement from the findings.

| Item | Why it matters | When it must be settled |
|---|---|---|
| Exact defaults and API names read through a summarising fetch (01 to 05) | A pin or quote may rest on a paraphrase | Phase 1 pin |
| Checkpointer `MIGRATIONS` list not read in full; `base.py` read on `main`, not the 3.3.0 tag (01, 04, 05) | The DDL is copied into `platform-db` | Phase 1 pin |
| Python 3.14 and 3.15 with LangGraph: classifiers stop at 3.13, CI tests 3.14, 3.15 untested (01, 05) | Python version choice | Phase 1 pin |
| Patched version for CVE-2026-48775 (04) | Minimum safe checkpoint pin | Phase 1 pin |
| `purgatory` and `pybreaker` async feature detail; `stamina` as a tenacity wrapper (04) | Breaker library choice | Phase 1 pin |
| LiteLLM `context_window_fallbacks` placement: two official pages conflict (03) | Gateway configuration | Phase 2 spike |
| `ChatAnthropic` base URL parameter; whether `x-litellm-response-cost` returns on `/v1/messages` (03) | Client wiring through the proxy | Phase 2 spike |
| Whether `ChatAnthropic.usage_metadata["input_tokens"]` includes cache tokens (03) | Decides subtraction; a wrong answer double counts | Phase 2 spike |
| OpenAI Chat Completions usage field names; thinking tokens priced as output (03) | Usage normalisation | Phase 2 spike |
| Gemini: whether prompt totals include cached tokens and output includes thought tokens (03) | Needed only if Gemini is supported | Informational |
| A `langfuse` database on a shared Postgres server: support inferred, privileges undocumented (03) | ADR-0016 depends on it | Phase 2 spike |
| `LANGFUSE_INIT_*` behaviour when values change after first start (03) | Reproducible bootstrap | Phase 2 spike |
| Langfuse default prompt label `production` (inferred); `create_dataset` signatures (03) | Prompt lookup and evaluation push | Phase 2 spike |
| Langfuse SDK retry count, queue bound, drop policy, export timeout (03) | Trace loss is silent | Informational |
| RLS policy on the checkpoint tables: do all checkpointer statements stay in the tenant transaction, do library migrations survive (04, 05) | Platform tenancy contract | Phase 2 spike |
| How `SET app.tenant_id` coexists with an autocommit pool (01) | Pool design | Phase 2 spike |
| Encrypted serializer: file 04 could not confirm the API; file 01 saw it in the README. Not tested | Checkpoints hold customer messages | Phase 2 spike |
| Fail-closed behaviour of a missing tenant setting; `SET LOCAL` under transaction pooling (04) | Tenant isolation reasoning, untested | Phase 2 spike |
| Keycloak: whether `aud` is populated for a new client; which claim carries the tenant (04) | Token validation | Phase 2 spike |
| Who calls the agent API and whether the BFF proxies `text/event-stream` without buffering or timeout (04, 05) | Console streaming | Phase 2 spike |
| Whether Traefik treats SSE as "streaming" and whether `Compress` skips `text/event-stream` (05) | Stream route configuration | Phase 2 spike |
| MCP SDK v2 migration page read only to about 45%; MCP authorization sub-pages not read (01) | Our own adapter over the SDK | Phase 2 spike |
| Exact reach of one RAGFlow API key across users and teams (02) | Cross-tenant leak | Phase 3 hands-on |
| Undocumented RAGFlow endpoint to create an API key (02) | Bootstrap automation | Phase 3 hands-on |
| Whether `user_default_llm` removes the UI model step (02) | Bootstrap automation | Phase 3 hands-on |
| Exact JSON of `positions` and `metadata_condition.conditions`; operator list; built-in parser ids (02) | Adapter contract and citations | Phase 3 hands-on |
| Whether ClickHouse is required by default in RAGFlow 1.1.0; what standalone mode drops (02) | Footprint | Phase 3 hands-on |
| RAGFlow files read on `main`, not the v1.1.0 tag; API reference parts not returned; 1.x upgrade guide not read (02) | Names and paths at the pinned tag | Phase 3 hands-on |
| Measured RAM at idle and ingest for RAGFlow; all RAM figures not marked vendor (02, 05) | VPS and laptop sizing | Phase 3 hands-on |
| `vm.max_map_count`: value (262144 or 1048576) and the persistent setting under Docker Desktop and WSL2; WSL2 default memory cap (02, 05) | Elasticsearch will not start without it | Phase 3 hands-on |
| RAGFlow score semantics beyond "relative"; whether native retrieval is enough (02) | Abstain threshold | Phase 3 hands-on |
| Which RAGFlow advisories are fixed in v1.1.0 (02) | Known critical issues | Before real customer data |
| Compose file secrets are unencrypted on the host; SOPS and age versions not checked (04) | Secret handling | Before real customer data |
| Customer data sent to the LLM provider: contractual question, not researched (04) | Data processing | Before real customer data |
| GDPR Art. 17 read from an unofficial reproduction; not legal advice (04) | Erasure design | Before real customer data |
| CIS Docker Benchmark contents; currency of docker-bench-security (05) | Host hardening | Before real customer data |
| Llama Prompt Guard 2 licence for commercial hosting; Presidio footprint (04) | Only if a detector or Presidio is adopted | Informational |
| `PostgresStore` pgvector need and TTL; LangMem and `agentevals` compatibility; batched HITL re-execution (01) | Only if these are adopted; the ADRs do not use them | Informational |
| RAGFlow MCP server details and protocol eras; `permission:` block meaning; Enterprise-only list; `-slim` tag; engine switch re-index (01, 02) | Not used in v1 | Informational |
| Knowledge Compilation cost; ragas version and API (02) | Only if graph retrieval or ragas is adopted | Informational |
| LiteLLM Prometheus tier; `langfuse_otel` callback; cost-map environment variables; advisory total of about 58 (03) | Features left off, or a count | Informational |
| Langfuse: custom dashboards and LLM-as-a-judge in the open-source edition; monitors on summed cost; OTLP auth header; Valkey in place of Redis (03) | Features not relied on | Informational |
| Alternatives: Bifrost budgets and version, Agent Router version, OpenRouter fees, Portkey 2.0 (03) | Only if the gateway is replaced | Informational |
| OWASP 2026 PDFs not read; "Hidden Context Exposure" lineage; ASI02 wording (04) | Naming in documents | Informational |
| NIST: AI RMF 1.0 date, AI 600-1 risk list, title of the 2.0 draft (04) | Naming in documents | Informational |
| Attack-paper details read via search summaries; spotlighting against adaptive attackers (04) | Background evidence | Informational |
| WAL-G status (04); pgqueuer stalled-job recovery (05) | Options not chosen | Informational |
| Hoffman book publisher and year; "6 connections per origin" figure; OpenTelemetry GenAI stability label (05) | Wording in documents and dashboards | Informational |
| Why Pyright has had no release since 2026-09-10; `local` log driver default sizes; `xk6-sse` event-loop limit from a forum (05) | Tool choices already made | Informational |
| LangGraph 0.x recursion limit of 25, from memory (01) | History only | Informational |
| Pages that failed or returned empty: LiteLLM `proxy/enterprise` (404), `proxy/users`, `langfuse_otel_integration`; RAGFlow MCP launch pages; O'Reilly catalogue (403) (02, 03, 05) | Gaps behind several rows above | Informational |

## 7. Source register

The registers are not copied here. They live in section (d) of files 01, 02, 04 and 05 and section D of file 03. Each register row gives: URL, source type, date checked, what it establishes, why it applies, limitations. File 03 has a date column; the others state the date once above the table.

| Findings file | Register rows |
|---|---|
| 01-agent-runtime-mcp.md | 44 |
| 02-ragflow-knowledge.md | 33 |
| 03-langfuse-litellm-cost.md | 76 |
| 04-security-reliability.md | 44 |
| 05-platform-ops-15factor.md | 58 |

Some rows cover several URLs or packages, so the number of distinct pages read is higher. The 25 sources the decisions lean on most:

| URL | Type | Establishes | Used by ADR |
|---|---|---|---|
| https://pypi.org/pypi/langgraph/json | Package registry | Versions, release dates, Python floor, dependency pins | 0001, 0019 |
| https://pypi.org/project/langgraph-checkpoint-postgres/ | Official doc (README) | `setup()` requirement, `autocommit` and `dict_row`, `LANGGRAPH_STRICT_MSGPACK` | 0004, 0005 |
| https://docs.langchain.com/oss/python/langgraph/interrupts.md | Official doc | Node restarts on resume; index-based interrupt matching | 0001, 0011 |
| https://docs.langchain.com/oss/python/langgraph/checkpointers.md | Official doc | Super-steps, durability modes, retention methods | 0001, 0005, 0006 |
| https://cdn.openai.com/business-guides-and-resources/a-practical-guide-to-building-agents.pdf | Vendor guide | Single agent first, split criteria, human triggers | 0001 |
| https://modelcontextprotocol.io/specification/2026-07-28/changelog.md | Spec | Stateless protocol, removals, deprecations | 0009 |
| https://modelcontextprotocol.io/specification/2026-07-28/server/tools.md | Spec | Annotations untrusted, name collisions, client duties | 0009 |
| https://docs.langchain.com/oss/python/migrate/langchain-mcp-adapters.md | Official doc | `langchain.mcp` replaces the archived adapters package | 0009 |
| https://invariantlabs.ai/blog/mcp-security-notification-tool-poisoning-attacks | Vendor blog | Tool poisoning, rug pull, pinning by hash | 0009 |
| https://github.com/infiniflow/ragflow/releases/tag/v1.1.0 | Release notes | v1.1.0 of 7 Dec 2026 and its changes | 0008 |
| https://ragflow.io/docs/http_api_reference | Official API reference | Endpoints, retrieval fields, error codes | 0008 |
| https://github.com/infiniflow/ragflow/pull/21153 | GitHub PR | Community Edition keys authenticate by user identity | 0008 |
| https://github.com/infiniflow/ragflow/security/advisories | Security advisories | Eight advisories, severities, dates | 0008 |
| https://github.com/infiniflow/ragflow/issues/22198 | GitHub issue | PostgreSQL metadata not implemented in 1.x | 0008 |
| https://github.com/BerriAI/litellm/security/advisories | Security advisories | Volume and severity of LiteLLM advisories | 0012 |
| https://docs.litellm.ai/blog/security-update-march-2026 | Vendor security notice | Malicious 1.82.7 and 1.82.8; Docker image unaffected | 0012 |
| https://docs.litellm.ai/docs/proxy/budgets | Official doc | Budget scopes; reservation "not a hard ceiling" | 0012, 0013 |
| https://langfuse.com/docs/observability/features/token-and-cost-tracking | Official doc | Usage and cost model, ingested cost wins, exclusivity | 0013, 0016 |
| https://langfuse.com/self-hosting/deployment/docker-compose | Official doc | 4 cores, 16 GiB, 100 GiB; Compose not for production | 0016 |
| https://www.postgresql.org/docs/current/transaction-iso.html | PostgreSQL docs | Read Committed re-evaluates `WHERE` after a row lock | 0013 |
| https://www.postgresql.org/docs/current/ddl-rowsecurity.html | PostgreSQL docs | `FORCE` RLS, `BYPASSRLS`, default-deny | 0004, 0005 |
| https://ai.meta.com/blog/practical-ai-agent-security/ | Vendor engineering blog | Agents Rule of Two | 0011 |
| https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/ | Official doc | FastAPI tutorial uses PyJWT | 0014 |
| https://fastapi.tiangolo.com/tutorial/server-sent-events/ | Official doc | Native SSE since 0.135.0, keep-alive, `Last-Event-ID` | 0007, 0019 |
| https://docs.astral.sh/uv/concepts/projects/workspaces/ | Official doc | Workspaces give no import isolation | 0003 |

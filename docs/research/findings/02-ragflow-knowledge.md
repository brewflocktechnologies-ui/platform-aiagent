# 02 — RAGFlow as the knowledge platform (Phase 0 research)

Role: RAG / Knowledge Engineer. Date checked: 2026-12-19. Research only, no code.

Legend: **[V]** verified this session against a primary source (see source register). **[U]** unverified: not found, fetch failed, or only inferred. **[3P]** third-party or search-snippet only.

Method note: pages were read through a fetch tool that summarises; long pages (release notes, HTTP API reference) were read in parts, and some middle parts were not returned. Where a fact comes only from a search snippet it is marked [3P]. Nothing below was run locally.

---

## (a) Findings per question

### Q1. Release, license, images, pinning

- Latest stable is **v1.1.0, released 7 Dec 2026**, marked "Latest" on GitHub; the PRD claim is correct. [V]
- Prior: v1.0.0 (6 Nov 2026), v1.0.0-rc3 (30 Oct 2026), rc2 (16 Oct 2026), rc1 (29 Sep 2026), v0.27.3 (23 Oct, year not shown on the page), v0.27.2 is the last 0.x on the upgrade path. A rolling `nightly` pre-release tag exists. [V]
- **v1.0.0 is a Go rewrite of the backend.** Release notes claim images about 10x smaller and startup about 10x faster (vendor claim, not measured here). [V]
- License: Apache-2.0 (README badge). [V] An Enterprise edition exists alongside the open-source one (PR titles refer to "Enterprise edition" organisations vs open-source "team"). [V] What exactly is Enterprise-only: [U].
- Image: `RAGFLOW_IMAGE=infiniflow/ragflow:v1.1.0` is the default in `docker/.env`. [V]
- Slim vs full: **no slim/full split was found for 1.x** in README, `docker/README.md` or the configuration page. [V that it is absent from those pages; U whether a `-slim` tag still exists on Docker Hub]
- **Embedding models are not bundled**: "The RAGFlow image does not include embedding models" (`docker/README.md`). Local embeddings come from an optional TEI container (profiles `tei-cpu` / `tei-gpu`, `TEI_MODEL=Qwen/Qwen3-Embedding-0.6B`, alternatives `BAAI/bge-m3`, `BAAI/bge-small-en-v1.5`) or an external provider. [V]
- How to pin: `git checkout v1.1.0` for the `docker/` folder **and** set `RAGFLOW_IMAGE` to the same tag; the upgrade guide says code and image must move together. [V] Pinning by image digest: standard Docker practice, not RAGFlow-documented. [U]
- Dependency images in `docker-compose-base.yml` are pinned by tag, except `oceanbase/seekdb:latest` and the sandbox images (`:latest`), which we would not use. [V]

### Q2. Docker Compose deployment

Files: `docker/docker-compose.yml` (the `ragflow-cpu` service) includes `docker/docker-compose-base.yml` (dependencies). [V]

Services started with the default `.env` (`DOC_ENGINE=elasticsearch`, `DEVICE=cpu`, `METADATA_DB_PROFILE=mysql`): [V]

| Service | Image | Profile | Default host port(s) |
|---|---|---|---|
| `ragflow-cpu` | `${RAGFLOW_IMAGE}` | `cpu` | 80, 443 (web), 9380 (API), 9381 (Admin) |
| `es01` | `elasticsearch:${STACK_VERSION}` = 8.19.4 | `elasticsearch` | 1200 -> 9200 |
| `mysql` | `mysql:8.0.40` | `metadata-mysql` | 3306 |
| `minio` | `pgsty/silo:RELEASE.2026-08-06T00-00-00Z` (MinIO-compatible) | none (always) | 9000, 9001 |
| `kvrocks` | `apache/kvrocks:2.16.0` | none (always) | 6379 |
| `nats` | `nats:2.14.2` | none (always) | 4222, 8222 |

- **Redis is gone.** v1.0.0 moved the message queue from Redis to **NATS** and cache/checkpoints to **Kvrocks** (Redis-protocol compatible). The password variable is still named `REDIS_PASSWORD`. No Valkey service is defined. [V]
- ClickHouse: `docker/README.md` lists it among default dependencies, but in the base compose file it sits behind the `clickhouse` profile, which the default `COMPOSE_PROFILES` does not include. Whether 1.1.0 needs it by default: [U], check at first boot.
- Optional profiles: `infinity`, `opensearch` (OpenSearch 3.9.0), `serenedb`, `oceanbase`, `seekdb`, `opengauss`, `vastbase`, `tei-cpu`, `tei-gpu`, `kibana`, `jaeger`, `clickhouse`, `sandbox`. [V]
- One process: the OSS image runs migrations, Admin, API, Ingestor, Syncer and Chatter inside one `bin/ragflow_server`. A "standalone single-process deployment mode" with lower resource use is a v1.1.0 highlight; its exact dependency set was not read. [V / U for details]
- Document engine: `DOC_ENGINE` default `elasticsearch`; `.env` comment lists `infinity`, `oceanbase`, `opensearch`, `seekdb`, `gaussdb`, `opengauss`, `vastbase`. [V] Infinity image tag in compose is `infiniflow/infinity:v0.7.6-dev4-x86_64-v3` (a dev build, x86-64-v3 only by its name). [V] Switching engine means re-indexing: stated for openGauss, and storage backends "do not migrate"; for ES<->Infinity it is [U] but should be assumed.
- Exact `.env` names (all [V]): `DOC_ENGINE`, `DB_TYPE`, `DEVICE`, `METADATA_DB_PROFILE`, `COMPOSE_PROFILES`, `STACK_VERSION`, `MEM_LIMIT`, `TZ`, `RAGFLOW_IMAGE`, `SVR_WEB_HTTP_PORT` (80), `SVR_WEB_HTTPS_PORT` (443), `SVR_HTTP_PORT` (9380), `ADMIN_SVR_HTTP_PORT` (9381), `SVR_MCP_PORT` (9382), `ES_HOST`, `ES_PORT` (1200), `ELASTIC_PASSWORD`, `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DBNAME`, `MYSQL_PASSWORD`, `MINIO_HOST`, `MINIO_PORT`, `MINIO_CONSOLE_PORT`, `MINIO_USER`, `MINIO_PASSWORD`, `KVROCKS_HOST`, `KVROCKS_PORT`, `REDIS_PASSWORD`, `NATS_HOST`, `NATS_PORT`, `NATS_MONITORING_PORT`, `TEI_HOST`, `TEI_PORT` (6380), `TEI_MODEL`, `TEI_IMAGE_CPU`, `TEI_IMAGE_GPU`, `ADMIN_DEFAULT_PASSWORD`, `REGISTER_ENABLED`, `ENABLE_REGISTER`, `DISABLE_PASSWORD_LOGIN`, `DOC_BULK_SIZE`, `EMBEDDING_BATCH_SIZE`, `RERANK_TOKEN_LIMIT_MODE`, `MAX_DOCUMENT_UPLOAD_SIZE` (commented).
- `MEM_LIMIT=8073741824` bytes: a **per-container upper limit** (applied to the document engine containers), not a reservation. [V]
- Default credentials are checked in (`infini_rag_flow` for MySQL, ES, MinIO, Kvrocks; `ADMIN_DEFAULT_PASSWORD=admin`). All must be replaced. [V]
- `vm.max_map_count >= 262144` on the Docker host, **only for Elasticsearch** ("usually unnecessary with Infinity"). `sudo sysctl -w vm.max_map_count=262144`; persist in `/etc/sysctl.conf`. [V] The Docker Desktop/WSL2 way of setting it was not re-read this session. [U]
- Hardware: "recommended starting configuration" **4 CPU cores (x86-64 or ARM64), 16 GB RAM, 50 GB free disk**; Docker >= 24.0.0, Compose >= v2.26.1. Local models and OceanBase need more. [V]
- Architecture: Linux x86-64 and ARM64 images "starting with v1.1.0" (quickstart); v1.0.0 notes also say arm64 images were added. **macOS is not supported** by the Go backend. [V]
- GPU: `DEVICE=cpu|gpu` exists in `.env`, but release notes and README say **DeepDoc is CPU-only** in 1.x open source. GPU is practically only for the TEI embedding container (`tei-gpu`). [V]
- **PostgreSQL instead of MySQL: not supported in 1.x.** `.env` comments and a commented `postgres:` block in `service_conf.yaml.template` suggest it, but open issue #22198 (10 Nov 2026) states "the actual implementation only supports MySQL and OceanBase", and a maintainer-side reply says it is tracked in #20494. Upgrade docs cover "MySQL-based Docker deployments" only. [V]
- Sharing its infrastructure with other apps: no document says this is supported or unsupported. [U] Facts that bear on it: Kvrocks uses `db: 1`; MinIO `bucket`/`prefix_path` are configurable (`MINIO_BUCKET`, `MINIO_PREFIX_PATH`); NATS subjects/streams are RAGFlow's own; an external S3-compatible store is documented (remove the `minio` service). [V]

### Q3. HTTP API

- Base: `http://<host>:9380`, also proxied under the web port. Auth header: `Authorization: Bearer <API_KEY>`. [V]
- **API key creation is documented as UI only**: account menu -> **API** -> create key. No documented HTTP endpoint or CLI command creates a key in 1.1.0. An older Python CLI (0.25.x) had `GENERATE KEY FOR USER`; the Go CLI page does not list it. [V that it is undocumented; U whether an undocumented endpoint exists]
- Response envelope: `{code, message, data}`; **HTTP 200 can carry a failing `code`**. Codes: 0 ok, 100 exception, 101 invalid argument, 102 invalid/missing data, 103 operation error, 105 connection error, 106 still running, 108 permission, 109 authentication. [V]
- Datasets: `POST /api/v1/datasets`, `GET /api/v1/datasets`, `PUT /api/v1/datasets/{dataset_id}`, `DELETE /api/v1/datasets`. Create takes `permission` (`me` default | `team`), `embedding_model` (`model_name@factory`), `parse_type` (1 builtin, 2 pipeline) with `parser_id` or `pipeline_id`. `chunk_method` is rejected on create in 1.0. [V]
- Documents: `POST /api/v1/datasets/{dataset_id}/documents` (multipart upload), `GET` (list), `PATCH .../documents/{document_id}`, `DELETE .../documents`, `GET .../documents/{document_id}` (download). [V]
- Parse: `POST /api/v1/datasets/{dataset_id}/chunks` with `document_ids` (built-in parser datasets); `DELETE` same path to stop; `POST /api/v1/documents/ingest` for pipeline datasets. Parsing is asynchronous; poll document status. [V]
- Chunks: `GET /api/v1/datasets/{dataset_id}/documents/{document_id}/chunks` (list), `POST` (add), `PATCH .../chunks/{chunk_id}`, `DELETE .../chunks`. [V]
- Metadata: `GET /api/v1/datasets/{dataset_id}/metadata/summary`, `POST /api/v1/datasets/{dataset_id}/metadata/update`. [V]
- **Retrieval: `POST /api/v1/retrieval`**. Request fields [V]:

| Field | Type | Default / note |
|---|---|---|
| `question` | string | required, non-blank |
| `dataset_ids` | list[string] | required, at least one |
| `document_ids` | list[string] | `[]` |
| `page`, `page_size` | int | 1, 30 |
| `similarity_threshold` | float | 0.2 |
| `keywords_similarity_weight` | float | 0.7 (vector weight = 1 - this) |
| `vector_similarity_weight` | float | legacy; if both given they must sum to 1 |
| `knn_top_k` | int | 1024 |
| `top_k` | int | deprecated alias of `knn_top_k` |
| `knn_num_candidates` | int | max(2048, `knn_top_k`); Elasticsearch only |
| `rerank_candidates_count` | int | 64; must be >= page x page_size |
| `rerank_id` | string | rerank model id |
| `keyword` | bool | false (LLM keyword extraction) |
| `highlight` | bool | false |
| `cross_languages` | list[string] | translate query for keyword match |
| `metadata_condition` | object | `logic` (`and`/`or`) + `conditions` |
| `use_kg` | bool | false; "does not enable multi-hop graph retrieval on this endpoint" |
| `include_knowledge_compilation` | bool | true |
| `knowledge_compilation_scope` | string | `dataset` (also `document`, `all`) |

- Response [V]: `data.chunks[]` with `id`, `content`, `document_id`, `document_keyword` (document name), `dataset_id`, `positions`, `similarity`, `term_similarity`, `vector_similarity`, `highlight`, `image_id`, `important_keywords`, `tag_kwd`; `data.doc_aggs[]` with `doc_id`, `doc_name`, `count`; `data.total`. The full example JSON was not reproduced by the fetch tool, so the exact shape of `positions` and of `metadata_condition.conditions` items is [U].
- OpenAI-compatible: `POST /api/v1/openai/{chat_id}/chat/completions` (chat assistant) and `POST /api/v1/agents/chat/completions` with `"openai-compatible": true`. These are answer-generating endpoints, not retrieval. [V]
- MCP: built into the Go API at `POST /api/v1/mcp` on 9380 (Streamable HTTP, Bearer API key; server name `ragflow-mcp-server`); optional separate listener on 9382 for legacy SSE (`RAGFLOW_MCP_*` variables, commented in `.env`). [V for compose comment and `.env`; 3P/snippet for client details, the MCP doc page itself returned empty]. Tool name `ragflow_retrieval` with `dataset_ids`, `document_ids`, `question`: from older docs via snippet. [3P]
- Health: `GET /api/v1/system/healthz` -> 200 `{db, redis, doc_engine, storage, message_queue, status: "ok"}`; 500 with `"nok"` and optional `_meta`. Admin service: `GET /live`, `GET /healthz` on 9381. [V]
- Python SDK: `ragflow-sdk` **1.1.0** (7 Dec 2026), **requires Python >=3.13,<3.14**. `RAGFlow(api_key=..., base_url="http://host:9380")`; `retrieve(dataset_ids, document_ids=None, question='', page=1, page_size=30, similarity_threshold=0.2, vector_similarity_weight=0.3, top_k=1024, rerank_id=None, keyword=False, cross_languages=None, metadata_condition=None)`. The SDK signature still uses the legacy names and does not expose `knn_top_k`, `rerank_candidates_count` or the knowledge-compilation flags. [V]

### Q4. Multi-tenancy and authorization

- RAGFlow's model: each account has its own workspace; the owner invites other registered users into their **team**. A dataset's sharing scope is **Only me** (`me`, default) or **Team** (`team`). [V]
- Team members on a shared dataset can view, retrieve, upload, parse, edit and delete files and change configuration; only the owner can delete the dataset or change sharing. There are no per-member roles and no read-only member. [V]
- PRD claim "release notes call out an unsupported Team/Me permission model": that sentence is in **v1.0.0-rc1** known issues only. **v1.0.0-rc2: "Added support for Team/Me sharing."** It is not a limitation of v1.0.0 or v1.1.0. [V]
- API key scope: in the Community Edition a key **authenticates as the user who created it** (PR #21153: "Community Edition continues to authenticate by user identity, while Enterprise Edition resolves the tenant context through its extension points"). So one key reaches every dataset that user owns plus everything shared with their teams. There is no per-dataset or read-only key in the docs. [V for the PR text; U for the exact reach, to be confirmed by test]
- A commented `permission:` block (`switch`, `component`, `dataset`, all `false`) exists in `service_conf.yaml.template`; undocumented, likely Enterprise. [V exists / U meaning]
- Evidence that RAGFlow's own tenant checks have failed before: issue #14590 (cross-tenant chatbot access with any valid API key, May 2026), advisory GHSA-c6q8-23rp-32cv (OpenAI-compatible agent completion bypasses private canvas authorization, High, Oct 2026), GHSA-wc5v-g79p-7hch (IDOR), PR #20824 "correct multi-tenant retrieval scope" (Oct 2026). [V]
- Realistic patterns for our tenants:
  - **A. One dataset (or a few) per tenant, one RAGFlow service account, tenant -> dataset_ids map on our side.** Works with documented API only. Isolation is enforced by us, not by RAGFlow. Recommended, see (b).
  - **B. One RAGFlow user and key per tenant.** Stronger inside RAGFlow, but user creation is CLI/Admin only and key creation is UI only, so it cannot be automated at tenant onboarding today. Rejected for v1.
  - **C. One deployment per tenant.** About 16 GB RAM each. Only for a contractually isolated tenant.

### Q5. Retrieval quality features

- Hybrid: full-text + vector, weighted sum; UI "Keyword similarity weight" 0.7 means 0.7 full-text / 0.3 vector. Without a reranker the score combines keyword similarity and vector cosine; with a reranker its score enters the ranking. [V]
- `similarity_threshold` (UI 20 = 0.2) drops candidates below it. [V]
- Rerank: optional `rerank_id`; docs warn it "may increase retrieval latency"; candidates pool default 64 (UI range 64-256). `RERANK_TOKEN_LIMIT_MODE=truncate|passthrough|raise_error`. A reranker is not bundled; it is a configured model provider. [V]
- Chunking: 1.0 unified the 12 built-in parsers with pipeline parsers (`parse_type` builtin vs pipeline); legacy `"naive"` is now `"general"`; `parser_config` keys must be component-scoped (contain `:`), flat keys are ignored. The list of built-in parser ids (Q&A, book, manual, ...) was not re-read for 1.1.0. [V / U for the id list]
- Metadata: per-document metadata, `metadata_condition` filter on retrieval restricts the candidate set before ranking. Operator list: [U].
- Cross-language query translation (`cross_languages`) and LLM keyword extraction (`keyword`) each add an LLM call per query. [V flags exist; inference on cost]
- GraphRAG/RAPTOR in 1.x are folded into **Knowledge Compilation**: templates **Graph** (entities/relations), **Tree** (clustered summaries, the RAPTOR-like one; RAPTOR is not named), **PageIndex**, **Mindmap**, **Wiki**. An LLM processes the documents at ingestion (the pipeline's Compiler component). Docs give no cost or time figures. [V] Cost is therefore LLM tokens proportional to corpus size, paid at every (re)ingest: inference, [U] in magnitude.
- `use_kg` on `/api/v1/retrieval` "does not enable multi-hop graph retrieval on this endpoint". Compiled artifacts are included by default (`include_knowledge_compilation: true`) if they exist. [V]
- Is native retrieval enough for help-centre content in v1? Judgement: **yes**. Help-centre articles are short, self-contained and keyword-rich; hybrid search + a reranker + metadata filters (product, locale, audience) is the standard fit. Graph/Tree compilation targets multi-hop and long-document questions, adds ingestion cost and a second source of nondeterminism. No custom GraphRAG in v1; revisit only if the golden-set evaluation shows multi-hop failures. This is a judgement, not a sourced fact. [U]
- Score meaning: `similarity` is the blended ranking score, `term_similarity` the full-text part, `vector_similarity` the embedding cosine part. The docs do not define them further. [V that docs are silent] They are **relative relevance within one query and one configuration**, not calibrated probabilities, not comparable across embedding models/rerankers, and say nothing about whether a generated answer is correct. [general IR knowledge, U against RAGFlow docs]

### Q6. Operational risks

- **Upgrade stability is the main risk.** In ten weeks (29 Sep - 7 Dec 2026) the project shipped a full Go rewrite, three RCs, 1.0.0 and 1.1.0. v0.27.2 -> 1.0 migration is automatic at container start and **irreversible**. v1.1.0 documents a "v1.0.0.1 resource ID migration" and PRs "Enforce database manual migration" and "fix: migrate problems in v0.27.x -> 1.0". [V] We start fresh on 1.1.0, so the 0.x path does not apply; 1.x -> 1.y has its own guide (`/docs/upgrade_from_v1_to_later_releases`, MySQL-based only), not read in detail. [U]
- Breaking API history [V]: 1.0 removed deprecated aliases (e.g. `/api/v1/chats_openai/...` -> `/api/v1/openai/...`, `/api/v1/chats/{chat_id}/completions` -> `/api/v1/chat/completions`, `/v1/system/healthz` -> `/api/v1/system/healthz`, the `/api/v1/file/*` family -> `/api/v1/files`), replaced `chunk_method` by `parse_type`/`parser_id`, deprecated `top_k`, made `keywords_similarity_weight` primary. v1.1.0 retired some parser options and changed REST error messages to "real error messages" (so never branch on message text). `/api/v1/retrieval` itself kept its path.
- Bootstrap automation [V unless marked]:
  - First superuser: `admin@ragflow.io`, password from `ADMIN_DEFAULT_PASSWORD` / `DEFAULT_SUPERUSER_PASSWORD` at first start, else random in `logs/admin_bootstrap_password.txt`. Headless.
  - Users: Go CLI `CREATE USER '<email>' '<password>';` via `ragflow-cli --admin` (port 9381). The CLI is interactive; flags `--user`, `--password`, `--key`, `--output json` exist, no documented batch mode. Admin REST covers status/password/admin flag/delete, not create. Self-registration is on by default (`ENABLE_REGISTER=1`, and `.env` also has `REGISTER_ENABLED=1`); turn off after setup.
  - Default embedding model: headless through the `user_default_llm` block in `service_conf.yaml.template` (active default: `embedding_model` with `base_url: http://${TEI_HOST}:80`; commented example covers `chat_model`, `rerank_model`). Whether this fully replaces the UI "Integrations > Models" step for a new user: [U].
  - **API key: UI only as documented.** One manual step per environment; store the key as a secret.
- Security advisories (GitHub, 8 published; the list page shows no CVE ids or fixed versions) [V]:

| GHSA | Title (short) | Severity | Published |
|---|---|---|---|
| GHSA-c6q8-23rp-32cv | OpenAI-compatible agent completion bypasses private canvas authorization | High | 5 Oct 2026 |
| GHSA-wpg4-h5g2-jxm6 | SSTI in Prompt Generator -> RCE | Critical | 9 May 2026 |
| GHSA-vvwj-fvwh-4whx | SSTI in Agent "Text Processing" -> RCE | Critical | 1 Apr 2026 |
| GHSA-v7cf-w7gj-pgf4 | Zip Slip RCE in MinerUParser | Critical | 27 Jan 2026 |
| GHSA-8xw3-v6c2-j84j | Remote code execution | High | 31 Dec 2025 |
| GHSA-9j5g-g4xm-57w7 | Predictable token generation -> auth bypass | Critical | 31 Dec 2025 |
| GHSA-3gqj-66qm-25jq | SQL injection | Critical | 25 Feb 2025 |
| GHSA-wc5v-g79p-7hch | IDOR | High | 21 Feb 2025 |

  Whether each is fixed in v1.1.0: [U] (most target the Python backend that 1.0 replaced; the Oct 2026 one postdates the Go work). v1.1.0 also "removed wildcard CORS headers that exposed the login token" and encrypts connector credentials at rest. [V] Open issue #20396: `ShowProviderInstance` leaks full provider `api_key`. [V]
- Exposure: compose publishes 80, 443, 9380, 9381 and every dependency port (3306, 9000, 9001, 6379, 4222, 8222, 1200) on the host by default. [V]
- Footprint in practice: only the documented 4 cores / 16 GB / 50 GB "starting" figure and the 8 GB cap on Elasticsearch. No measured idle or ingest numbers were found for 1.1.0. [U]
- Health: `GET /api/v1/system/healthz` (see Q3). [V]

### Q7. Evaluating retrieval

Methodology, not sourced from RAGFlow (RAGFlow documents a UI "Retrieval" test page only; no batch evaluation tool was found). [V for the test page; the rest is standard IR practice]

- Golden set: 50-150 real support questions per pilot tenant, each labelled with the **document ids (and ideally chunk ids) that answer it**, plus 15-20% **no-answer** questions the corpus must not answer. Label at document level first; chunk ids change on re-chunking.
- Run each question through our adapter (not the UI) with the production parameters; record ranked `chunk.id`, `document_id`, `similarity`.
- Metrics: recall@k (k = what we feed the LLM, e.g. 5), MRR, nDCG@k, and **no-answer rate**: share of no-answer questions where zero chunks pass `similarity_threshold` (false-positive rate) and share of answerable questions where zero pass (false-abstain rate). Sweep `similarity_threshold`, `keywords_similarity_weight`, reranker on/off.
- Tooling: these metrics are a few lines of Python over labelled ids; `ranx` or `pytrec_eval` do the same. **ragas** is aimed at LLM-judged answer/context quality (faithfulness, context precision/recall); it is useful later for end-to-end answer evaluation, not needed for id-based retrieval metrics, and it adds judge-model cost and variance. Current ragas version and API were not checked. [U]
- Gate: store the golden set and results per RAGFlow version; rerun on every RAGFlow upgrade, embedding-model change or chunking change.

---

## (b) Design implications

1. **Call the HTTP API directly with `httpx`; do not depend on `ragflow-sdk`.** The SDK pins Python to 3.13 only and lags the HTTP contract (legacy `vector_similarity_weight`, `top_k`; no `knn_top_k`, `rerank_candidates_count`). A thin client over five endpoints is less coupling than the SDK.
2. **Check both HTTP status and body `code`**; never parse `message` (changed in 1.1.0).
3. **Tenant isolation: pattern A, enforced in our adapter.**
   - Our PostgreSQL holds `knowledge_source(tenant_id, provider='ragflow', dataset_id, ...)` under the platform's row-level security.
   - The adapter resolves `dataset_ids` from the authenticated tenant context only. `dataset_ids` is never a tool argument the LLM can set and never comes from the client.
   - Post-filter: drop (and alert on) any returned chunk whose `dataset_id` is not in the resolved set.
   - One RAGFlow service account owns all datasets, `permission: "me"`, no team members. The API key lives only in our backend's secret store. RAGFlow UI, 9380 and 9381 are not exposed to tenants or the internet.
   - Chat, agent, OpenAI-compatible and MCP endpoints of RAGFlow are not used: generation stays in our LangGraph agent, and those are the endpoints with the authorization bug history.
   - Residual risk: a bug in our map or in RAGFlow's dataset filter leaks across tenants. Mitigate with the post-filter and a cross-tenant canary test in CI (tenant A question that only tenant B's corpus answers must return nothing).
4. **Vendor-neutral adapter contract (proposal; names are ours).**

```text
KnowledgeAdapter
  retrieve(tenant_id, query, *, top_k=5, filters: dict|None, locale: str|None) -> RetrievalResult
  upsert_document(tenant_id, source_id, filename, content: bytes, metadata: dict) -> DocumentRef
  delete_document(tenant_id, document_ref) -> None
  get_ingestion_status(tenant_id, document_ref) -> IngestionStatus   # queued|running|done|failed
  health() -> HealthStatus

RetrievalResult
  chunks: list[Chunk]
  provider: str            # "ragflow"
  provider_version: str    # "1.1.0"
  params_used: dict        # threshold, weights, reranker: for audit and eval

Chunk
  chunk_id: str            # provider id, opaque
  document_id: str         # provider id, opaque
  document_name: str
  source_id: str | None    # OUR stable id, kept in document metadata
  content: str
  score: float             # provider ranking score, relative only
  score_detail: dict       # e.g. {"term": .., "vector": ..}; optional, provider-specific
  position: dict | None    # opaque, for citations
  metadata: dict
```

   - No RAGFlow field name crosses the boundary (`dataset_ids`, `keywords_similarity_weight`, `rerank_id` stay in the RAGFlow implementation's config).
   - `score` is documented as relative and uncalibrated. The agent's answer/abstain decision uses "no chunk above threshold" as one signal, not as proof of correctness.
   - Citations use our `source_id` + `document_name`, because provider chunk ids change on re-parse.
5. **v1 retrieval configuration to start from, then tune on the golden set:** Elasticsearch engine, one embedding model fixed per deployment (changing it means re-indexing), hybrid defaults (`keywords_similarity_weight` 0.7, `similarity_threshold` 0.2), a reranker enabled if latency allows, `include_knowledge_compilation: false` and `use_kg: false`, no Graph/Tree templates. Request `page_size` = adapter `top_k`.
6. **Deployment shape.** Run the upstream compose as its own project from a pinned checkout (`v1.1.0`), attached to our network, with no host port published except through Traefik for the admin UI if needed. Conflicts with the platform to resolve with `INFRA\platform-infra` (owner of gateway, NATS, network):
   - Ports 80/443 (Traefik), 4222/8222 (platform NATS) and 5432 if Infinity is used collide with platform services; unpublish or remap.
   - The platform rule "never run a second copy of NATS / a second Postgres" meets RAGFlow's bundled NATS, MySQL, MinIO-compatible store, Kvrocks and Elasticsearch. Recommendation: treat them as **private internals of the RAGFlow appliance** on an internal network, not as shared platform services, and do not point RAGFlow at the platform's NATS or Valkey (unsupported, undocumented, and couples our upgrades to theirs). This needs an explicit decision by the infrastructure owner.
   - RAGFlow needs **MySQL**; our PostgreSQL cannot host its metadata.
   - Budget 16 GB RAM for RAGFlow alone on the VPS, before our own services and any local embedding model. A hosted embedding/rerank provider avoids the TEI container.
7. **Bootstrap runbook, not full automation:** set admin password by env, create the service user by CLI, disable registration, set default models in `service_conf.yaml.template`, then one manual UI step to mint the API key. Record the key location, not its value.
8. **Upgrade policy:** pin tag and checkout together; back up MySQL, the document engine volume and object storage from a stopped stack before any upgrade; rerun the golden-set evaluation and the cross-tenant canary before promoting. Do not track `nightly`. Wait for a point release after each minor.
9. **Ingestion is asynchronous and can fail per document**; the adapter exposes status, and our side owns the source-of-truth list of documents per tenant so a RAGFlow rebuild (new engine, new embedding model, lost volume) is a replay.

---

## (c) Corrections to the PRD's claims

| PRD claim | Finding |
|---|---|
| Latest is "v1.1.0, 7 Dec 2026" | **Correct.** |
| Release notes call out an unsupported "Team/Me permission model" | **Outdated.** True only for v1.0.0-rc1 (29 Sep 2026). rc2 "Added support for Team/Me sharing"; not a limitation in 1.0.0 or 1.1.0. The real limitation is different: Community Edition API keys act as a user, with no per-dataset scoping. |
| RAGFlow stack includes Redis/Valkey (implied by the research brief) | **Changed in 1.0.** Queue is NATS, cache is Kvrocks; plus MySQL, a MinIO-compatible store and Elasticsearch. |
| Retrieval fields `vector_similarity_weight`, `top_k` | **Legacy.** Use `keywords_similarity_weight` (default 0.7) and `knn_top_k`; new fields `rerank_candidates_count`, `knn_num_candidates`, `include_knowledge_compilation`, `knowledge_compilation_scope`. |
| `use_kg` gives graph retrieval | On `/api/v1/retrieval` it "does not enable multi-hop graph retrieval". |
| GraphRAG / RAPTOR as named features | In 1.x they are Knowledge Compilation templates (Graph, Tree, PageIndex, Mindmap, Wiki). |
| Slim vs full image, bundled embedding models | No such split documented for 1.x; **no embedding models in the image**. |
| PostgreSQL could replace MySQL | **Not supported** in the Go backend (issue #22198 open). |
| Python SDK is a natural fit | `ragflow-sdk` 1.1.0 needs **Python 3.13 exactly** and trails the HTTP API. |
| GPU option | DeepDoc is CPU-only in 1.x open source; GPU applies to the optional TEI embedding container. |

If the PRD makes other RAGFlow claims not listed in the brief, they were not seen and are not checked here.

---

## (d) Source register

All checked 2026-12-19.

| URL | Source type | What it establishes | Why it applies | Limitations / uncertainty |
|---|---|---|---|---|
| https://github.com/infiniflow/ragflow/releases | GitHub releases list | v1.1.0 Latest (07 Dec), v1.0.0 (06 Nov), rc and 0.27.x order, nightly | Version to pin | Page truncated by fetch; list shows no year |
| https://github.com/infiniflow/ragflow/releases/tag/v1.1.0 | Release notes | "Released on Dec 7, 2026"; highlights; CORS fix; standalone mode; OpenSearch 3.9; resource ID migration PR | Current target version | Mostly a PR list; no compatibility section found |
| https://github.com/infiniflow/ragflow/releases/tag/v1.0.0 | Release notes | Go rewrite, NATS, Kvrocks, arm64, removed aliases, irreversible 0.27.2 migration, DeepDoc CPU-only | Architecture of 1.x | Year not on page (confirmed by README and docs) |
| https://github.com/infiniflow/ragflow/releases/tag/v1.0.0-rc1 | Release notes | Known issue "The Team/Me permission model is not yet supported" | Origin of the PRD claim | Superseded by rc2 |
| https://ragflow.io/docs/release_notes | Official docs | Dates with year for rc1-1.1.0; rc2 "Added support for Team/Me sharing" | Corrects PRD | Last 6.7k characters not read |
| https://raw.githubusercontent.com/infiniflow/ragflow/main/README.md | Repo README | Apache-2.0, 4 cores/16 GB/50 GB, Docker versions, `vm.max_map_count`, healthz URL, macOS unsupported | Deployment prerequisites | `main`, not the v1.1.0 tag |
| https://raw.githubusercontent.com/infiniflow/ragflow/main/docker/.env | Repo config | Every env var name and default quoted above | Exact names for our compose | `main` branch; summarised by fetch tool, re-check against the tag when implementing |
| https://raw.githubusercontent.com/infiniflow/ragflow/main/docker/docker-compose-base.yml | Repo config | Services, images, profiles, ports, healthchecks | Service inventory | `main` branch |
| https://raw.githubusercontent.com/infiniflow/ragflow/main/docker/docker-compose.yml | Repo config | `ragflow-cpu` service, published ports, MCP comment (`POST /api/v1/mcp`) | Service inventory | `main` branch |
| https://raw.githubusercontent.com/infiniflow/ragflow/main/docker/README.md | Repo docs | Single process, no embedding models in image, `MEM_LIMIT` semantics, admin password behaviour, `DB_TYPE` mysql/oceanbase | Deployment facts | Does not list all `DOC_ENGINE` values |
| https://raw.githubusercontent.com/infiniflow/ragflow/main/docker/service_conf.yaml.template | Repo config | Sections incl. `kvrocks` (`db: 1`), `nats`, `minio` bucket/prefix, `user_default_llm`, commented `postgres`, `permission`, `mcp` | Headless model config; sharing questions | Commented blocks are not proof of support |
| https://ragflow.io/docs/ | Official quickstart | Hardware incl. "x86-64 or ARM64"; images for both "starting with v1.1.0" | Arch support | "DEV" docs version |
| https://ragflow.io/docs/configurations | Official docs | Ports, `MEM_LIMIT`, `ENABLE_REGISTER`, external object storage, TEI | Config names | Silent on PostgreSQL and external Redis |
| https://ragflow.io/docs/http_api_reference | Official API reference | Auth header, endpoints, retrieval fields, response fields, error codes, removed aliases | Adapter contract | Characters ~100k-130k not returned; example JSON not reproduced |
| https://raw.githubusercontent.com/infiniflow/ragflow/v1.1.0/docs/references/http_api_reference.md | Repo docs at tag | Same reference at v1.1.0; healthz response; file and search endpoints | Confirms for pinned tag | 100k-200k range not read; no token/user endpoints seen in parts read |
| https://ragflow.io/docs/python_api_reference | Official SDK reference | `ragflow-sdk`, `RAGFlow(...)`, `retrieve` signature, 1.0 parser changes | SDK decision | DEV version |
| https://pypi.org/project/ragflow-sdk/ | Package index | 1.1.0, 7 Dec 2026, Python >=3.13,<3.14 | SDK decision | none |
| https://ragflow.io/docs/acquire_ragflow_api_key | Official docs | Key created in UI (account menu > API) | Bootstrap | Scope of key not stated |
| https://ragflow.io/docs/admin_cli | Official docs | Go CLI commands; no key-generation command; no batch mode | Bootstrap | Absence of a command is not proof it does not exist |
| https://ragflow.io/docs/admin_service | Official docs | Port 9381, admin REST paths, `admin@ragflow.io`, bootstrap password | Bootstrap, exposure | No create-user REST |
| https://ragflow.io/docs/guides/team/team_management/manage_team_members | Official docs | Team/workspace model | Tenancy model | No edition notes |
| https://ragflow.io/docs/guides/team/resource_sharing/resource_sharing_and_permissions | Official docs | Only me / Team semantics, member rights | Tenancy model | Silent on API keys |
| https://ragflow.io/docs/retrieval_testing | Official docs | Hybrid weighting, threshold, rerank latency warning, candidates 64-256, metadata filter | Retrieval tuning | Does not define the three scores |
| https://ragflow.io/docs/knowledge_compilation/built_in_templates_and_dedicated_configuration | Official docs | Graph, Tree, PageIndex, Mindmap, Wiki templates | GraphRAG decision | No cost figures |
| https://ragflow.io/docs/category/knowledge-compilation | Official docs | What Knowledge Compilation is (LLM at ingestion) | GraphRAG decision | Category page only |
| https://ragflow.io/docs/upgrade_ragflow | Official docs | Upgrade steps, backup, no `down -v` | Upgrade policy | Path constraints live in sub-guides |
| https://ragflow.io/docs/category/upgrade-and-migration | Official docs | Guides exist for v0->v1 and v1->later, "MySQL-based" | Upgrade policy, PG question | Sub-guides not read |
| https://github.com/infiniflow/ragflow/security/advisories | GitHub advisories | 8 advisories, severities, dates | Security risk | No CVE ids or fixed versions on list page |
| https://github.com/infiniflow/ragflow/issues/22198 | GitHub issue (open) | PostgreSQL metadata not implemented in 1.x | DB decision | User report plus maintainer-side acknowledgement, tracked in #20494 (not read) |
| https://github.com/infiniflow/ragflow/pull/21153 | GitHub PR (merged/closed 19 Oct 2026) | CE API keys authenticate by user identity; EE resolves tenant | Key scope | Read via API as issue #21153; merge state not checked |
| https://github.com/infiniflow/ragflow/pull/20824 | GitHub PR | "correct multi-tenant retrieval scope" fix | Tenant-scope bug history | Body only |
| https://github.com/infiniflow/ragflow/issues/14590 | GitHub issue (closed) | Cross-tenant chatbot access with a valid API key | Why we avoid chat endpoints | Reported against 0.x Python backend |
| https://ragflow.io/docs/mcp_client and https://ragflow.io/docs/category/mcp | Official docs via search snippet | `http://127.0.0.1:9380/api/v1/mcp`, Bearer key, no SSE on built-in route | MCP option | Snippet only [3P]; not fetched directly |

Failed or empty fetches:

- https://ragflow.io/docs/manage_team_members : 404.
- https://ragflow.io/docs/guides/team/permission_system_overview/permission_effective_rules : 404 (seen only as a search snippet; not used as evidence).
- https://ragflow.io/docs/dev/launch_mcp_server : returned empty content.
- https://raw.githubusercontent.com/infiniflow/ragflow/v1.1.0/docs/develop/mcp/launch_mcp_server.md : "Page moved" stub.
- `gh search issues` returned nothing; issue data came from the GitHub REST search API.

Open items to verify hands-on in Phase 1 (cheap, one afternoon on the dev machine):

1. Exact reach of one API key: can it retrieve from a dataset owned by another user that is not team-shared? (cross-tenant canary)
2. Is there an undocumented endpoint to create an API key?
3. Does `user_default_llm` alone make a fresh user able to create a dataset and parse, with no UI step?
4. Measured RAM at idle and during ingest with Elasticsearch, on Docker Desktop/WSL2; the WSL2 `vm.max_map_count` procedure.
5. Is ClickHouse required by default in 1.1.0? What does "standalone single-process mode" drop?
6. Exact JSON of `positions` and `metadata_condition.conditions`.
7. Which advisories are fixed in v1.1.0.

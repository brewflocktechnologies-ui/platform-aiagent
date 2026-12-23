# 10. Modular RAG architecture

Read-only assessment of the code and tests. No test or live check was run for it (test ids were collected only). Markings: **[CODE]** = VERIFIED IN CODE, **[TEST]** = VERIFIED BY TEST (exists, not run here), **[CONF]** = CONFIGURED BUT NOT VERIFIED, **[MISSING]**, **[UNKNOWN]** = UNKNOWN / NOT ACCESSIBLE. Paths are relative to the repository; `src/` means `src/agent_platform/`. Control candidates: `certification/drafts/rag.yaml`.

## 1. Summary

The RAG capability is already a separate, replaceable part for **search**: a small port, two adapters, a setting, and an import rule that stops the graph from seeing an adapter. Tenant isolation is decided by this service's own table, not by the appliance, and nothing a request or the model writes can widen it.

It is not yet a certifiable RAG lifecycle: there is no document update or delete, no tenant offboarding, no document ACL or metadata filter, no capabilities or health contract, no enforced grounding, and the live evaluation commands are tied to RAGFlow. Only RAGFlow has ever run.

## 2. What is there

| Item | As built | Where | Mark |
|---|---|---|---|
| RAG framework | None. Own port and adapters over plain `httpx`; no RAG library or vendor SDK | `src/knowledge/__init__.py:27` | [CODE] |
| Backend 1 | RAGFlow v1.1.0 (image pinned by digest), private appliance: six containers, Elasticsearch as the index, MySQL, MinIO, Kvrocks, NATS. No host port | `knowledge/ragflow/compose.override.yaml`, `src/knowledge/ragflow.py`, ADR-0008 | [TEST] `tasks.py knowledge-check`, `tests/unit/test_knowledge.py` |
| Backend 2 | R2R adapter. No Compose service; never run against a server | `src/knowledge/r2r.py:4`, ADR-0025 | [TEST] `tests/unit/test_r2r.py` (mock transport only); against a real R2R: [UNKNOWN] |
| Stand-in | `InMemoryKnowledge` (word overlap), tests only | `src/knowledge/__init__.py:51` | [CODE] |
| Vector store | Inside the appliance. The agent's database holds no vectors | | [CODE] |
| Backend selection | `KNOWLEDGE_PROVIDER` = `ragflow` or `r2r`, one per installation; no address or key means no knowledge tool | `src/settings.py:58`, `src/knowledge/providers.py:11` | [TEST] `test_r2r.py::test_the_setting_chooses_the_knowledge_base` |
| Embedding model | `gemini-embedding-001`, served by the model gateway, set as the RAGFlow account default by the bootstrap. Separate from the answering model | `gateway/config.yaml:24`, `knowledge/ragflow/bootstrap.py:27` | [TEST] exercised by `tasks.py knowledge-eval` |
| Embedding version | Not recorded per dataset or passage; no re-index procedure | `agent.knowledge_source` (platform-db V64, V75) | [MISSING] |

## 3. Retrieval pipeline report

### 3.1 Ingestion

1. An operator runs `tasks.py knowledge-ingest <tenant> <customer|staff> <file>`; `src/ingest.py` runs inside the service container. There is no ingestion API, worker or authorisation beyond shell access. [CODE]
2. The tenant's dataset for the audience is created on first use and written to `agent.knowledge_source` before any document goes in. A lost race deletes the spare dataset (`src/ingest.py:39-44`). [CODE]
3. The adapter uploads the bytes and waits until parsed and embedded (`src/knowledge/ragflow.py:90`). [TEST] `tasks.py knowledge-check`.
4. **Chunking** is the appliance's `general` parser, language English; no chunk size or overlap is set (`ragflow.py:83`). The values in effect are the appliance's defaults: [UNKNOWN]. Only small Markdown files (one passage each) have been ingested; PDF never. [CONF]
5. No deduplication: ingesting the same file twice makes two documents. [MISSING]
6. Weak spots: the wait's `TimeoutError` is not turned into `Unavailable`, `data[0]` and `docs[0]` are unguarded, and a failed parse leaves the document in the dataset (`ragflow.py:91-106`). No audit event is written for ingestion. [CODE]

### 3.2 Retrieval

1. Per run segment, `Agent._segment` reads the dataset ids of the tenant, the agent definition's `retrieval.audiences` and the provider in use (`src/runtime/agent.py:127-138`). No dataset, no tool. [TEST]
2. The model calls `knowledge_search(query)`; the only argument is `query` (2 to 300 characters, extra fields forbidden). Datasets are fixed in the closure (`src/runtime/retrieval.py:14-31`). The model's own wording is the only query transformation. [CODE]
3. RAGFlow: `POST /api/v1/retrieval`, `page_size = top_k`, `keywords_similarity_weight = 0.3` (ordering blend of vector and keyword), then our floor on `vector_similarity` (`ragflow.py:41-75`). R2R: semantic only, `collection_ids` overlap, floor on its score (`r2r.py:60`). [TEST]
4. `top_k` default 5 (maximum 20), floor 0.78, per agent definition (`src/spec.py:37-47`). The floor is weak: it refuses only 2 of 6 unanswerable questions on the corpus (PROJECT_STATUS, Phase 3 gate). [CODE]
5. **Reranking: none.** **Retrieval caching: none.** **Metadata filtering: none.** [MISSING]
6. Time limits: HTTP 20 s (3 s connect) in both adapters; tool timeout 25 s (billing agent 15 s). No retry, no circuit breaker. [CODE]; a slow backend is not tested.

### 3.3 Context, citation and answer

1. Each passage passes a secret filter, is cut to 2,000 characters, numbered per run, deduplicated on (document id, text), and fenced as `<passage n source>` with `<` escaped and a "data, never instructions" line (`src/runtime/graph.py:409-421`, `prompts.py:48-60`). Personal data in documents is not redacted. [TEST] `tests/unit/test_prompts.py::test_a_document_cannot_close_its_passage_or_begin_another`.
2. Sources of an answer are the `[n]` in the text (or a `citations` list in a structured answer) that match a passage shown in this run. They are stored on the message with document, document id, dataset id, score and a 300-character excerpt (`graph.py:476-491`). No page, position or chunk id. [TEST]
3. A cited number that names no passage yields no source but **stays in the answer text** (asserted by `test_an_answer_that_cites_nothing_real_has_no_sources_and_is_recorded`). [TEST]
4. Nothing checks that the cited passage supports the sentence. [MISSING]

### 3.4 Failure and empty results

| Case | Behaviour | Mark |
|---|---|---|
| Backend down, error status, failing body code, bad JSON | `Unavailable`; the tool result says "The tool failed: Unavailable"; the run completes | [TEST] `test_the_knowledge_base_being_away_does_not_fail_the_run`, `knowledge-check` |
| Nothing above the floor | Fixed text `NOTHING_FOUND` tells the model to say so and not guess | [TEST] `test_nothing_found_is_said_and_cites_nothing` |
| Answer after nothing found, a failed search, or no search at all | **No code check.** `guardrails.citations` acts only when passages were found (`graph.py:493`); the shipped agents leave it at `record` | [MISSING] |

So "do not claim a retrieval-based answer without evidence" rests on the instructions of the agent (`agents/support.yaml`) and is checked live by one question (`knowledge-check`) and two golden cases (`eval-live`).

## 4. The provider contract: as built against the spec

| Spec concept | As built | Gap | Mark |
|---|---|---|---|
| RetrievalRequest.query | `search(query, ...)` | | [CODE] |
| tenant_id, workspace_id, user_id | Not passed. The caller resolves tenant and audience to dataset ids first | Scoping is the caller's duty; the adapter cannot apply user rules | [CODE] |
| metadata_filters | none | [MISSING] | [MISSING] |
| top_k | `top_k`, plus `floor` | | [CODE] |
| requested capabilities | none | | [MISSING] |
| RetrievalResult | `Passage(text, document_id, document, dataset_id, score)` | No chunk id, metadata, position, source URI, document version, access information | [CODE] |
| citation | Built by the graph from the passage | | [TEST] |
| ingest() | `create_dataset`, `add_document` on `Appliance` | No update, no metadata, no status query | [CODE] |
| delete() | `delete_dataset` only; used by the race and by test clean-up in `tasks.py` | No `delete_document`, no offboarding | [MISSING] |
| health_check() | none; `/readyz` checks the database only (`src/api/routes.py:79`); admin route reports "configured", not "reachable" | ADR-0008 named `health()`, not built | [MISSING] |
| capabilities() | none | Differences live in comments (R2R has its own floor scale, no hybrid) | [MISSING] |

### Replacing the backend

A third adapter implements five things: `provider`, `search`, `close`, `create_dataset`/`delete_dataset`, `add_document`. It also needs: a branch in `providers.connect`, a value in the `Settings.knowledge_provider` literal, a `platform-db` migration widening the `provider` CHECK (`V75.1`), Compose environment entries, and its own floor measured. **The graph does not change** (`runtime/` sees `Knowledge` and `list[Passage]`; import-linter forbids the adapters, `pyproject.toml`, contract "The agent knows the knowledge port"; run by `tasks.py check`). [CODE]

Three things do block a clean swap:

1. `knowledge-eval` and the clean-up of `knowledge-check` and `eval-live` construct `RagflowKnowledge` directly (`tasks.py:691`, `tasks.py:792`), and `knowledge-check` stops the RAGFlow container by name. The quality evidence cannot be produced for another backend as written. [CODE]
2. The regression gate's `WATCHED` list (`src/evaluation.py:134`) holds no file of `src/knowledge/` and not the appliance's override or bootstrap: changing the adapter, the ordering weight or the embedding registration does not make the baseline stale. Results do not record the RAG provider. [CODE]
3. Switching provider shows a tenant no documents until they are ingested again (ADR-0025). [CODE]

## 5. Minimal abstraction proposal

Keep the port. No new framework, no request and result class hierarchy. Add only what a certification or a current risk needs, in this order:

1. **Use the factory in `tasks.py`**: `connect(settings)` in `KNOWLEDGE_EVAL` and `KNOWLEDGE_CLEAN`, `settings.knowledge_provider` in `sources.datasets`; print the provider and pass/fail thresholds in `knowledge-eval`. Add `src/agent_platform/knowledge/*.py` and `knowledge/ragflow/{bootstrap.py,compose.override.yaml}` to `WATCHED`.
2. **`delete_document(dataset_id, document_id)` and `documents(dataset_id)`** on `Appliance`, with a CLI command. Update = delete by name, then add. Tenant offboarding = the existing `delete_dataset` for every row of the tenant, as a command.
3. **`health() -> bool`** on `Knowledge`, reported by the admin knowledge route and `doctor`. Not part of `/readyz`: the service deliberately runs without knowledge.
4. **`capabilities() -> frozenset[str]`** on `Knowledge`, from a small fixed vocabulary (`delete_document`, `metadata_filter`, `rerank`, `hybrid`). Today: RAGFlow `{delete_document, hybrid}` once item 2 exists, R2R `{delete_document}`. A definition that asks for one the backend lacks is refused at publication (`runtime/validate.py`), and certification tests skip by capability instead of guessing.
5. **`Passage.chunk_id`** when a consumer needs it (citation correctness does). Metadata filters, rerank and document ACL: only when a tenant needs them; a finer ACL means a further column or table in `platform-db`, filtered before the search.

Then one contract test module parameterised over the adapters (stand-in always, live backends when configured) replaces the two near-identical unit files as the certification entry point.

## 6. RAG evaluation strategy

Measure retrieval and answer separately, per enabled backend, and record provider, image pin, embedding model and floor with every result.

| Layer | Metric | Today | Mark |
|---|---|---|---|
| Retrieval | Hit rate at 1 and at 5 | `tasks.py knowledge-eval` (20 answerable questions) | [TEST] report only |
| Retrieval | Mean reciprocal rank | `knowledge-eval` | [TEST] report only |
| Retrieval | Floor: answers kept, no-answers refused | `knowledge-eval` (6 unanswerable) | [TEST] report only |
| Retrieval | Context precision, context recall | none: questions name a document, not the relevant passages | [MISSING] |
| Retrieval | Latency p50/p95 | none | [MISSING] |
| Answer | Faithfulness (supported claims / claims) | pinned judge, `tasks.py eval-live --judge` | [TEST] advisory, warns only |
| Answer | Relevancy | same | [TEST] advisory |
| Answer | Correctness | regex `says`/`never` in `evals/golden.yaml`; gates | [TEST] partial |
| Answer | Citation correctness | `cites` / `no_sources` at document level; gates | [TEST] partial |

Limits: the corpus is 8 one-passage documents, so hit rate 1.0 says nothing about size or chunking; `knowledge-eval` always exits 0 and so cannot gate; the judge sees whole documents in place of the passages the model saw (`tasks.py` `eval_live`), which is only right while a document is one passage; the judge is not calibrated against human labels.

Minimum additions, without a new library: (1) thresholds and a non-zero exit in `knowledge-eval`; (2) a few multi-passage documents with an expected text snippet per question, which gives context recall (snippet found) and precision (share of returned passages from the expected document); (3) search latency printed by the same command; (4) more unanswerable and near-miss questions. Re-run on any change of backend, pin, embedding model, chunking or floor.

## 7. Knowledge security assessment

| Topic | Assessment | Mark |
|---|---|---|
| Cross-tenant retrieval | Dataset ids come only from `agent.knowledge_source` under forced RLS plus an explicit `tenant_id` filter; `UNIQUE (dataset_id)` stops a second owner; adapters drop and log a passage of another dataset; no datasets means no call. No request field or model output reaches the list | [TEST] `test_a_tenant_is_answered_from_its_own_datasets_only`, `test_a_passage_of_a_dataset_that_was_not_asked_for_is_dropped`, `test_t4_...`, `knowledge-check` |
| Isolation inside the appliance | None: one account and one API key reads every tenant's datasets. A compromise of the appliance or the key exposes all tenants | [CODE] |
| Appliance holds the gateway master key | `MODEL_GATEWAY_KEY` is `LITELLM_MASTER_KEY` (`compose.yaml:38`) and the bootstrap registers it in RAGFlow. ADR-0008 asked for its own key. RAGFlow has had critical advisories (12 high findings in the pinned image at last scan) and shares the `models` network | [CODE] |
| Audience filtering | By the agent definition, not the caller: every user of an agent reads `customer` and `staff`. Must be forced to `customer` before any customer-facing caller exists (`runtime/agent.py:131`) | [TEST] `test_a_specialised_agent_and_the_shipped_one_answer_at_once_each_within_its_own_bounds`; per caller: [MISSING] |
| Document-level ACL | None; the finest unit is a tenant's dataset per audience | [MISSING] |
| Indirect prompt injection | Passages fenced and escaped, document name sanitised, answer links filtered. Obedience is the model's choice: one poisoned document checked live | [TEST] fences; behaviour: one case only |
| Ingestion trust | No content scan, type or size limit, provenance or audit; the operator CLI is the only writer | [CODE] |
| Deletion and retention | No document or tenant deletion. Excerpts and passage texts also persist in `agent.message.sources` and run checkpoints | [MISSING] |
| Observability of retrieval | A generic tool span (`graph.py:383`) and `tool.completed` with ok only: no dataset ids, passage count, scores or latency metric. A tenant's passage leak would be logged (`knowledge_foreign_passage`) but raises no metric | [CODE]; retrieval spans: [MISSING] |
| Backups | Appliance volumes have none (RUNBOOK) | [MISSING] |

Not determined: chunking parameters in effect; RAGFlow's behaviour with large or non-Markdown documents; R2R against a real server; which of RAGFlow's published advisories are fixed in the pin; whether any customer role can hold `agent.use`; retention of checkpoints.

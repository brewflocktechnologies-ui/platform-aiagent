# ADR-0008: RAGFlow as an internal appliance behind a knowledge port

Status: Accepted; hands-on checks done 2026-12-19 (see "As built")

## Context

RAGFlow is mandated as the knowledge platform. Research (findings 02):

- v1.1.0 (7 Dec 2026), Apache-2.0. Version 1.0 was a rewrite in Go; five releases in ten weeks.
- Its official Compose brings MySQL 8, Elasticsearch 8, NATS, Kvrocks and an object store. PostgreSQL cannot replace MySQL. About 4 cores, 16 GB RAM, 50 GB disk.
- A Community Edition API key acts as its whole user; there is no per-dataset scope. Key creation is documented as UI-only.
- Eight published security advisories, five critical.
- No embedding model in the image.
- Graph and tree features are ingestion-time templates with model cost; the retrieval endpoint gives no multi-hop.
- The Python SDK requires Python 3.13 exactly and trails the HTTP API.

## Decision

1. **Appliance.** RAGFlow runs from its own official Compose files at a pinned tag, as a separate Compose project in the `knowledge` profile. Its MySQL, Elasticsearch, NATS, Kvrocks and object store are its private internals: not shared, not exposed, not counted as "a second copy" of platform services. Only the RAGFlow API port joins the agent's network. Nothing of RAGFlow is routed through the public gateway; its admin UI is reached over a tunnel.
2. **Port.** The agent depends on `KnowledgePort`, never on RAGFlow types:
   `search(query, scope, top_k, filters) -> list[Passage]`, `get_document(scope, id)`, `health()`. Every operation takes the scope; `get_document` checks that the document's dataset is in the caller's scope before returning anything.
   A `Passage` carries text, document id and name, position, retrieval score, dataset id, and the scope that was applied.
3. **Adapter.** `RagflowKnowledge` calls the HTTP API with `httpx`. No SDK. It treats a 200 response with a failing body code as an error.
4. **Tenant isolation is ours.** One dataset (or more) per tenant under one service account. A table maps tenant to dataset ids, each with an audience (`customer`, `staff`): that is the knowledge-base permission of v1, resolved from the caller's roles. Finer permissions per document are deferred until a tenant needs them. The adapter takes dataset ids only from that table, and drops and reports any returned passage whose dataset id is not in it. A canary test proves no cross-tenant hit.
5. **Scores are not correctness.** A score below the configured floor means "no evidence"; the agent then says it does not know or escalates.
6. **Only datasets, documents and retrieval are used.** RAGFlow's chat, agent and MCP endpoints are not called.
7. **RAGFlow's own model calls go through the gateway.** It needs an embedding model and a reranker, and its image ships neither. Its model provider is configured as the LiteLLM proxy with RAGFlow's own gateway key, so no provider key sits in RAGFlow and its spend appears in the gateway's logs under that key. It is reported as ingestion and retrieval cost per day; it is not reserved per tenant in the ledger, because RAGFlow does not tell us which tenant a call was for. Recorded as a limitation of cost attribution. A local embedding container is the alternative if this cannot be configured headlessly.
8. **No GraphRAG in v1.** Hybrid search with a reranker is the baseline. Entry condition for graph retrieval: labelled multi-hop questions in the golden set that the baseline measurably fails.
9. **A second implementation, `InMemoryKnowledge`, exists for tests** so the suite does not need 16 GB of RAGFlow.

## Alternatives

| Option | Why not |
|---|---|
| One RAGFlow user and key per tenant | Key creation cannot be automated as documented |
| One RAGFlow deployment per tenant | Cost; nothing in v1 needs it. Stays the answer for a regulated tenant |
| Reuse the hybrid search already built in `AI\standalone-agent` (pgvector plus full text) | Lighter and tenant-safe by row-level security, but the brief mandates RAGFlow. It is the fallback if RAGFlow fails the hands-on checks, as a second adapter behind the same port |

## Consequences

- The `knowledge` profile roughly doubles the memory a developer machine needs. The `core` profile runs without it.
- Upgrades are deliberate: read release notes, re-run the retrieval evaluation, then move the pin.
- Elasticsearch needs `vm.max_map_count` raised. RAGFlow asks for at least 262144 and Elastic recommends 1048576; we set 1048576, which satisfies both.
- Open hands-on checks for Phase 3: headless bootstrap of the service account and key; whether default model configuration removes the UI step; which advisories are fixed in the pinned tag; exact shape of positions and metadata filters; measured memory.

## As built (Phase 3, 2026-12-19)

Hands-on checks, on v1.1.0:

| Check | Result |
|---|---|
| Headless bootstrap of the service account and key | **Possible.** The admin API (port 9381) creates the account; `POST /api/v1/system/keys` with the account's session creates the key. Neither is in the vendor's documentation; both were read from its router source and are used by `knowledge/ragflow/bootstrap.py`. An upgrade must re-check them |
| Default model configuration without the UI | **Possible**, same way: provider `OpenAI-API-Compatible`, an instance pointing at our gateway, `PATCH /api/v1/models/default` |
| Model calls through the gateway (decision 7) | **Done** for embeddings (`voyage-4` of Voyage AI since 2026-12-23, `gemini-embedding-001` before). No reranker is used. RAGFlow holds the gateway's one key, because the gateway has no database for per-caller keys yet (ADR-0012) |
| Advisories in the pinned tag | Image scan (Trivy, fixable, HIGH and CRITICAL): 0 critical, 12 high. The eight published advisories were not matched one by one |
| Shape of positions | Empty for Markdown. PDF was not ingested |
| Metadata filters | Not used: not checked |
| Memory | 2.5 GiB for its six containers with Elasticsearch held to a 1 GiB heap (the vendor's default limit is 8 GB per container) |

Differences from the decision:

- **What it starts.** v1.1.0 no longer brings Redis or a queue of its own making: MySQL, Elasticsearch, MinIO, Kvrocks and NATS. Its ClickHouse is optional and not started.
- **The vendor's files publish 80, 443, 3306, 4222, 6379, 9000 and more on the host**, several of which the platform uses. Our override removes every one (`ports: !reset []`).
- **Its sign-in wants passwords encrypted with a key pair that ships in its image**, private key included. That is a format, not protection; it is one more reason the appliance is on no route.
- **The documentation is behind the API**: a document's state is `ingestion_status: COMPLETED`, not `run: DONE`.
- **Decision 5, the score floor, is weaker than planned.** RAGFlow's blended score did not tell a right passage from a near miss on our corpus (right documents from 0.55, unanswerable questions up to 0.58). The floor is therefore on vector similarity alone (0.78), which only cuts clear noise. Order uses RAGFlow's blend with keyword weight 0.3, which ranked 20 of 20 right documents first against 19 with its default. Whether a passage answers the question is left to the model, and checked live.
- **Search is a tool the model calls**, not a step before every answer: a greeting costs no search, and passages arrive as a fenced tool result, never in the system prompt.
- **One dataset per tenant and audience**, created on first ingestion; the table refuses a dataset to a second tenant.
- `get_document` and `health` of the port are not built: nothing uses them yet.

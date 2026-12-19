# ADR-0008: RAGFlow as an internal appliance behind a knowledge port

Status: Accepted; hands-on checks open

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

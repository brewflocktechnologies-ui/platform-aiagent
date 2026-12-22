# ADR-0025: A second knowledge base behind the port (R2R)

Status: Accepted (PRODUCTOPS-52), **adapter not yet run against a server**. Builds on ADR-0008.

## Context

RAGFlow is a 2.5 GB appliance. ADR-0008 put it behind the port `knowledge.Knowledge` so that it could be
replaced; nothing had yet used that. R2R (SciPhi) is the candidate: lighter, an HTTP API, collections
that map onto our datasets.

## Decision

1. `KNOWLEDGE_PROVIDER` (`ragflow`, the default, or `r2r`) chooses the knowledge base of an installation.
   `knowledge/providers.connect` is the only place that names an adapter; the agent, tools and models may
   import neither adapter nor the factory (import rule).
2. `knowledge/r2r.py`: chunk search at `POST /v3/retrieval/search`, semantic only, filtered by
   `collection_ids` overlapping the tenant's datasets; a passage of a collection that was not asked for is
   dropped and logged, as with RAGFlow. No answer is asked of R2R.
3. Ingestion is on the port too (`knowledge.Appliance`: `create_dataset`, `delete_dataset`,
   `add_document`), and `knowledge-ingest` uses whichever knowledge base is configured.
4. `agent.knowledge_source.provider`: a dataset belongs to the knowledge base it was made in, a search
   reads only the datasets of the one in use, and a tenant has one dataset per audience in each. Switching
   provider therefore shows a tenant no documents until they are ingested again: nothing is copied.
5. The evidence floor is per knowledge base: `R2R_SCORE_FLOOR` replaces every agent's floor when set. R2R's
   score is 1 - cosine distance, another scale than RAGFlow's.

## Consequences and what is not known

- Written from R2R's source (main, 2026-12-22), since its documentation pages did not load. Unit-tested
  against a transport that answers as that source says. **No R2R server has been started**: the response
  of document upload, the API-key header (sent as a bearer token) and the score scale are unverified, and
  the floor is untuned. Before use: start R2R, ingest `evals/knowledge`, run `knowledge-eval` and
  `knowledge-check` with `KNOWLEDGE_PROVIDER=r2r`, and set the floor from what they measure.
- There is no Compose service for R2R here: `R2R_URL` points at one that is run elsewhere.
- `knowledge-up`, `knowledge-eval` and `knowledge-check` still set up and name RAGFlow.

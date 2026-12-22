# ADR-0022: A specialised agent, and whose documents it reads

Status: Accepted (PRODUCTOPS-52)

## Context

ADR-0020 and ADR-0021 let a tenant make an agent of its own. Nothing yet showed a specialised agent
answering beside the shipped one in the same process, and both read the same documents: every agent
searched all of a tenant's knowledge.

## Decision

- **`retrieval.audiences`** in a definition: `customer`, `staff` or both (the default, as before). A run
  searches the tenant's datasets of those audiences only. The datasets stay the tenant's own rows in
  `agent.knowledge_source`; a definition names an audience, never a dataset, so nothing in it can point
  at another tenant's documents.
- **`agents/examples/billing.yaml`** is a specialised agent as a tenant would make it: the shipped agent
  narrowed to two tools, customer documents, three passages, its own instructions, limits, sampling and
  wording. It is a definition only; the registry gives name and version.
- **A golden case may name its agent** (`agent: billing` in `evals/golden.yaml`): the test publishes
  that definition for the case's tenant and asks it. The same words asked of the shipped agent do
  something else, and that difference is what the cases hold.
- **The proof** is `test_a_specialised_agent_and_the_shipped_one_answer_at_once_each_within_its_own_bounds`:
  six runs of two agents queued together and executed by one instance, each with its own tools,
  documents and passage count, and each recording the version that answered.

## Consequences

- No schema change. A tenant still has at most one dataset per audience, so two agents cannot yet read
  two different sets of customer documents: that needs `agent.knowledge_source` to hold several named
  sources (a `platform-db` change) and is the next step for knowledge, with the R2R adapter.
- An audience is the agent's bound, not the caller's. When a customer-facing caller exists (the chat
  widget), it must be held to `customer` whatever the agent's definition says.
- Cases that name an agent run on the mock model only: `eval-live` leaves them out and says so.
- Memory and budgets are still shared by a tenant's agents (ADR-0020).

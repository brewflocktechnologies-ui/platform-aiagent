# Architecture decision records

The shared decision log. One file per decision: context, decision, alternatives, consequences. A decision is changed by a new ADR that supersedes the old one, not by editing history.

| # | Decision | Status | Changes the PRD or brief? |
|---|---|---|---|
| [0001](0001-single-agent-explicit-graph.md) | One agent as our own LangGraph state graph; limits are ours | Accepted | PRD's ten-step loop becomes eight nodes; "verify" is deterministic |
| [0002](0002-deployment-mode.md) | Run inside the platform stack; no own Postgres, proxy or metrics stack | Accepted by the owner, 2026-12-19 | Brief §6, §10, §13 |
| [0003](0003-one-package-enforced-boundaries.md) | One package, import rules enforced | Accepted | Brief §15 (fourteen packages); PRD "independent services" |
| [0004](0004-schema-ownership.md) | Schema through `platform-db`; psycopg 3; no ORM, no Alembic | Accepted (follows 0002) | Brief §6 |
| [0005](0005-checkpoint-tenancy-and-durability.md) | Checkpoints in their own schema, reached only through tenant-checked conversations | Accepted; spike open | Adds what the PRD lacks |
| [0006](0006-no-worker-lease-and-sweep.md) | No worker or queue; lease, epoch and a work index | Accepted (revised) | PRD §10 (queue, workers) |
| [0007](0007-sse-from-stored-events.md) | SSE, read from stored run events | Accepted | Brief §11 asks for this ADR |
| [0008](0008-ragflow-as-internal-appliance.md) | RAGFlow as an internal appliance; isolation in our adapter; no GraphRAG | Accepted; checks open | PRD §08 (pilot and shortlist) |
| [0009](0009-mcp-client.md) | MCP through the official SDK into our registry; definitions pinned by hash | Accepted | Promoted from PRD P1 |
| [0010](0010-business-tools-port.md) | Business tools behind a port; seeded data in v1 | Accepted | PRD's Spring source of truth deferred |
| [0011](0011-human-approval.md) | Approval bound to the exact action; ticket creation needs it | Accepted (revised) | `ticket.create` and `memory.write` (PRD class R1) now need a human; handing off to a human does not |
| [0012](0012-model-gateway.md) | LiteLLM proxy as the only route to providers; the agent owns retries and fallback | Accepted (revised) | Brief cost section |
| [0013](0013-budget-ledger.md) | Budget ledger: reserve, call, reconcile | Accepted | Promoted from PRD P1 |
| [0014](0014-authentication.md) | Keycloak tokens; tenant by `X-Tenant-ID` and membership; platform permissions; console behind the BFF | Accepted (revised in Phase 1 to the platform's way) | Fills PRD gap |
| [0015](0015-memory-in-postgres.md) | Memory as plain tables; no vector store, no LangMem | Accepted | PRD's Graphiti option deferred |
| [0016](0016-observability.md) | Langfuse for agent traces; OpenTelemetry to the platform stack | Accepted | Brief §6 (own Prometheus, Grafana) |
| [0017](0017-console-without-framework.md) | Console in plain HTML, CSS, JavaScript | Accepted | Fills PRD gap |
| [0018](0018-evaluation.md) | Deterministic graders gate; judges advise | Accepted | PRD's calibrated judge deferred |
| [0019](0019-toolchain.md) | Toolchain and library choices | Accepted | — |
| [0020](0020-agent-registry.md) | Agent registry: a tenant's own agents, immutable versions, aliases | Accepted | — |
| [0021](0021-definition-completeness.md) | Sampling, answer shape, per-agent tool approval, wording; the catalogue | Accepted | — |
| [0022](0022-specialised-agent.md) | A specialised agent beside the shipped one; whose documents an agent reads | Accepted | — |
| [0023](0023-regression-gate.md) | Regression gate: baseline, fingerprint in CI, an advisory judge | Accepted | — |
| [0024](0024-tenant-provider-keys.md) | Claude; a tenant's own provider key, kept by the gateway | Accepted | — |
| [0025](0025-knowledge-provider.md) | A second knowledge base behind the port (R2R); datasets per provider | Accepted, adapter not run against a server | — |
| [0026](0026-guardrails-observability-admin.md) | An agent's own checks; traces without Langfuse, latency figures; read-only routes for an administrator | Accepted | — |
| [0027](0027-certification-engine.md) | Certification: controls that cite evidence, profiles, levels, a recorded status per agent | Accepted | — |

"Accepted" means accepted by the Phase 0 architecture review, not yet proven by implementation. "Revised" means changed in response to the independent review recorded in `docs/PROJECT_STATUS.md`.

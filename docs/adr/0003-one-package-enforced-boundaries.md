# ADR-0003: One Python package with enforced module boundaries

Status: Accepted

## Context

The brief suggests fourteen packages under `packages/` and also says not to create packages without real responsibilities. The PRD says brain, hands and session are "independent services" and, elsewhere, that they may be deployed together. Research (findings 05): a uv workspace gives no import isolation, still has one lockfile, and adds a `pyproject.toml` per package; import-linter enforces dependency rules inside one package.

## Decision

One deployable, one package `agent_platform`, with subpackages as the modules and import-linter contracts checked in CI:

```
src/agent_platform/
  spec/         AgentSpec schema and loader
  prompts/      versioned prompt parts, Langfuse lookup with local fallback
  runtime/      graph, state, nodes, limits, context assembly
  models/       model profiles, routing, client, usage normalisation
  cost/         price table, metering, budget ledger
  tools/        registry, executor, native tools
  mcp_adapter/  MCP discovery, pinning, call
  knowledge/    KnowledgePort, RAGFlow adapter, in-memory adapter
  memory/       conversation, episodic, semantic, procedural
  safety/       policy decisions, input and output checks, approvals
  persistence/  pool, tenant transaction, repositories
  observability/ logging, tracing, metrics
  api/          FastAPI app, auth, routes, streaming
  evaluation/   datasets, graders, runner
  admin/        command-line admin tasks
ui/             static console, no build step
```

Rules enforced: `runtime` imports ports, never adapters (`RagflowKnowledge`, MCP SDK, provider SDKs); only `models` talks to the gateway; only `api` imports FastAPI; `safety` and `cost` import nothing from `runtime`; nothing imports `api`.

Brain, hands and session are three interfaces in one process: `runtime` (brain), `tools` (hands), `persistence` plus the checkpointer (session).

## Alternatives

| Option | Why not |
|---|---|
| uv workspace of fourteen packages | Overhead with no isolation gained |
| Separate services for brain, tools, session | Distributed failure modes for one team and one node; nothing needs independent scaling yet |

## Consequences

A module is split into its own package or service only when something else must install or scale it separately. The seam is already there.

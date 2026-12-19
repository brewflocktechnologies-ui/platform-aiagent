# System architecture

Status: Phase 0 design, 2026-12-19. Nothing here is implemented. Decisions are in `docs/adr/`; this document shows how they fit together. It assumes ADR-0002 option A (platform member), which still needs the owner's decision.

## 1. Context

```mermaid
flowchart TB
  user[User / reviewer / admin<br/>browser console]
  svc[Other platform services]
  subgraph Platform stack - owned by platform-infra
    bff[platform-bff<br/>session, token kept server side]
    traefik[Traefik]
    kc[Keycloak]
    pg[(PostgreSQL 18)]
    obs[Alloy, Prometheus, Tempo, Loki, Grafana]
  end
  subgraph This repository
    api[agent-api<br/>FastAPI + LangGraph]
    gw[LiteLLM proxy]
    mcp[Local MCP server]
    subgraph Appliances, private internals
      rf[RAGFlow<br/>+ MySQL, Elasticsearch, NATS, Kvrocks, object store]
      rf -. embeddings, rerank .-> gw
      lf[Langfuse<br/>+ ClickHouse, Redis, object store]
    end
  end
  prov[Model providers]

  user --> traefik
  traefik -- "/ (console files)" --> api
  traefik -- "/bff" --> bff
  bff -- "/bff/agent → /api/v1" --> api
  svc --> traefik
  api -. verifies tokens .-> kc
  api --> pg
  api --> gw --> prov
  api --> rf
  api --> mcp
  api -. traces .-> lf
  api -. OTLP .-> obs
  gw --> pg
  lf --> pg
```

| Element | Owner | Role |
|---|---|---|
| agent-api | This repository | The only component with agent logic. Stateless process; one or more instances |
| LiteLLM proxy | This repository (container, pinned) | Holds provider keys; one endpoint for every provider. No retries or fallback of its own. Internal network only |
| Local MCP server | This repository | Two read-only demonstration tools |
| RAGFlow | Vendor appliance, pinned | Document parsing, indexing, retrieval. API reachable only by agent-api |
| Langfuse | Vendor appliance, pinned | Agent traces, prompts, datasets. UI through a Traefik route for operators |
| PostgreSQL | Platform | Schemas `agent`, `agent_memory`, `agent_checkpoint`; vendor databases `litellm`, `langfuse` |
| Traefik, Keycloak, BFF, observability stack | Platform | Gateway, identity, browser sessions, metrics, logs, traces |

## 2. Deployment view

```mermaid
flowchart LR
  subgraph net-platform [network platform-local, external]
    traefik
    pg[(postgres)]
    alloy
    api
    lfweb[langfuse-web]
  end
  subgraph net-agent [network agent-internal]
    api
    gw[litellm]
    mcp
    rfapi[ragflow]
    lfweb
  end
  subgraph net-ragflow [RAGFlow project network]
    rfapi --- rfint[mysql, es, nats, kvrocks, store]
  end
  subgraph net-langfuse [Langfuse project network]
    lfweb --- lfint[worker, clickhouse, redis, store]
  end
  gw --- pg
```

No container in this repository publishes a port. On `agent.platform.localhost` Traefik routes `/` to the console files served by agent-api and `/bff` to the BFF, which proxies API calls to agent-api; `/api/v1` itself has no public route. For operators, `langfuse.platform.localhost` goes to langfuse-web. LiteLLM and RAGFlow have no route.

### Compose profiles

| Profile | Starts | Needs | Memory to provision (estimate, findings 05) |
|---|---|---|---|
| `core` (default) | agent-api, local MCP server; mock model unless a gateway key is set; in-memory knowledge adapter | Platform stack running | 4 GB including the platform's share |
| `gateway` | LiteLLM proxy | A provider key | under 1 GB idle |
| `knowledge` | RAGFlow appliance | `vm.max_map_count` raised for Elasticsearch; the `gateway` profile, or a local embedding model | 16 GB |
| `observability` | Langfuse appliance (the platform's own `observability` profile supplies Grafana and the rest) | | 16 GB |
| `full` | All of the above | | about 32 GB, 8 vCPU, 200 GB disk |

Vendor stacks are included from their own directories at pinned tags, kept as close to upstream as possible, with resource limits added.

### Developer commands

`uv run tasks.py <command>` (a Makefile forwards to it): `setup`, `doctor`, `up`, `up-full`, `migrate`, `seed`, `test`, `test-e2e`, `eval`, `logs`, `down`, `clean`, `backup`, `restore`. `doctor` checks Docker, the platform stack, free memory against the chosen profile, and required settings. `migrate`, `backup` and `restore` call the platform stack's own scripts, because the database is the platform's.

### Single server

The same Compose files with a production override: images by digest, secrets as files, log rotation, restart policies, health checks, HTTPS at Traefik. Limits, stated plainly: one host is one failure domain; deploys restart the container (seconds of interruption, absorbed by run recovery and stream resume); backups are nightly dumps, so up to a day of data can be lost. The path to two agent-api instances needs no code change (ADR-0006, ADR-0007); high availability of PostgreSQL and the appliances is the platform's later work.

## 3. Request flow

```mermaid
sequenceDiagram
  autonumber
  participant C as Console
  participant A as agent-api
  participant DB as PostgreSQL
  participant G as Graph (task in agent-api)
  participant M as LiteLLM
  participant K as RAGFlow
  C->>A: POST /conversations/{id}/messages (Idempotency-Key)
  A->>A: verify token, build principal, rate limit, input checks
  A->>DB: resolve conversation under tenant; create run (one active per conversation)
  A-->>C: 202 run id
  C->>A: GET /conversations/{id}/events (Last-Event-ID)
  A->>G: start run, take lease
  G->>DB: checkpoint after each step
  G->>DB: reserve budget
  G->>M: model call (profile by task)
  M-->>G: answer or tool calls, usage
  G->>DB: settle budget, record invocation
  G->>K: kb.search through policy and adapter
  K-->>G: passages (checked against tenant datasets)
  G->>DB: run events (batched)
  DB-->>A: NOTIFY
  A-->>C: SSE events: deltas, tool activity, citations
  G->>DB: final message, audit, run completed
```

## 4. Approval flow

```mermaid
sequenceDiagram
  autonumber
  participant G as Graph
  participant DB as PostgreSQL
  participant R as Reviewer (console)
  participant A as agent-api
  G->>G: model requests ticket.create
  G->>DB: tool_policy: write approval row (action hash, expiry), audit
  G->>DB: await_approval: interrupt, checkpoint; run = waiting_approval
  Note over G,DB: process may restart here; nothing is lost
  R->>A: GET /approvals, then POST /approvals/{id}/approve
  A->>A: check role or ownership by approval mode, tenant, not the requester
  A->>DB: compare-and-set decision; insert resume work item
  DB-->>G: an instance claims the run (epoch + 1) and resumes
  G->>G: tool_policy again: arguments from the approval row, validated
  G->>DB: execute_tools: recompute hash, consume approval and create ticket in one transaction
  G->>DB: audit, events; continue to answer
```

## 5. State and where it lives

| State | Store | Lifetime |
|---|---|---|
| Conversations, messages, runs, run events | `agent` schema | Until deleted or retention |
| Graph checkpoints | `agent_checkpoint` schema, one thread per run | Deleted a few days after the run finishes, or with the conversation |
| Approvals, audit, tool executions, idempotency keys | `agent` schema | Audit kept longest; keys expire after a day |
| Budgets, balances, reservations, invocations, prices | `agent` schema | Invocations kept for reporting |
| Memory facts and episodes | `agent_memory` schema | Until expiry or deletion |
| Tenant to dataset map, MCP tool pins | `agent` schema | Configuration |
| Documents and indexes | RAGFlow | Rebuildable from source documents |
| Traces, datasets, prompt versions | Langfuse | Valuable, not authoritative |
| AgentSpec, prompts (fallback), procedures, price seed, golden dataset | Repository | Versioned with the release |

Business records, memory and checkpoints are three schemas with separate grants.

## 6. Failure behaviour

| Dependency down | Behaviour | Detected by |
|---|---|---|
| PostgreSQL | API returns 503; no run starts; running steps fail and are resumed by the sweep when it returns | Readiness |
| Model gateway or provider | The agent retries retryable errors, then falls back along the profile's chain; if all fail the run ends `failed`, retryable. An attempt with no usage reported is settled at its reserved amount and flagged, unless the provider confirmed no charge | Circuit breaker, metric |
| RAGFlow | `kb.search` returns a typed "unavailable"; the agent answers without knowledge and says so, or hands off | Circuit breaker |
| Langfuse | Tracing drops silently; runs unaffected; prompts fall back to repository versions | Metric on export failures |
| MCP server | Its tools are removed from the offered set for the run | Health check at discovery |
| An agent-api instance | Its leases expire; another instance, or the same one after restart, claims the runs through the work index and resumes them. A stale executor's writes are refused by the run epoch | Work index sweep |
| Budget tables unreachable | Model calls refused | Same as PostgreSQL |

## 7. Limits of this design

- The full stack needs about 32 GB of memory. Most development will run `core` with a mock model and an in-memory knowledge adapter, so dev and production differ; the integration and end-to-end suites must run against the real appliances before any release claim.
- Checkpoint isolation is in application code until the row-level-security spike is done (ADR-0005).
- LiteLLM and RAGFlow both have poor recent security records; they are kept off every route and pinned, and that depends on operational discipline.
- Three other repositories must change (database, infrastructure, BFF) before the system is complete. Until the BFF route exists the console cannot sign in.
- A conversation is paused while an approval is pending.
- RAGFlow's own model spend is visible per day, not per tenant.
- Cost figures have three sources; only the ledger is authoritative.

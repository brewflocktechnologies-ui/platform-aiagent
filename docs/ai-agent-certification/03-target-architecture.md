# 03. Target architecture

**Everything marked TARGET in this document is not built.** It describes what closes the gaps of `02-architecture-gap-analysis.md`. What exists today is in `docs/architecture/` and `docs/adr/`.

## Platform and specialised agent

The platform is certified once per release. Each agent is certified on top of it, and needs both reports.

| Concern | Platform (282 controls) | Specialised agent (18 controls) |
|---|---|---|
| Run lifecycle, graph, checkpoints, recovery | Owns and proves | Uses; cannot change |
| Model routing, budgets, provider keys | Owns | Chooses among offered profiles |
| Tools and approvals | Registry, ceilings, approval binding | Lists tools; may raise an approval, never lower it (ADR-0021) |
| Knowledge | Port, adapters, tenant separation | Names audiences, never a dataset (ADR-0022) |
| Identity and tenancy | Owns | Nothing |
| Evaluation | Graders, gate, engine | Golden cases on the mock and the real model |
| Purpose, owners, prohibited use | Platform manifest | `certification/agents/<id>.yaml` |
| Stop switch, retention, deletion | Owns | Is stopped or erased by it |

## Components

Dashed boxes and dashed lines are TARGET.

```mermaid
flowchart LR
    BFF[platform-bff] --> API[API]
    API --> RL[Run lifecycle]
    RL --> G[Graph]
    G --> R[Model router]
    R --> GW[Model gateway LiteLLM] --> P[Providers]
    G --> K[Knowledge port]
    K --> RF[RAGFlow adapter]
    K --> R2[R2R adapter]
    G --> M[Memory]
    G --> T[Tools and MCP]
    R --> L[Ledger]
    RL --> DB[(PostgreSQL, schema agent)]
    G --> TR[Tracing and metrics]
    CE[Certification engine] -.reads tests, probes, manifests.-> API
    STOP[Stop flags]:::t -.-> RL
    STOP -.-> T
    DL[Run deadline]:::t -.-> G
    CAP[Capability registry]:::t -.-> R
    CEIL[Platform ceiling]:::t -.-> L
    RET[Retention and deletion]:::t -.-> DB
    RET -.-> K
    classDef t stroke-dasharray: 5 5
```

New tables or columns belong to `platform-db` and merge before the code.

## Additions (all TARGET)

### Run control

| Addition | Where it goes | Closes |
|---|---|---|
| Kill switch for a tenant, an agent and the platform; admin cancel; disabled state checked at run start and before tools | Run lifecycle, graph node entry, before `Tool.transact`; flag in `platform-db` | G01-10, G12-09 |
| Maximum run duration | Limit checked at node entry and around graph execution | G01-07 |
| Timeouts for writing tools and SQL statements | `execute_tools`, database pool | G02-08, G04-07 |
| `recursion_limit` above the longest legal path | `runtime/agent.py` | G02-06 |
| Recorded decision on node retries | Graph | G02-07 |
| Database errors during streaming are not model errors | `models/router.py` | G02-09 |
| Graph and state version on the run; fail cleanly on mismatch; old-checkpoint resume test | Run lifecycle, `run.versions` | G02-14, G02-15, G10-10, G11-09 |
| Draining on shutdown: stop claiming, finish or release holds | `runtime/lifecycle.py` | G09-22 |
| Approval bound to tool name; repeated call id refused | `tool_policy` | G06-23 |
| Human handoff tool and a staff queue of failed runs | Tools (ADR-0011) | G01-05, G08-14, G03-10 |

### Models and providers

| Addition | Where it goes | Closes |
|---|---|---|
| Capability registry that refuses at publication | `agents/models.yaml`, `models/catalogue.py`, `runtime/validate.py` | G02-17, G03-15 |
| Honour the provider's retry delay on a rate-limit refusal, within the run's time limit | `models/router.py` | G08-29 |
| Jitter in retry backoff | `models/router.py` | G04-08 |
| Concurrency limit per provider | Router | G09-15 |
| A provider account sized for the load, or a second provider in the chain | Configuration, not code | G09-42 |
| Fail closed when a tenant key is recorded and the router is not keyed | `runtime/agent.py` | G06-07 |
| Narrow gateway keys: scoped key for the agent, embed-only key for RAGFlow, admin key for `models/vault.py` only | Model gateway, Compose | G11-18, G04-06 |
| Per-tenant provider allowlist | Publication check | G12-13 |

### Cost

| Addition | Where it goes | Closes |
|---|---|---|
| Platform-wide spending ceiling | Ledger balance scope (ADR-0013) | G06-03 |
| Embedding and judge calls metered or limited | Ingestion limits, RAGFlow's own gateway key | G06-04 |

### Data

| Addition | Where it goes | Closes |
|---|---|---|
| Secrets masked in every earlier turn, not only the newest | `precheck` | G06-27 |
| Redaction of logs and trace content | `observability/` | G10-25, G06-27 |
| Retention job for checkpoints, runs, events, messages | Background work | G05-08 |
| Delete a conversation and a user, checkpoint threads included | API, `platform-db` | G05-09 |
| Caller's audiences intersected with the agent's | `runtime/agent.py` | G07-07 |
| Document-level access control, or a recorded product limit | Document table in `platform-db`, filtered before search | G07-08 |
| Metadata filtering, declared as a capability | Knowledge port | G07-05 |
| Document delete, tenant offboarding, document update by replace | Knowledge port and a command | G12-15, G12-16 |
| `capabilities()` and `health()` on the knowledge port | `knowledge/` | G02-21 |

### Tools, load and fairness

| Addition | Where it goes | Closes |
|---|---|---|
| Breaker for knowledge and MCP, or recorded acceptance | Adapters | G04-09 |
| Limits on streams and other routes | API, gateway route in `platform-infra` | G04-10 |
| Reconciliation as a condition of any external write tool | Tool registry rule | G04-12 |
| Cheaper event-stream polling and a stream cap | `api/routes.py` | G09-17 |
| Per-tenant execution cap or round-robin claim | Run lifecycle | G09-23 |

### Observability, evaluation, governance

| Addition | Where it goes | Closes |
|---|---|---|
| Time to first token, tool, retrieval and database latency | `observability/metrics.py`, events | G09-04, G09-07, G09-08, G09-09 |
| Node spans and retrieval spans | `observability/tracing.py` | G10-13, G10-16 |
| Tool argument grader | `evaluation.py` | G03-08 |
| Judge reliability: human labels, other judge model, repeats | Evaluation process | G03-13 |
| Knowledge files in `evaluation.WATCHED`; provider in results | `evaluation.py` | G11-26 |
| Scheduled regression run | `.github/workflows/ci.yml` | G12-07 |

## What does not change

One explicit graph (ADR-0001), no queue broker (ADR-0006), the knowledge port (ADR-0025), one gateway (ADR-0012), one package with import rules (ADR-0003). No second agent, no inter-agent protocol: none is needed by any control.

## Certification engine

The engine exists (`certification/`, `04-certification-framework-design.md`). Two limits affect levels 4 and 5 and are described in `07-vps-cloud-certification-guide.md`, section "Limits today".

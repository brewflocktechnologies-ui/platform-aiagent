# Improved PRD: support agent platform, v1

Version 0.2, 2026-12-19. Supersedes nothing: the original stays in `inspirations/production_ai_agent_prd.html`. The reasons for each change are in `PRD_REVIEW.md` and the ADRs (`docs/adr/`).

## 1. Product

One AI support agent, serving several tenants, that understands a request, finds evidence in the tenant's knowledge, uses permitted tools, remembers what it is allowed to, asks a human before changing anything, recovers from failures, and is measured.

It is a reusable agent runtime with customer support as its first configuration.

### Goals

1. A user gets a grounded answer with sources, or an honest "I don't know" and a handoff.
2. No action happens that code did not authorise; no change to a business record or to memory without a human. Handing a conversation to a human needs no approval.
3. A run survives a restart and continues.
4. Every model call is metered, attributed and within budget.
5. Every change to prompts, tools or models is evaluated before release.

### Non-goals for v1

Multiple autonomous agents. Graph retrieval. Voice. Self-modifying prompts or policies. Kubernetes. High availability on one server. Real business systems behind the tools (seeded data; ADR-0010). A product-grade customer UI (the console is an operator surface; ADR-0017).

## 2. People and roles

| Role | Can |
|---|---|
| User (`agent:use`) | Converse, see own conversations and sources, give feedback, confirm own memory writes, list and delete own memory |
| Reviewer (`agent:approve`) | See and decide pending approvals in own tenant, not own requests |
| Admin (`agent:admin`) | In own tenant: read agent definition, prompts, tools, policy, evaluation results, health, tenant cost reports; retry failed runs; delete a user's memory |
| Platform admin (`agent:platform-admin`) | Across tenants: cost reports, budgets, release pin and per-tenant switch, MCP server approval |
| Service | Call the API with a client-credentials token |

Identity and tenant come from a verified Keycloak token (ADR-0014).

## 3. Functional requirements

Disposition against the original PRD: K kept, C changed, P promoted to must-have, N new, D deferred.

| Id | Requirement | Acceptance | Disp. | ADR |
|---|---|---|---|---|
| R-01 | **AgentSpec.** A validated, versioned document separate from code, with every field in §4 | Invalid spec stops startup with the field named; every run records spec, prompt and price versions | K (FR-01) | — |
| R-02 | **Bounded graph.** One agent as an explicit state graph | Limits on model calls, tool calls, tokens, cost, wall time, consecutive denials; each has a test that ends the run with a stated reason | C (FR-02) | 0001 |
| R-03 | **Tool registry.** Each tool declares name, description, input and output schema, authorisation, tenant scope, risk class, approval mode, timeout, retry policy, idempotency, audit | Seven native tools (§5). A tool call the policy denies never executes; denial is audited and returned to the model as a typed error | K (FR-03) | 0010 |
| R-04 | **Durable session.** Conversations and checkpoints in PostgreSQL | Kill the process mid-run; the run completes after restart with no duplicate side effect. Another tenant cannot reach the conversation | K (FR-04) | 0005, 0006 |
| R-05 | **Runtime safety layer.** Deterministic checks before input, before action, after output; fail closed | Threats T1 to T24 each have a passing test | K (FR-05) | threat model |
| R-06 | **Knowledge.** Retrieval through a vendor-neutral port, RAGFlow behind it | Answers from knowledge cite sources; below the evidence floor the agent says so; zero cross-tenant passages in the canary test; RAGFlow down gives a degraded answer, not an error | C (FR-06) | 0008 |
| R-07 | **Human approval.** Interrupt and resume, bound to the exact action | Approve, reject, edit, expire all work; approval survives restart; altered action or reused approval executes nothing | K (FR-07) | 0011 |
| R-08 | **Tracing.** Langfuse for runs, generations, retrieval and tools; OpenTelemetry for the service | A run shows in Langfuse with tenant, user, versions, usage and cost equal to the ledger; Langfuse down does not fail a run | K (FR-08) | 0016 |
| R-09 | **Evaluation gate.** Golden dataset with deterministic graders in CI | The thirteen scenario types of the brief exist as cases; a failing critical case fails the build | C (FR-09) | 0018 |
| R-10 | **Honest responses and handoff.** | The agent claims an action only after the tool confirmed it; a handoff carries summary, evidence and steps tried | K (FR-10) | — |
| R-11 | **Model routing.** Profiles `economy`, `balanced`, `reasoning`, `fallback`, chosen by task category | Classification and summarisation run on `economy`; a deliberately failed primary model falls back and the fallback is recorded | P (FR-11) | 0012 |
| R-12 | **Memory.** Five classes with ownership, provenance, versioning, expiry, deletion | A fact is written only through the confirmed tool; a user can list and delete; nothing crosses users or tenants; user text never becomes policy | P (FR-12) | 0015 |
| R-13 | **MCP.** Configured servers, discovery, schema validation, per-tool policy, timeouts, audit, allowlist | A local server's tools are discovered and one is called through the registry; a changed tool definition is disabled | P (FR-13) | 0009 |
| R-14 | **Improvement loop.** Feedback linked to traces; changes released by version and pinned per tenant | Feedback on a message appears on its trace; switching a tenant's pinned version changes behaviour and is audited | K (FR-14) | 0018 |
| R-15 | **Budgets.** Soft and hard limits per call, run, conversation, user, tenant, platform; daily and monthly; month-end forecast per tenant | Concurrent runs cannot exceed a hard limit; budget storage down refuses calls; a soft limit raises an event; the first call of a new period is not refused | P (FR-15) | 0013 |
| R-16 | **Metering.** Every model attempt recorded with tokens by category, cost, model, latency, fallback, versions, tenant, user, conversation, run, node, task | No invocation without a row; missing usage and unpriced models are flagged, never zero | N | 0013 |
| R-17 | **API.** Versioned REST with the endpoints in §6 | OpenAPI served; standard error body; correlation id on every response; idempotency on POSTs that create | N | 0007 |
| R-18 | **Console.** Chat workspace, run inspector, administration | The end-to-end browser test of the brief's eighteen steps passes | N | 0017 |
| R-19 | **Context assembly.** One function builds the model input from spec, user context, summary, recent turns, memory, retrieved passages, tool descriptions and policy within a token budget | Over budget, parts are dropped in a fixed order and the drop is recorded; untrusted parts are always fenced | N | 0001 |
| R-20 | **Prompts.** Versioned parts: system, persona, operating rules, tool guidance, retrieval rules, safety rules, output format | Prompts load from Langfuse with repository fallback; snapshot tests cover assembly | N | 0016 |
| R-21 | **Audit.** Insert-only record of decisions, approvals, tool executions, policy changes, admin actions | The service role cannot update or delete audit rows | N | threat model |
| R-22 | **Operations.** Health and readiness endpoints, structured logs, metrics, dashboards, alerts, backup and restore, runbook | Each failure in the brief's failure list has a test and a documented behaviour | N | 0016 |
| R-23 | Specialist subagents | Entry: single-agent evaluation shows a measured limit | D (FR-16) | 0001 |
| R-24 | Graph retrieval | Entry: labelled multi-hop cases the baseline fails | D (FR-17) | 0008 |
| R-25 | Temporal graph memory | Entry: a requirement that needs relationships over time | D (FR-18) | 0015 |
| R-26 | Voice and multimodal | Entry: a validated channel need | D (FR-19) | — |
| R-27 | Automated optimisation | Offline suggestions only, never automatic release | D (FR-20) | 0018 |

## 4. AgentSpec fields

Agent id, name, version, status, owner, purpose, persona, role, responsibilities, scope and out-of-scope topics, operating principles, allowed and disallowed actions, tool grants (a subset of the registry, with approval mode that may only be raised), model configuration (profile per task category, output token cap), memory configuration (which classes are read and written, retention), retrieval configuration (dataset selection rule, top-k, evidence floor, citations required), safety policy (input limits, redaction patterns, output rules), escalation policy (when to hand off), execution limits (model calls, tool calls, tokens, cost, wall time), evaluation criteria (dataset, gate).

The spec is a YAML file validated by a Pydantic model. Persona changes style only. The numeric limits in the original PRD (8 model calls, 6 tool calls, 45 seconds, 0.05 USD) are starting defaults, to be replaced by measured values.

## 5. Tools in v1

| Tool | Effect | Risk | Approval | Notes |
|---|---|---|---|---|
| `calc.evaluate` | None | R0 | none | Safe arithmetic parser, no `eval` |
| `time.now` | None | R0 | none | Tenant time zone from context |
| `kb.search` | Read | R0 | none | Through the knowledge port |
| `customer.lookup` | Read, personal data | R0 | none | Only the caller's own customer record unless the caller is staff; allowlisted fields |
| `ticket.status` | Read | R0 | none | Tickets the caller may see |
| `ticket.create` | Write | R1 | staff approval | Idempotent on approval id |
| `handoff.escalate` | Write, hands to a human | R1 | none | Idempotent per run; summary rendered by code from run state |
| `memory.write` | Write | R1 | user confirmation | Added to the brief's seven because memory writes must not be a model side effect |
| `mcp.local.*` | Read | R0 | none | Two demonstration tools from the local server |

R2 (high impact) and R3 (prohibited) classes exist in the policy and are tested with a fixture tool; no v1 tool is R2.

## 6. API

All under `/api/v1`, reached by browsers through the BFF (ADR-0014). Errors use one body: `code`, `message`, `correlation_id`, optional `details`.

| Method and path | Purpose | Role |
|---|---|---|
| `POST /conversations` | Create | use |
| `GET /conversations` | List own | use |
| `GET /conversations/{id}` | History, sources, run states | use (owner) |
| `DELETE /conversations/{id}` | Delete with its checkpoints and events | use (owner) |
| `POST /conversations/{id}/messages` | Start a run; 202 with run id; 409 if a run is running or waiting for approval; `Idempotency-Key` honoured | use (owner) |
| `GET /conversations/{id}/events` | Event stream, resumable | use (owner) |
| `POST /runs/{id}/cancel` | Cancel a run, or withdraw its pending action | use (owner) |
| `POST /messages/{id}/feedback` | Rating and comment | use (owner) |
| `GET /approvals` | Pending in tenant | approve |
| `GET /approvals/{id}` | The action as rendered by code, with conversation evidence | approve, or owner for user confirmation |
| `POST /approvals/{id}/approve`, `/reject`, `/edit` | Decide | approve (not the requester), or owner for user confirmation |
| `GET`, `DELETE /memory/facts`, `/memory/episodes` | Own memory | use |
| `GET /agent/definition` | Spec, without prompts or secrets | use |
| `GET /agent/health`, `/agent/ready` | Liveness; readiness per dependency | none |
| `GET /admin/metrics` | Operational summary | admin |
| `GET /admin/prompts`, `/admin/tools`, `/admin/policy`, `/admin/evaluations`, `/admin/mcp` | Read-only views | admin |
| `GET /admin/cost/report`, `/admin/cost/invocations`, `/admin/budgets` | Cost by tenant, user, conversation, run, model, task | admin (own tenant), platform admin (all) |
| `PUT /admin/budgets/{id}` | Set a limit | platform admin |
| `POST /admin/runs/{id}/retry` | Retry a failed run | admin |
| `PUT /admin/tenants/{id}/release` | Pin an AgentSpec version for a tenant; enable or disable the agent for it | platform admin |

The brief's endpoints are all present; the others are added because its UI and cost requirements need them.

## 7. Non-functional requirements

| Area | Requirement |
|---|---|
| Tenancy | Every table has `tenant_id` under forced row-level security; the service connects as its own least-privilege login `agent_app`; exceptions are listed in ADR-0004 and ADR-0005 |
| Security | Threat model T1 to T24; mapped to OWASP LLM Top 10 2026 and Agentic Top 10 2026; no claim of compliance |
| Reliability | Timeout on every outbound call; retries only on idempotent calls; a circuit breaker per dependency; documented behaviour for each dependency being down |
| Degradation | Model down: clear failure, run retryable. RAGFlow down: answer without knowledge and say so, or hand off. Langfuse down: no effect on runs. MCP server down: its tools unavailable. Budget storage down: model calls refused |
| Performance | No targets asserted. The load test produces baselines for throughput, concurrent conversations, latency percentiles, tokens, errors, connections; capacity limits are documented from them |
| Availability | None stated for one server. Its limits and the path to two instances are documented |
| Data | Retention per table; deletion of a conversation removes messages, events, checkpoints; audit rows keep identifiers and hashes, not content; backup nightly with a tested restore (owned by the platform) |
| Configuration | Environment only; `.env.example` without secrets; secrets as files on a server |
| Limits | Request size, message length, rate per user and tenant: defaults in configuration, enforced at the gateway and in the API |
| Portability | Model, knowledge, business tools and MCP behind ports; swapping one is configuration or one adapter |

## 8. Acceptance for the release

The brief's criteria A to Q apply as written, with two readings fixed by ADR-0002: "the full infrastructure starts through Docker Compose" means the platform stack plus this service's Compose profiles, and "deployed on a VPS" means deployed with the platform stack. Cost criteria of the brief's section J apply in full.

A criterion is met only by a test result or command output recorded in `docs/testing/TEST_REPORT.md`. Unmet criteria are listed as such in the release-readiness report.

## 9. Open questions

| # | Question | Default taken | Owner |
|---|---|---|---|
| Q1 | Platform member or standalone island (ADR-0002) | Platform member | Product owner |
| Q2 | Is this agent the successor of `AI\standalone-agent` and `AI\platform-synkora`, or a third line | Successor; reuse `standalone-agent`'s redaction rules and evaluation set | Product owner |
| Q3 | Tenant claim and audience on Keycloak tokens; BFF route with streaming | Assumed available by Phase 2 | `platform-infra`, `platform-bff` |
| Q4 | Machine for the full stack: about 32 GB RAM, 8 vCPU, 200 GB; or Langfuse hosted | Develop on `core` plus one heavy profile at a time | Product owner |
| Q5 | Model provider and data-processing terms | Anthropic through the gateway; mock model until a key is provided | Product owner |
| Q6 | Staff approval for every ticket, or user confirmation. While an approval is pending the conversation is paused | Staff approval, 24 hour expiry, user can withdraw | Product owner |
| Q7 | A dedicated database login `agent_app` instead of the shared `platform_app`; delete grants; four accepted exceptions to the tenancy contract (ADR-0004) | Requested | `platform-db` owner |

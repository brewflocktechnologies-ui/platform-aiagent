# PRD review

Input: `inspirations/production_ai_agent_prd.html` (AGENT/OS PRD v0.1, dated 19 Dec 2026), read together with the build brief `research.txt`.
Reviewed: 2026-12-19. Output of this review: `IMPROVED_PRD.md` and the ADRs in `docs/adr/`.

The PRD's thesis is sound and is kept: one accountable agent, a bounded loop, authority enforced in code, durable state, evaluation-gated change. What follows is what it leaves out, where it contradicts itself or the brief, and what it assumes without evidence.

## 1. What the PRD requires (extracted)

| Area | Requirement | PRD reference |
|---|---|---|
| Agent contract | Versioned AgentSpec: identity, persona, model policy, capability grants, memory policy, safety policy, retrieval, evaluation, limits. Persona is style, never authority | §02, FR-01 |
| Runtime | One LangGraph loop: pre-check, context, model, tool policy, execute, observe, verify, decide, respond. Limits on steps, time, tokens, cost | §04, FR-02 |
| Tools | Typed input/output, effect and risk class, required scopes, timeout, retry class, idempotency key, audit, deterministic errors. Preview/commit for high-impact writes | §05, FR-03 |
| MCP | Allowlisted servers and tools, owner and version, OAuth audience/scope validation, no token passthrough, egress limits, approval for writes; descriptions and output untrusted | §05, FR-13 |
| Memory | Five classes: working (checkpoint), episodic (event log), semantic (governed facts), knowledge (RAG), procedural (versioned packs) | §06, FR-12 |
| Context | Planner: minimal summary and recent turns, verified identity, relevant memory, just-in-time KB, trim tool output, token budget, untrusted-content boundaries | §06 |
| Safety (RSL) | Pre-input, pre-action and post-output checks. Risk classes R0 read, R1 low-impact write, R2 high-impact (approval), R3 prohibited (hard deny) | §07, FR-05 |
| Human approval | Persisted pending action; approval bound to action hash, tenant, reviewer, expiry, one-time id; re-validate on resume; audit | §07, FR-07 |
| Knowledge | `KnowledgeProvider.search(query, tenant_context, filters, top_k, mode)` returning chunks, citations, source versions, applied ACL, trace | §08, FR-06 |
| Quality | Four-level evaluation pyramid; six scoring dimensions; governed improvement loop, no self-modification | §09, FR-09, FR-14, FR-20 |
| Observability | Langfuse for agent traces, datasets, prompts; OpenTelemetry for system telemetry; metrics and alerts | §09, FR-08 |
| Reliability | Checkpoint at meaningful transitions; timeouts everywhere; retry only transient and idempotent work; idempotency keys and outbox; safe fallback or handoff | §10, FR-04 |
| Release | AgentSpec, graph, prompts, tools and retrieval adapter versioned as one release manifest; canary by tenant allowlist; rollback | §10 |
| Later | Specialist subagents, GraphRAG, temporal graph memory, voice, automated optimisation, each with an entry condition | FR-16 to FR-20 |

## 2. Contradictions

| # | Contradiction | Resolution |
|---|---|---|
| C1 | §01 says "Decision: independent services" for brain, hands and session; §03 says the boxes are logical and "may be deployed together". The brief says avoid microservices | One deployable process with enforced module boundaries. The three are interfaces, not services. ADR-0003 |
| C2 | §10 lists a Redis/Valkey queue and separate agent workers as baseline; the brief allows a worker "only if background execution is justified" | No queue and no worker in v1 unless research shows a run cannot be executed and recovered from the API process. ADR-0006 |
| C3 | PRD treats RAGFlow as a pilot candidate to benchmark against LightRAG, Neo4j and others; the brief mandates RAGFlow as primary and forbids a second RAG platform | RAGFlow only, behind the adapter. The comparison shortlist leaves the v1 scope and stays as a recorded entry condition. ADR-0008 |
| C4 | Model routing (FR-11), tenant budgets (FR-15), MCP (FR-13) and long-term memory (FR-12) are P1 "should have"; the brief makes all four mandatory with acceptance criteria | Promoted to P0 |
| C5 | Provisional SLO "99.9% gateway availability" against a first deployment on one VPS; the brief says do not assume a single VPS is highly available | SLOs become measured baselines from the load test. No availability figure is stated for a single node |
| C6 | "Spring remains the trusted source for identity, customer, ticket, order, billing" against the brief's demonstrator tools "using seeded demo data" | Business tools sit behind a port. v1 ships a seeded-data implementation owned by this service; a platform-core implementation replaces it without touching the graph. ADR-0010 |
| C7 | Episodic history is "append-only" and audit events "immutable", while memory must support correction and deletion | Audit records hold identifiers and decisions, not message bodies; content lives in tables that can be deleted, or in columns that are set to null on erasure (ADR-0004). Retention and erasure per table are to be specified in the data-model document in Phase 1; they are not yet |
| C8 | The AgentSpec example puts `approval_required` tool names in the spec while §07 says grants are "server-side" and risk class belongs to the tool contract | Risk class is a property of the tool. The spec can only narrow (grant a subset, raise the approval bar), never lower a tool's risk class |

## 3. Missing requirements

| # | Missing | Why it matters |
|---|---|---|
| M1 | Any user interface | The brief requires a chat workspace, an execution inspector and an admin area |
| M2 | An API contract: endpoints, error model, idempotency, correlation ids, stream reconnect | Without it the UI, tests and tools have nothing to agree on |
| M3 | Concrete identity: who issues tokens, which claims carry tenant and role | "JWT" is named but no issuer. The surrounding platform already has Keycloak behind a BFF |
| M4 | Cost governance: metering, pricing versions, budget ledger, reservation, fallback rules | Present only as one line in the risk register |
| M5 | A data model, and the ownership of schema changes | "Separate schemas" is the whole statement |
| M6 | Concurrency rules for a conversation: one active run, what a second message does, cancellation | Decides checkpoint safety and duplicate side effects |
| M7 | Behaviour when a dependency is down, per dependency | "Safe fallback" is not testable |
| M8 | Prompt management and versioning mechanics | Named in the spec, not designed |
| M9 | Retention periods, erasure, backup objectives (RPO, RTO), restore test | Listed as nouns under non-functional requirements |
| M10 | Rate limiting and request size limits with numbers | Same |
| M11 | The admin role model and backend authorisation for admin endpoints | Absent |
| M12 | Developer workflow, Windows support, hardware requirements | Absent |
| M13 | How an approval reaches a reviewer and what happens when it expires | The workflow stops at "human reviewer sees" |
| M14 | Output-side exfiltration controls (links and images in rendered Markdown) | Indirect injection is discussed only on the input side |
| M15 | Handling of model output that fails schema validation, and of a model that keeps requesting a denied tool | No termination rule for either |

## 4. Unsupported assumptions

| # | Assumption | Status |
|---|---|---|
| A1 | `max_run_cost_usd: 0.05`, `max_wall_time_seconds: 45`, 8 model calls, 6 tool calls | Illustrative numbers with no measurement. Kept as configurable defaults, to be replaced by measured values from the evaluation and load runs |
| A2 | "≤ 2.5 s p95 first useful stream event" | Depends on provider and retrieval latency. Becomes a measurement, not a target |
| A3 | Product versions and dates cited (RAGFlow 1.1.0 of 7 Dec 2026, LightRAG 1.5.9rc2, OpenAI guide of 15 Jan 2026, Anthropic Managed Agents post of 8 Apr 2026) | RAGFlow, the OpenAI guide and the Anthropic post were checked; results in `docs/research/RESEARCH_REPORT.md`, section 3. LightRAG was not checked: it left the v1 scope (ADR-0008) |
| A4 | "Checkpoint encryption" and "redact before storing" are available as configuration | Checked in research; cost and limits recorded |
| A5 | A "verify" step exists that can check evidence and business state | No mechanism given. v1 uses deterministic checks only (citations present when knowledge was used, claimed actions match tool results); a model-based verifier needs evaluation evidence first |
| A6 | Canary and shadow traffic are available | On one node this can only mean pinning tenants to an AgentSpec release inside one process. Shadow traffic is out of v1 |
| A7 | RAGFlow workspace separation can be made tenant-safe | The PRD itself doubts this. Isolation is enforced in our adapter and tested, whatever RAGFlow offers |
| A8 | An LLM judge calibrated against a human-reviewed gold set | Needs labelled data that does not exist. v1 gates on deterministic graders; the judge is advisory until calibrated |

## 5. Risks the PRD does not list

| Risk | Impact |
|---|---|
| A node that calls `interrupt()` runs again from its start on resume; any side effect before the interrupt repeats | Duplicate writes |
| Three independent cost figures (gateway, Langfuse, own ledger) drift apart | Budget enforcement on wrong numbers |
| RAGFlow and Langfuse each bring several backing services; the full stack may not fit a developer laptop or a small VPS | Local workflow unusable; cost of the VPS |
| Checkpoint tables carry no tenant column | The platform's row-level-security contract does not cover them by default |
| A fallback model with weaker tool-calling changes behaviour silently | Quality regression outside evaluation |
| Supply-chain exposure of a model gateway that holds every provider key | Credential theft |
| The agent is built a third time: `AI\standalone-agent` (own runtime, hybrid search, guardrails) and `AI\platform-synkora` already exist in this platform | Duplicate effort; three places to fix the same defect |

## 6. Conflict with the surrounding platform

This folder sits inside a platform whose root instructions bind every repository:

| Platform contract | The brief asks for |
|---|---|
| Schema is owned by `DB\platform-db` (Flyway). A service has no migration files | Alembic migrations in this repository |
| One Postgres and one gateway (Traefik), owned by `INFRA\platform-infra`. A service repository contains neither | Its own PostgreSQL and reverse proxy in Compose, runnable from an empty directory and deployable alone to a VPS |
| Every table has `tenant_id` and forced row-level security; services connect as `platform_app` | Adopted, with a dedicated login `agent_app` and four listed exceptions (ADR-0004) |
| Web apps reach back ends only through the BFF; no token in the browser | A browser console that authenticates and calls the API |
| Observability (Prometheus, Grafana, Loki, Tempo, Alloy) is already in the platform stack | Its own Prometheus and Grafana |

Both cannot be fully satisfied. This is an owner decision, recorded as ADR-0002 with a recommended default. Everything else in Phase 0 is written so that either outcome needs configuration changes, not a redesign.

## 7. Disposition

Nothing in the PRD is dropped silently. Each requirement is carried into `IMPROVED_PRD.md` with one of: kept, changed (with ADR), promoted, deferred (with entry condition), or removed (with ADR).

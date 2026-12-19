# Implementation roadmap

Status: Phase 0 output, 2026-12-19. Phases follow the brief. Each phase ends at a gate; a gate passes on recorded evidence in `docs/testing/TEST_REPORT.md`, never on a statement.

## Gate checks, every phase

Format and lint (Ruff), types (mypy), import rules (import-linter), unit tests, integration tests for what exists, `pip-audit`, image build and Trivy, Compose config validation, OpenAPI diff, the deterministic evaluation suite once it exists, documents updated, `docs/PROJECT_STATUS.md` updated. No check is weakened to pass.

Each phase: delegate by module owner (component architecture §7), implement, review by a different agent, test by the QA agent, fix, record.

## Before Phase 1: owner decisions

| # | Decision | Default if none | Blocks |
|---|---|---|---|
| D1 | Platform member or standalone (ADR-0002) | **Decided 2026-12-19: platform member** | Phase 1 Compose, schema, auth |
| D2 | This agent replaces `AI\standalone-agent` and `AI\platform-synkora` as the platform's agent | Yes | Scope of reuse |
| D3 | Hardware for RAGFlow and Langfuse: about 16 GB each, 32 GB together | **Decided 2026-12-19: Langfuse Cloud (Hobby plan) instead of a local Langfuse; RAGFlow runs locally** | Phases 3, 5, 6 |
| D4 | Model provider key and data terms | Mock model only. **Decided 2026-12-19: Google Gemini; key awaited in `.env`** | Live evaluation, real cost figures |
| D5 | Plane work item for this work (branch `story/<KEY>`, commits, pull requests) | None created; this folder is not yet a git repository | First commit |

## Phases

| Phase | Builds | Gate evidence |
|---|---|---|
| **0 Discovery** (this) | PRD review, research, improved PRD, ADRs, architecture, threat model, 15-factor matrix, roadmap | Architecture review recorded in the status file; owner decisions D1 to D5 |
| **1 Foundation** | Repository, `pyproject` and lockfile, package skeleton with import rules, settings, logging, FastAPI app with health and readiness, auth dependency, tenant transaction, error model, correlation ids; Compose `core`; `tasks.py`; console shell; CI. Pull requests: `platform-db` (schemas, first tables), `platform-infra` (route) | `doctor`, `up`, `test`, `down` outputs; service healthy behind Traefik; token tests T1, T2; tenancy tests T3, T4 |
| **2 First agent** | AgentSpec, prompts, graph with all nodes, mock model, model router with agent-owned retry and fallback, gateway profile, ledger (reserve, settle, reap), metering, native read tools, conversation persistence, checkpointer, run lease, epoch and work index, events and streaming, Langfuse tracing | A conversation end to end in the console with the mock model; kill and resume test; two-executor test; usage contract test on a recorded response; Langfuse trace matches the ledger; spikes: row-level security on checkpoints, Langfuse on the shared PostgreSQL |
| **3 Knowledge and memory** | RAGFlow appliance, adapter, tenant map, ingestion command, evaluation corpus, citations, context assembly complete, conversation summary, episodes, facts (read and delete; the `memory.write` tool comes with approvals in Phase 4) | Retrieval metrics on the corpus; canary test T16; no-answer case; poisoned-document case; RAGFlow-down case; memory isolation and deletion tests. Hands-on checks of ADR-0008 closed |
| **4 Safety and approval** | Full policy, approvals with all outcomes (approve, reject, edit, expire, cancel), `ticket.create`, `memory.write`, `handoff.escalate`, audit, idempotency for API and tools, MCP adapter with pinning and the local server, output filter, rate limits, failure handling per dependency | Threats T5 to T24 each with a passing test; approval survives restart; duplicate-request and duplicate-tool tests |
| **5 Operations** | OpenTelemetry to the platform stack, dashboards and alerts, golden dataset complete, live evaluation run, load test with the mock model, cost reports in the console, reconciliation command, backup and restore through the platform, production Compose override, runbook, deployment guide, the four cost documents split out | Load baselines and capacity limits documented; restore test output; cost tests 1 to 17; failure-injection results |
| **6 Final verification** | Clean-room run: empty database, clean volumes, `full` profile | The brief's eighteen-step browser flow by Playwright; acceptance criteria A to Q and cost criteria each marked met or not met with evidence; release-readiness report listing what is unverified |

## Cross-repository work

| Repository | Change | Needed by |
|---|---|---|
| `DB\platform-db` | *Phase 1 part written on local branch `story/PRODUCTOPS-28`, not committed:* login `agent_app`, schema `agent`, `agent.conversation`, `agent.enter_tenant`, the three `agent.*` permissions, `agent_rls.sql`. *Phase 2 part, same branch, not committed:* V47 to V55: `run`, `message`, `run_event`, `pending_work`, `approval`, schema `agent_checkpoint` with row-level security, `budget_balance`, `reservation`, `model_invocation`, V56 `budget`, V57 `conversation.summary_seq`, V58 `knowledge_source`, V59 `memory_episode` and `memory_fact`, V60 `tool_execution`, V61 `idempotency_request`, V62 an index on `run`, V63 `audit_event`. *Still to come:* login role `agent_app`; schemas `agent`, `agent_memory`, `agent_checkpoint`; tables per component architecture §6; checkpoint DDL from the pinned library; the two platform-budget functions and the cross-tenant report functions; vendor databases `litellm`, `langfuse`; grants including deletes; acceptance of the tenancy exceptions in ADR-0004 | Phase 1 onward, table by table |
| `INFRA\platform-infra` | *New in Phase 1:* pass the agent password to the `db-roles` job (`-v agent_password`), so `tasks.py db-role` can go; an audience for this API in the realm; `/bff` on `agent.platform.localhost` routed to the BFF. The service's own route comes from its container labels. Also: route for `agent.platform.localhost` and `langfuse.platform.localhost`; OTLP target; dashboards and alert rules; Keycloak client, roles, tenant claim, audience | Phases 1, 2, 5 |
| `BE\platform-bff` | Proxy route `/bff/agent` to the agent API; unbuffered event stream | Phase 1 for the console shell to sign in; Phase 2 for streaming |
| Platform root `CLAUDE.md` | Row for this repository; recorded exceptions (checkpoint tables, vendor appliances) | Phase 1 |
| `LOCAL` developer kit | Refresh after the service exists | Phase 1 |

Each is its own branch and pull request in that repository, merged in dependency order, opened only when the owner asks.

## Documents still to write

| Document | Phase |
|---|---|
| Data model, API specification (generated OpenAPI plus notes) | 1 to 2 |
| Memory architecture, tool execution lifecycle, MCP architecture, RAGFlow integration, safety and approval workflows (expanded from the ADRs once the code exists) | 2 to 4 |
| Test strategy and test report | 1, then every phase |
| `MODEL_ROUTING.md`, `BUDGET_ENFORCEMENT.md`, `MODEL_PRICING.md`, `COST_TESTING.md` | 2 and 5 |
| Operations runbook, VPS deployment guide, local development guide, README | 1 and 5 |
| Known limitations and future roadmap, release-readiness report | 6 |

## Risk register

| # | Risk | Likelihood | Impact | Response |
|---|---|---|---|---|
| 1 | Owner chooses standalone after Phase 1 has started | Medium | Rework of Compose, schema delivery, auth | Decide D1 first; attachments are configuration |
| 2 | Full stack does not fit available hardware | High | Integration and end-to-end tests cannot run together | D3; profiles; hosted Langfuse as an option |
| 3 | RAGFlow headless setup is not possible, or the pinned release has unfixed critical advisories | Medium | Manual setup step; exposure | Hands-on checks in Phase 3; keep off every route; fallback adapter from `standalone-agent` behind the same port |
| 4 | LiteLLM advisory or regression | High | Key exposure or outage | Internal only, pinned, patch quickly; the no-gateway fallback of ADR-0012 |
| 5 | LangGraph, LangChain, Langfuse SDK or MCP SDK breaking change | High | Rework | Exact pins; thin use of each; contract tests |
| 6 | Row-level security cannot be applied to checkpoint tables | Medium | Permanent exception to a platform contract | Spike in Phase 2; isolation through conversations is tested regardless |
| 7 | Usage shapes change and costs double count | Medium | Wrong budgets | Contract tests on recorded responses; reconciliation |
| 8 | Changes needed in three other repositories are delayed | Medium | Console cannot sign in; tables missing | API tested with tokens from the platform's Keycloak; `platform-db` checked out on the story branch |
| 9 | Deterministic graders pass a wrong answer | Medium | False confidence | Live runs and human sample review; stated limitation |
| 10 | Approval for every ticket is too slow for real use | Medium | Product friction | D-level decision per tenant with a recorded risk acceptance |
| 11 | A third agent implementation diverges from the other two | Medium | Triple maintenance | D2 |
| 12 | Scope: the brief is several months of work for a team | High | Late or shallow delivery | Phases with gates; each gate leaves something that runs |

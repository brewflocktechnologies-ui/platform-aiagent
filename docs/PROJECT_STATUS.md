# Project status

Updated: 2026-12-19, Phase 2 in progress.

## Current phase

**Phase 2, first agent: the core is built and checked on this machine; the gate is not met.** The agent answers a message end to end on the mock model: run lifecycle, graph, checkpoints, event stream and budget ledger. Still missing for the gate: the model gateway, tracing, the console conversation, and the two contract checks that need a real provider (table below).

Phase 1 (foundation) is as recorded in the test report; its three open items still wait on other repositories.

## Phase 2: what exists

| Part | Where | State |
|---|---|---|
| Run lifecycle: start, claim with epoch, heartbeat, guarded writes, pause, decide, cancel, expiry, work index and sweep | `persistence/runs.py`, `runtime/lifecycle.py` | 21 integration tests; two containers and a SIGKILL (`tasks.py failover`); mutations of the two central conditions are caught; reviewed independently, 7 defects fixed |
| Graph: the eight nodes of ADR-0001, one interrupt, limits in state | `runtime/graph.py`, `runtime/agent.py` | Killed on entering each of 8 nodes, it completes once from the checkpoint |
| Checkpoints under row-level security, own pool, one connection per executing run | `persistence/checkpoints.py` | ADR-0005 spike closed: it holds |
| AgentSpec with pinned version and limits | `spec.py`, `agents/support.yaml` | Loaded at start; hash pinned on every run |
| Mock model; router with bounded retry, fallback, cool-down, no retry after shown text | `models/` | 6 unit tests |
| Budget ledger: hold, settle, reap, orphaned holds; one invocation row per attempt | `persistence/ledger.py`, `models/metering.py`, `cost.py`, `agents/prices.yaml` | 8 integration and 5 unit tests; scopes run, user per day, tenant per day; per-tenant and per-person limits with soft warnings and an admin API |
| Tool registry and one read tool (`clock_now`); approval path through the graph | `tools/registry.py` | Approval tested with a stand-in tool; the real writing tools are Phase 4 |
| API: send a message (202), list messages, cancel a run, event stream (SSE from stored rows, resumable) | `api/routes.py`, `docs/api/openapi.json` | 3 integration tests; live check with a real Keycloak token. The stream is woken by `LISTEN`/`NOTIFY` |
| Output filter: links, images and secret patterns removed from streamed and stored text | `safety.py` | 27 unit tests (every case also streamed in 200 random splits), 1 integration test |
| Schema, in `DB\platform-db` on local branch `story/PRODUCTOPS-28`, committed, not pushed, applied to the local database | V47 to V57: `run`, `message`, `run_event`, `pending_work`, `approval`, the checkpoint tables, `budget_balance`, `reservation`, `model_invocation`, `budget`, `conversation.summary_seq` | Its three isolation tests pass |

### Changed from the Phase 0 design

- **The work index has row-level security** (pattern of `platform.chat_pending_work`), so it is not an exception to the tenancy contract; no `claimed_until`, no `resume` kind (ADR-0006, "As built").
- **Checkpoint tables have row-level security** through their run (ADR-0005, spike result).
- **Prices are a versioned file**, not tables; several ledger scopes and the platform budget are not built (ADR-0013, "As built").
- **Tool names use underscores** (`clock_now`, later `ticket_create`): providers do not accept dots.
- **The final message and status change are one transaction** in the lifecycle, not in the `respond` node.
- Phase 1 changes (tenant by `X-Tenant-ID` and `agent.enter_tenant`, three permissions, audience `platform-core`) stand.

### Gate result: Phase 2

| Evidence required by the roadmap | Status |
|---|---|
| A conversation end to end with the mock model | Met through the API (tests and live check). **Not met in the console**: it cannot sign in until the BFF route exists, so no chat page was written |
| Kill and resume test | Met: every node boundary, and across the approval interrupt |
| Two-executor test | Met |
| Spike: row-level security on checkpoints | Met, adopted |
| Usage contract test | **Met, live** (`tasks.py model-check`): both Gemini models, plain and streamed, priced by us equal the cost the gateway reports. Not a recorded response, so it does not run in CI; cache and thinking tokens were zero in the checked calls |
| Model gateway profile (LiteLLM), proxy makes no attempt of its own | **Met** on Gemini (owner decision D4, 2026-12-19); retries zero in its config. No database for the proxy yet, so one key and no spend log. Its image has 4 fixable HIGH findings |
| Langfuse trace matches the ledger; spike: Langfuse on the shared PostgreSQL | **Met** on a local Langfuse (`tasks.py trace-check`): model calls, tokens and cost of a trace equal the ledger rows of the run. Spike passed: Langfuse uses database `langfuse` on the shared PostgreSQL. Cloud keys can replace the local host and keys later |
| Prompts module, task classification call, conversation summary | **Met**: `runtime/prompts.py` (version pinned on each run); one economy call sorts the task and folds messages that left the recent window into `conversation.summary`. Sorting is built and tested but **switched off in the AgentSpec**: with today's two models it costs more than it saves. The summary works without it |
| Native read tools on business data | **Partly**: `clock_now` only; the support-desk tools come with their tables (Phase 4) |
| Static gates, image build and scan, Compose validation, OpenAPI baseline | Met |

### Waiting on other repositories

1. `platform-db`: review, commit and merge the local changes, now 9 more table groups (needs a Plane key for the branch name).
2. `platform-infra`: pass the agent password to its `db-roles` job; route `/bff` on `agent.platform.localhost` to the BFF; add an audience for this API to the realm.
3. `platform-bff`: a proxy route to the agent API (`/bff/agent/**`), streaming unbuffered. The console chat page is written once this exists.
4. Platform root: the developer kit (`LOCAL`) is not refreshed; do it after the `platform-db` changes merge.

## Completed deliverables

| Deliverable | File |
|---|---|
| PRD review | `docs/prd/PRD_REVIEW.md` |
| Improved PRD | `docs/prd/IMPROVED_PRD.md` |
| Research report, with five findings files and their source registers | `docs/research/RESEARCH_REPORT.md`, `docs/research/findings/01` to `05` |
| Decisions, nineteen records and an index | `docs/adr/` |
| System architecture: context, deployment, flows, state, failure behaviour | `docs/architecture/SYSTEM_ARCHITECTURE.md` |
| Component architecture: modules, graph, tool lifecycle, data model outline, file ownership | `docs/architecture/COMPONENT_ARCHITECTURE.md` |
| Cost governance: routing, budgets, prices, metering, forecast, tests | `docs/architecture/AI_COST_GOVERNANCE.md` |
| 15-factor matrix | `docs/architecture/15_FACTOR_COMPLIANCE.md` |
| Threat model, 24 threats | `docs/security/THREAT_MODEL.md` |
| Roadmap, cross-repository work, risk register | `docs/IMPLEMENTATION_ROADMAP.md` |

The technology assessment is spread over the research report (versions, maintenance status) and ADR-0019; there is no separate file.

## How the work was done

| Role | Done by |
|---|---|
| Architect | Main session: PRD review, decisions, PRD, architecture, cost, roadmap, threat model |
| Research (five agents in parallel) | Agent runtime and MCP; RAGFlow; Langfuse, LiteLLM and cost; security and reliability; platform, operations and 15-factor |
| Writers (two agents) | Research report; 15-factor matrix |
| Independent review (one agent) | Full design against the brief and platform rules |
| Verification (two agents) | Check of the fixes; re-check of the two blockers that remained |

## Architecture review record

| Round | Result | Action |
|---|---|---|
| Cross-checks by the two writer agents | Three contradictions between ADRs; four ADR statements at odds with the findings | Fixed |
| Independent review | 4 blockers, 11 major, 2 minor. Verdict: ready after fixing blockers | All addressed; ADR-0006, 0011, 0013, 0014 rewritten; ADR-0012 changed so the agent, not the proxy, owns retries and fallback; dedicated database login; console behind the BFF |
| Verification of the fixes | 5 resolved, 11 partly; 2 blockers remaining (work-row lifecycle; two approvals in one batch), 6 major, 4 minor | All addressed: run statuses and claim predicate, work rows deleted only on completion, resume only when no approval is pending, one checkpoint thread per run, cancel semantics, single emitter of tool results |
| Re-check against ten failure scenarios | 6 handled; 2 blockers (a decision arriving while the run is still pausing; a held reservation reused after a crash, paying the provider twice with one ledger entry); 3 smaller gaps | All addressed in ADR-0001, 0006, 0011, 0013. **These last fixes have not been re-checked by an independent agent** |

## Gate result: Phase 0 (historical)

| Check | Status |
|---|---|
| Required documents exist | Met |
| Every material change to the PRD or brief has an ADR | Met, as far as the independent review could find |
| Independent review done and findings addressed | Met for three rounds; the fixes of the third are not independently re-checked |
| Owner decisions D1 to D5 (roadmap) | D1 decided (platform member). D2 to D5 run on their defaults |
| Sign-off of cross-repository requests by their owners (`platform-db`, `platform-infra`, `platform-bff`) | **Not met: not yet raised** |

Phase 1 does not start until D1 is decided: it determines the Compose files, schema delivery and sign-in.

## Open items from review

The run lifecycle was the part three review rounds kept finding faults in. It is now implemented and passes the scenarios listed then: kill at every step boundary; decision before, during and after the pause; two approvals in one batch; double decision; decide racing expiry and cancel; two executors on one run; crash between provider response and settle. An independent review of this code on 2026-12-19 found seven defects, all fixed with tests (test report). Still not covered: the approval rules of ADR-0011 for who may decide (Phase 4); edit of an approval.

Known shortcuts, each marked `ponytail:` in the code: read tools are run again on a replay; the reservation's worst case is estimated from characters; no `Retry-After` header on 429.

## Blockers

For finishing Phase 2:

1. Nothing blocks tracing or the model any more: Gemini answers through the gateway and traces go to a local Langfuse. Classification and summary calls are possible and not built.
2. Tracing: decided 2026-12-19, Langfuse Cloud (Hobby); waiting for its keys in `.env`. RAGFlow runs locally (Phase 3) and needs Docker to have about 16 GiB; it has 11.5 GiB. Business read tools are deferred by the owner.
3. The console cannot sign in until `platform-infra` and `platform-bff` change.
4. Committed on 2026-12-19 as PRODUCTOPS-28, here and in `platform-db`, on branch `story/PRODUCTOPS-28` in each. Nothing is pushed, and this repository has no remote yet.

## Open risks

The register is in the roadmap. The five that matter most now:

1. The full stack needs about 32 GB of memory, 8 vCPU and 200 GB of disk (an estimate from vendor minimums).
2. LiteLLM and RAGFlow both have many recent security advisories; the design keeps them off every route and pinned.
3. Three other repositories must change before the system is complete, including a new database login and four exceptions to the platform's tenancy contract.
4. The libraries move weekly: versions found on 2026-12-19 must be re-read on the day they are pinned.
5. The recovery and approval design is the most intricate part and exists only on paper; it needs the two-executor, kill-and-resume and double-decision tests before anything else is built on it.

## Not verified, carried forward

The consolidated list is in the research report, section 6. Items that gate a phase:

| Item | Settle by |
|---|---|
| Patched version for CVE-2026-48775; exact pins for LangGraph, LangChain, Langfuse SDK, MCP SDK | Phase 1 |
| Keycloak tenant claim, audience and roles; BFF proxy route with streaming | Phase 1 |
| Usage semantics of the Anthropic client in LangChain (inclusive or exclusive input tokens) | Phase 2, first contract test |
| How usage and cost are written onto a Langfuse generation with the current SDK | Phase 2 |
| Row-level security on checkpoint tables; Langfuse on the shared PostgreSQL server | Phase 2 spikes |
| That the LiteLLM proxy makes no attempt of its own when configured so | Phase 2 |
| RAGFlow: headless setup, model provider through the gateway, advisories fixed in the pinned tag, measured memory | Phase 3 |

## Test status

127 tests, all passing, on 2026-12-19 (75 unit, 52 integration); details and what was not run in `docs/testing/TEST_REPORT.md`.

## Architecture decisions

Index: `docs/adr/README.md`. Nineteen accepted; ADR-0002 by the owner on 2026-12-19, ADR-0014 revised in Phase 1.

## Next tasks

1. Owner: a Plane work item, then commit this repository and the `platform-db` branch and raise its pull request; raise the `platform-infra` and `platform-bff` requests.
2. Owner: D4 (provider key) and D3 (memory). With a key: the LiteLLM profile, a real model in the router chains, the usage contract test, classification and summary.
3. Without either: nothing of the lifecycle is left open. Remaining Phase 2 items that need no key: business read tools (need a decision on which platform-core data), prompts module.
4. Phase 3 (knowledge and memory) needs RAGFlow, which needs the memory of D3.

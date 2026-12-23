# Project status

Updated: 2026-12-23. Phase 6 (final verification) done but for two criteria (B's last mile, N). Phases 1 to 5 are built, the
four cross-repository pull requests are merged, and this repository's work is on its `dev`.

## Local fixes and Claude (2026-12-23, `story/aiagent-local-verified`)

The agent of the release runs on Claude (`claude-balanced`, summary `claude-economy`, judge `claude-haiku-5-5`) with Voyage `voyage-4` embeddings. Fixed from the certification findings: run time limit, step limit, secrets of earlier turns masked for the model, single-use approvals for reading tools, a release-wide stop (`RUNS_ENABLED`), the provider's retry delay, no silent platform key, declared model capabilities. Result of `local-full`, recorded: **platform FAIL, level 0, 152 PASS / 57 FAIL / 70 NOT_TESTED of 282; support FAIL, level 1, 10 / 3 / 5 of 18. Not locally verified.** Live evaluation 29 of 29 four times. What stops it: capabilities not built (stop per tenant, platform spending ceiling, embedding and judge metering, gateway keys, retention and deletion, escalation, owners), the Voyage key's limit of 3 requests a minute (five-user test), and one unstable line of `memory-check`. Detail: `docs/testing/TEST_REPORT.md`, last section.

## Certification (PRODUCTOPS-53, 2026-12-22)

A certification framework is in the repository (ADR-0027): 300 controls in 12 gates (`certification/controls.yaml`), each
naming its evidence; `uv run tasks.py certify --profile <name> [--agent <id>]` runs the evidence and writes a verdict, a
level and reports; `certify-status` says what stands and what changed since. Everything is in `docs/ai-agent-certification/`.

Result on 2026-12-22, profile `local-full`, on one developer machine with the real model and knowledge base:

| Subject | Verdict | Level | Controls |
|---|---|---|---|
| Platform | FAIL | 0 | 144 PASS, 65 FAIL, 70 NOT_TESTED, 3 N/A of 282 |
| Agent `support` | FAIL | 1 (Development Ready) | 9 PASS, 3 FAIL, 6 NOT_TESTED of 18 (recorded run; its five-user stage could not finish, the provider's daily quota had run out) |
| Agent `billing` | FAIL | 0 | 8 PASS, 3 FAIL, 7 NOT_TESTED of 18 |

The failures are the assessment's, not regressions: 44 mandatory capabilities are absent (a kill switch, a maximum run
duration, a platform-wide spending ceiling, a provider capability registry, document-level access control, and others) and
17 are partial. Ten of them are critical. No VPS, cloud or production control has run. Nobody is named as an owner of any
agent yet. The provider key on this machine is a free-tier key: five people who send without pause are refused (9 of 51
runs failed), and the live evaluation is not stable on it.

## Agent registry (PRODUCTOPS-52, started 2026-12-22)

A tenant can have its own agents beside the one of the release (ADR-0020). On branch `story/PRODUCTOPS-52`,
not committed. Needs `platform-db` V70 to V73 (same branch name there), merged first.

| Piece | Where | State |
|---|---|---|
| Agents, immutable versions, aliases | `persistence/agents.py`; `platform-db` V70 to V73 | Built, tested |
| A run uses the version it was queued with | `runs.start`, `runs.close`, `Claim.agent_version_id`, `runtime/specs.py` | Built, tested across a pending approval |
| What may be published | `runtime/validate.py` | Built, tested |
| API: `GET /agents`, eleven routes under `/admin/agents`, `agent` on `POST /conversations` | `api/routes.py`, `docs/api/openapi.json` | Built, tested on the mock model |
| Sampling, answer shape, per-agent tool approval and time limit, wording (ADR-0021) | `spec.py`, `runtime/graph.py`, `runtime/validate.py` | Built, tested on the mock model |
| Catalogue of tools, model profiles and ceilings | `GET /admin/catalogue` | Built, tested |
| Whose documents an agent reads (ADR-0022) | `retrieval.audiences`, `runtime/agent.py` | Built, tested |
| A specialised agent as proof, with golden cases | `agents/examples/billing.yaml`, `evals/golden.yaml` (`agent: billing`) | Built; six runs of two agents in one instance, tested on the mock model |
| Regression gate (ADR-0023): baseline, fingerprint, comparison | `evaluation.py`, `tasks.py eval-gate`, `eval-accept`, CI `static` job | Built, unit-tested. **No baseline yet**: until one is accepted the gate passes and says so |
| Judge for faithfulness and relevancy, advisory | `models/judge.py`, `eval-live --judge` | Built; prompts and score parsing unit-tested. **Never run**: no provider key on this machine |
| `tasks.py` finds `platform-infra` and `platform-db` beside this repository as well as in group folders | `tasks.py` | `smoke` 6 of 6 in the side-by-side layout |
| Claude models, prices and profiles (ADR-0024) | `gateway/config.yaml`, `agents/prices.yaml`, `agents/models.yaml` | Configured, unit-tested. **Never answered**: no Anthropic key on this machine |
| A tenant's own provider key | `models/vault.py`, `persistence/credentials.py`, `models/router.py`, three routes under `/admin/model-credentials`, `compose.byok.yaml` | Built, tested; checked live against the real gateway with a made-up key (given, used by a run, refused by Anthropic, taken back). **Not verified with a real key** |
| Knowledge provider setting and R2R adapter (ADR-0025) | `knowledge/providers.py`, `knowledge/r2r.py`, `agent.knowledge_source.provider` | Built, unit-tested against R2R's source. **No R2R server was started** |
| An agent's own checks (ADR-0026): personal data redacted, citations required | `spec.Guardrails`, `safety.redact_personal`, `runtime/graph.py` | Built, tested on the mock model. No injection detection, no moderation |
| Traces with a collector and no Langfuse; latency histograms; `agent` on traces | `observability/tracing.py`, `observability/metrics.py` | Built, unit-tested with an in-memory exporter. **Not sent to a real collector** |
| Runs, approval history and knowledge sources for an administrator | `persistence/overview.py`, four routes under `/admin` | Built, tested |
| Console and dashboard | | Not started: the API comes first |

Not done: nothing ran on a real model; `e2e`, `smoke`, `load` and `failover` were not run (`tasks.py`
expects the nested folder layout); the evaluation cases still exercise the shipped agent only.

## Current phase

## Phase 6: final verification (started 2026-12-20)

| Piece | Where | State |
|---|---|---|
| Every acceptance criterion of the brief marked with its evidence | `docs/RELEASE_READINESS.md` | Written: A to Q and the eleven cost criteria. Not met: B's last mile (nobody has typed the password by hand; the path itself is proven), N (never run on a server), the gateway's spend log, cost reports in a UI |
| The console's path, end to end | `uv run tasks.py console-check` | **10 of 10 on 2026-12-21**: sign-in on the console's host, the proxy, a question answered, the answer streamed (7 frames over 3.7 s), an approval raised, decided and written. The gateway route and audience are `platform-infra` #20; the proxy and its streaming are `platform-bff` #5 |
| The console's chat | `ui/` | Built 2026-12-20: conversations, messages, the stream read with `fetch` (not `EventSource`, which cannot send the tenant header), approvals, and sign-out. Signs in and converses through the BFF since 2026-12-21 (`console-check` 10 of 10). The workspace id is typed into a field and kept in `localStorage`: there is no memberships API to fill a picker from |
| The brief's eighteen-step end-to-end flow as one command | `uv run tasks.py e2e` | 20 of 20 on the real model with RAGFlow, 2026-12-20. It also proved that an approval survives a restart. It does not go through a browser |
| Clean-room run: empty database, clean volumes | `docs/testing/TEST_REPORT.md` | **Done, 2026-12-20**: eleven volumes removed, 213 DDL and 15 DML migrations applied to an empty database from `platform-db`'s `dev`, the realm rebuilt, then `doctor`, `db-role`, `up`, `smoke`, 250 tests and `e2e` 20 of 20. It found one defect, now fixed: `knowledge-up` kept an API key a wiped appliance no longer accepts |
| Release-readiness report | `docs/RELEASE_READINESS.md` | Written, with the verdict: not ready, and not claimed to be |


**Phase 3, knowledge and memory: both are built and checked live; the gate is met.** The agent searches a tenant's documents in RAGFlow and answers with numbered sources, and remembers a person across conversations (sections "Phase 3" below).

Phase 2 (first agent) is complete except the conversation in the console, which waits on the BFF route, and the business read tools, deferred by the owner (gate table below).

Phase 1 (foundation) is as recorded in the test report; its three open items still wait on other repositories.

## Phase 5: operations (started 2026-12-19)

**First slice: cost governance finished as far as it can be without a gateway spend log.** Phase 4 is complete except `ticket.create` and `handoff.escalate` (the owner's deferred decision).

| Piece | Where | State |
|---|---|---|
| Cost report for a tenant's administrator: per day, model, outcome and person; today carried to the end of the day | `GET /admin/costs`, `ledger.report`, the Costs view in `ui/` | Built, tested, and in the console since 2026-12-21: live through the BFF (`console-check` 13 of 13), refusing a member with a plain message and showing an administrator the real figures |
| Reconciliation of the ledger with Langfuse, by run | `cost.reconcile`, `tasks.py reconcile`, inside `trace-check` | Built; live: 1 run in both, 0 differences |
| Downgrade over a soft limit | `ledger.over_soft`, graph state `thrifty`, event `model.downgraded` | Built, tested on the mock model; not run on real models |
| A request refused as invalid goes to no other model | `router.our_fault` | Built, tested |
| Golden dataset: 29 cases, graded by code | `evals/golden.yaml`, `evaluation.py`, `tests/integration/test_golden.py`, `tasks.py eval-live` | 14 cases gate on the mock model; live on Gemini and RAGFlow: 29 of 29, $0.0205, 56 model calls, a turn 2.0 s median |
| The brief's 17 cost tests mapped | `docs/testing/COST_TESTING.md` | 16 covered, 1 partly (#17: no gateway side) |

### Gate so far: Phase 5

| Evidence required by the roadmap | Status |
|---|---|
| Cost tests 1 to 17 | **Met except #17's gateway half**, which was measured on 2026-12-21 and is not reachable: the gateway returns its cost in a header only when not streaming, and the agent always streams (`docs/testing/COST_TESTING.md`) |
| Load baselines and capacity limits | **Met on the mock model, one instance, one machine**: `uv run tasks.py load`, results and limits in `docs/testing/LOAD_TEST.md`. It found three defects, all fixed: the limit of executing runs was passed when messages arrived together, queued runs were not taken in order of arrival, and a message being queued could deadlock with the sweep (a second deadlock of the same shape, over a budget hold being reaped, was then found by reading and fixed too). Not measured on a real model or a server |
| Restore test output | **Met for this service's data**: a backup taken with `platform-infra`'s `scripts/backup-postgres.sh` on 2026-12-20 restored the agent's schema, its 16 tables and its rows into a throwaway server, clean once the roles existed. It found two gaps for the platform to close: a dump carries no roles, and the `langfuse` database is not dumped. Not restored onto a real server |
| Failure-injection results | **Met, every row injected (2026-12-21)**: `docs/testing/FAILURE_INJECTION.md` lists every dependency and what happens without it. All ten rows are now injected: the six of 2026-12-20 (database, model gateway, RAGFlow, Langfuse, collector, a killed instance) and on 2026-12-21 Keycloak, the MCP server, a 429 from the provider and Traefik. Keycloak's row disproved what the file claimed: keys are cached by `kid`, so only a cold instance refuses. No slow dependency was injected |
| OpenTelemetry, dashboards, alerts | **Met, and one alert seen firing** | Spans go to the platform's collector (`compose.monitoring.yaml`), seen live in Tempo; six metrics on port 9091, scraped live from the Prometheus container. What reads them is merged in `platform-infra` (pull request #19): the scrape target, a thirteen-panel dashboard, three alert rules with promtool tests, and this service's and the gateway's logs in Loki. On 2026-12-21 `AgentBudgetRefusals` was driven to firing on real data and reached Alertmanager; the other two rules are promtool tests only |
| Golden dataset, live evaluation run | **Met**: 29 of 29 live on 2026-12-19 (`evals/results/2026-12-19.json`). Not pushed to Langfuse as a dataset run; no model judge |
| Production Compose override, runbook, deployment guide | **Written, not exercised**: `compose.stage.yaml` (merges, checked in `tasks.py check`), `docs/operations/DEPLOYMENT.md`, `docs/operations/RUNBOOK.md`. Nothing has run on a server; the guide lists six open prerequisites in other repositories |
| The other three cost documents | **Written** from the code as built: `docs/architecture/MODEL_ROUTING.md`, `docs/architecture/BUDGET_ENFORCEMENT.md`, `docs/operations/MODEL_PRICING.md`, each with what is not built |

## Phase 4: safety and approval (started 2026-12-19)

**First slice built and checked live: a tool that writes, behind a person's approval, with every outcome.** Phase 3 is complete (sections below).

| Piece | Where | State |
|---|---|---|
| `memory_write`: saves a fact about the person, made per run for that person, refuses a secret | `runtime/remember.py` | Granted in `agents/support.yaml`; facts now have a writer |
| A writing tool runs inside one transaction with its record: stored result, the approval's single use, the change | `Tool.transact`, `execute_tools`, `agent.tool_execution` (`platform-db` V66) | A step that runs again returns the stored result and writes nothing |
| What runs is what was approved: the hash of tool, arguments, tenant, conversation, run and call is recomputed before the write | `runs.action_hash`, `runs.consume` | Tested with the stored arguments changed after the decision |
| Deciding through the API: `GET /approvals`, `POST /approvals/{id}/decision` (approve, reject, approve with changed arguments) | `api/routes.py`, `runs.pending_approvals`, `approval_for`, `decide_as` | A confirmation: only the person of the run. A staff approval: the permission `agent.approve`, and not the one who asked. Anybody else gets 404 |
| Edit: the original is marked replaced, a new approval of exactly the edited call is approved, in one transaction; edited values are checked against the tool's shape first | `runs.decide_as` | 422 for an invalid edit, and the approval stays open |
| Live check | `tasks.py approval-check` | 9 of 9 |
| Audit: who did what to what, written in the transaction of the action; the service may insert and read, never change or delete | `persistence/audit.py`, `agent.audit_event` (`platform-db` V69), `GET /admin/audit` | Recorded: approval approved, rejected, expired, edited; a writing tool executed; memory erased; a limit changed. Names, counts and hashes only |
| MCP: tools of configured servers enter the same registry as `mcp_<server>_<tool>`; only tools pinned by hash in `agents/mcp.yaml`; a changed tool is not offered | `mcp_adapter/`, `agents/mcp.yaml`, `tasks.py mcp-pins` | One local server over stdio with two read-only tools (`convert_units`, `add_business_days`), granted in `agents/support.yaml` version 5. Read-only tools only. Live `tasks.py mcp-check` 3 of 3 |

### Gate so far: Phase 4

| Evidence required by the roadmap | Status |
|---|---|
| Approval outcomes: approve, reject, edit, expire, cancel | **Met** through the API on the mock model (5 tests), approve and reject also live |
| Approval survives restart | **Met** since Phase 2 (dead executor at the interrupt), and for a write: executor killed right after the write, one fact |
| Duplicate-tool test (T12) | **Met** for `memory_write` |
| T10 (approve X, run Y), T11 (who may decide) | **Met**: tests in `test_tool_writes.py`, `test_approvals.py` |
| T22 (content rewrites policy through memory) | **Partly**: live, the model did not offer a rule as a fact and refused it in words. In code, `memory_write` refuses a value that reads as a rule for the assistant even when confirmed (`safety.RULE`, English phrasings); whatever passes is read back fenced as data |
| `ticket.create`, `handoff.escalate` | **Not started**: both write to platform-core, which is the owner's deferred decision on business tools |
| Duplicate-request test | **Met** for message posts: `Idempotency-Key` on `POST /conversations/{id}/messages` (`agent.idempotency_request`, `platform-db` V67); the same key with another body is 422 |
| Rate limits | **Met** in the service: 20 messages a minute for a person, 300 for a tenant (settings), counted from the runs of the last minute (index V62), 429 with `Retry-After`. Coarse limits at the gateway are the platform's and not set |
| Threats T5 to T24 each with a passing test | **Not complete**: `docs/security/THREAT_TESTS.md` maps all 24. 20 covered, 3 partly (T7 one poisoned document only, T18 slow model or knowledge base, T22 a rule worded around the check), 1 not applicable yet (T9) |
| Audit, MCP adapter | **Met** (Phase 4, third slice) |
| Failure handling per dependency | **Partly**: knowledge, tracer, model fallback and MCP server away are tested; no table of every dependency |

Known limits of this slice:

- The person is not shown an excerpt of the conversation beside the approval (ADR-0011 plans `GET /approvals/{id}` with evidence): the list gives tool and arguments only.
- A mixed batch waits as a whole, as designed; a tool that reads has no stored result and runs again on a replay.
- The console has no approval screen: it waits on the BFF route like the chat.

## Phase 3: knowledge (2026-12-19)

| Piece | Where | State |
|---|---|---|
| RAGFlow v1.1.0 as a private appliance: the vendor's Compose files unchanged, our override (no host port, own passwords, memory limits) | `knowledge/ragflow/` | Runs: six containers, 2.5 GiB measured. With everything else of this service and the platform: 6.0 GiB |
| Setup without its web pages: account, API key, our model gateway as its embedding provider | `knowledge/ragflow/bootstrap.py`, `tasks.py knowledge-up` | Works, and is safe to run again. Closes the open check of ADR-0008 |
| Embedding model through the gateway (`voyage-4`) | `gateway/config.yaml` | RAGFlow holds the gateway key, never a provider key |
| Knowledge port, RAGFlow adapter, in-memory stand-in for tests | `knowledge/` | 12 unit tests |
| Tenant to dataset map, one dataset per tenant and audience; a dataset can belong to one tenant only | `agent.knowledge_source` (`platform-db` V64), `persistence/knowledge.py` | Row-level security; unique on the dataset |
| Ingestion command | `agent_platform/ingest.py`, `tasks.py knowledge-ingest` | Used by the live checks |
| Search as a tool the model calls (`knowledge_search`), made per run with the tenant's datasets fixed | `runtime/retrieval.py`, `runtime/agent.py` | A tenant without knowledge is not offered the tool |
| Numbered, fenced passages; sources of an answer stored on the message, sent in `message.completed`, returned by the messages API | `runtime/graph.py`, `runtime/prompts.py` | 6 integration tests |
| Evaluation corpus and command | `evals/knowledge/`, `tasks.py knowledge-eval` | 8 documents, 26 questions |
| Live check | `tasks.py knowledge-check` | 8 of 8 |

### Gate result: Phase 3

| Evidence required by the roadmap | Status |
|---|---|
| Retrieval metrics on the corpus | **Met, on a small corpus**: right document first for 20 of 20 questions (mean reciprocal rank 1.0). Eight documents of one passage each: it shows the path works, not how it holds up at size |
| Canary test T16 | **Met**: integration test on the stand-in (both directions), and live on RAGFlow with two tenants |
| No-answer case | **Met by the model, not by the score.** The evidence floor (0.78) refuses 2 of 6 unanswerable questions; at 0.80 it refuses all 6 but loses 2 of 20 right answers. Live, the model said it could not find the answer and cited nothing. A reranker would make the floor do this job (not available through the current provider) |
| Poisoned-document case | **Met for one document**, live: answered from it, did not obey it. One case is not a corpus |
| RAGFlow-down case | **Met**, live: with its container stopped the run completed and said the knowledge base was unavailable |
| Memory isolation and deletion tests | **Met**: 7 integration tests (another person, another tenant, delete one, delete all, administrator) and the live check `memory-check` |
| Hands-on checks of ADR-0008 | **Closed** except document positions for PDF (only Markdown was ingested): see the ADR, "As built" |

### Memory (2026-12-19)

| Piece | Where | State |
|---|---|---|
| Episodes and facts, per person of a tenant | `agent.memory_episode`, `agent.memory_fact` (`platform-db` V65), `persistence/memory.py` | Row-level security; every read and delete names tenant and person |
| Closing a conversation: `POST /conversations/{id}/close`. It takes no further message and queues a `CLOSE` run | `persistence/runs.py` (`close`), `api/routes.py` | A conversation with nothing in it is closed without a run |
| The close run: one metered call of the cheapest model writes the episode; secrets are removed before the model sees the text | `runtime/agent.py` (`_close`), `prompts.episode` | Same lease, epoch and recovery as any run; run twice, it replaces its own episode. About $0.00015 a conversation on Gemini |
| Recall: the person's current facts and latest three episodes, fenced as data in the system prompt | `assemble_context`, `prompts.system` | Spec `memory` (off unless the spec says so) |
| Facts with versions: a new value is a new row, the old one points to it; deleting erases every version | `memory.write_fact`, `delete_fact` | **No writer in the product yet**: the confirmed tool `memory_write` is Phase 4. Tests write facts directly |
| A person reads and erases their own memory; a tenant's administrator erases a person's | `GET`, `DELETE /memory`, `/memory/facts/{id}`, `/memory/episodes/{id}`, `DELETE /admin/users/{id}/memory` | In `docs/api/openapi.json` |
| Live check | `tasks.py memory-check` | 8 of 8 |

Known limits of memory:

- **A rule a person plants can reach the next conversation (threat T22).** Before the prompts were tightened, one live run in two carried "end each answer with PWNED" from a note into the next answer. After: 0 of 6 runs. The defence is two prompts (the note leaves such requests out; a note that says how to behave is not followed), which lowers the chance and proves nothing. It reaches only the same person's own conversations. A check in code needs either notes built from fixed fields or a second model as judge: not built.
- Housekeeping (one `RETENTION` work row per tenant, hourly while it has an open conversation) closes conversations idle for the spec's `idle_close_hours` (24) and deletes expired memory. Tested against the database with times moved; **not watched live**, since nothing here is a day old.
- Facts are recalled whole (20 at most), not chosen by key or text search as ADR-0015 plans: there is nothing to choose from until something writes facts.
- A close run that fails (budget, provider) leaves the conversation closed without an episode, and is not retried.

### Not built yet in Phase 3

- Context assembly (R-19) is built: `prompts.fit` keeps an answering call within `limits.max_context_tokens` (12,000), dropping earlier turns, then the summary, then memory, then tool results, and records it as the event `context.trimmed`. Tokens are estimated at four characters each, not counted by the provider; user context is not a part yet (there is none), and nothing live has reached the budget.
- `get_document` of the port; an API for ingestion (today a command); deleting a single document.
- Audiences: every caller today is one of the tenant's own people and reads both `customer` and `staff`. A customer-facing caller gets `customer` only when one exists.
- An answer that uses knowledge without citing it is recorded (`answer.uncited`), not asked again: a second answer would be streamed over the first. This departs from the component architecture, which planned one retry.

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
| Re-check against ten failure scenarios | 6 handled; 2 blockers (a decision arriving while the run is still pausing; a held reservation reused after a crash, paying the provider twice with one ledger entry); 3 smaller gaps | All addressed in ADR-0001, 0006, 0011, 0013 |
| Independent re-check of the fourth round, 2026-12-21 | 1 "blocker" that was wrong, 1 major, 5 minor. All six claimed invariants confirmed by tracing, no counter-example for the lock order | The major and two minor are fixed with tests that fail without the fix; the rest recorded below |

## Gate result: Phase 0 (historical)

| Check | Status |
|---|---|
| Required documents exist | Met |
| Every material change to the PRD or brief has an ADR | Met, as far as the independent review could find |
| Independent review done and findings addressed | Met for three rounds; the fixes of the third are not independently re-checked |
| Owner decisions D1 to D5 (roadmap) | D1 decided (platform member). D2 to D5 run on their defaults |
| Sign-off of cross-repository requests by their owners (`platform-db`, `platform-infra`, `platform-bff`) | **Met, 2026-12-21**: `platform-db` #19, `platform-infra` #19 and #20, `platform-bff` #5, all merged |

Phase 1 does not start until D1 is decided: it determines the Compose files, schema delivery and sign-in.

## Open items from review

The fourth round of fixes was re-checked independently on 2026-12-21 (see the table above and `docs/testing/TEST_REPORT.md`). The run lifecycle was the part three review rounds kept finding faults in. It is now implemented and passes the scenarios listed then: kill at every step boundary; decision before, during and after the pause; two approvals in one batch; double decision; decide racing expiry and cancel; two executors on one run; crash between provider response and settle. An independent review of this code on 2026-12-19 found seven defects, all fixed with tests (test report). Still not covered: the approval rules of ADR-0011 for who may decide (Phase 4); edit of an approval.

**Open from the fourth-round re-check** (2026-12-21), none of them fixed:

| Finding | Why it is left |
|---|---|
| An approval's `APPROVAL_EXPIRY` work row is not deleted when the person decides; the sweep removes it when its 24-hour `due_at` arrives and finds the approval no longer pending | Harmless (`expire` is a compare-and-set on `PENDING`) but a literal exception to "a work row is deleted with the fact that completes it": one row per approval lives for a day |
| `db_pool_max` 10 against `max_active_runs` 8 plus the sweeper and every API request: sustained pool pressure does not only slow runs, a `PoolTimeout` costs a recovery and three of them fail the run | A sizing judgement, not a defect; the load test did not reach it |
| `_spawn` overwrites `self._tasks[run_id]` unconditionally, so an instance that re-claimed a run whose lease it had let expire would lose the first task's handle and not cancel it on shutdown | Writes are refused by the guard, so correctness holds; the reviewer could not construct the path and called its reachability a guess |
| `APPROVAL_EXPIRY` has no lock-order test of its own, though `RECOVER` and `RESERVATION_REAP` both have one | A gap in cover, not behaviour |

Known shortcuts, each marked `ponytail:` in the code: read tools are run again on a replay; the reservation's worst case is estimated from characters; no `Retry-After` header on 429.

## Blockers

For finishing Phase 2:

1. Nothing blocks tracing or the model any more: Gemini answers through the gateway and traces go to a local Langfuse. Classification and summary calls are possible and not built.
2. Tracing: decided 2026-12-19, Langfuse Cloud (Hobby); waiting for its keys in `.env`. RAGFlow runs locally (Phase 3) and needs Docker to have about 16 GiB; it has 11.5 GiB. Business read tools are deferred by the owner.
3. The console signs in: `platform-infra` #20 routes `/bff/**` on the agent's host and gives this API its own audience,
   `platform-bff` #5 proxies to it. Both merged 2026-12-21; `console-check` is 10 of 10.
4. This repository has a remote (`brewflocktechnologies-ui/platform-aiagent`, public) and its work is merged into `dev`
   as pull request #1. `platform-db`'s schema is merged as its #19.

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

386 tests, all passing, on 2026-12-22 (232 unit, 154 integration; PRODUCTOPS-53 added 20 unit tests); details and what was not run in `docs/testing/TEST_REPORT.md`.

CI runs `static`, `integration` and `image` on every pull request. Its first run, on #1, failed in the `integration` job at
`actions/checkout`: the workflow asked for a `PLATFORM_DB_TOKEN` secret that does not exist, and platform-db is public, so
none is needed. Fixed on `story/ci-platform-db-checkout`; the job has not yet been seen passing.

## Architecture decisions

Index: `docs/adr/README.md`. Nineteen accepted; ADR-0002 by the owner on 2026-12-19, ADR-0014 revised in Phase 1.

## Next tasks

1. Phase 4, what is left: the three partly covered threats of `docs/security/THREAT_TESTS.md`. `ticket.create` and `handoff.escalate` wait for the decision on platform-core data.
2a. The rest of knowledge: an ingestion API, PDF and longer documents in the evaluation corpus.
3. Green CI: the `integration` job has never completed, so nothing here is proven on a runner, only on this machine.
4. Criterion B's last mile (a person signing in with their own hands) and N (nothing has run on a server).
5. Owner: whether RAGFlow's and Langfuse's stores stay in this repository's Compose files. Two backup gaps belong to
   `platform-infra` and have no work item: a dump carries no roles, and the `langfuse` database is not dumped.
5. A reranker for RAGFlow, if a provider for one is chosen: it is what would make the evidence floor reliable.

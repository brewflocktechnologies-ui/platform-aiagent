# Component architecture

Status: Phase 0 design, 2026-12-19. One process, one package, modules with enforced import rules (ADR-0003).

## 1. Modules and dependencies

```mermaid
flowchart TB
  api --> runtime
  api --> safety
  api --> persistence
  api --> admin_views[cost, memory, evaluation views]
  runtime --> spec
  runtime --> prompts
  runtime --> models
  runtime --> tools
  runtime --> safety
  runtime --> memory
  runtime --> cost
  tools --> knowledge
  tools --> mcp_adapter
  tools --> safety
  models --> cost
  memory --> persistence
  cost --> persistence
  safety --> persistence
  tools --> persistence
  observability -.-> api
  observability -.-> runtime
```

Arrows mean "may import". Not allowed, and checked by import-linter: anything importing `api`; `runtime` importing an adapter implementation, FastAPI, or a provider or MCP SDK; `safety` or `cost` importing `runtime`; any module but `models` holding a model client; any module but `persistence` opening a database connection.

## 2. Module contracts

| Module | Responsibility | Public surface | Owner agent |
|---|---|---|---|
| `spec` | AgentSpec schema, load, validate, hash | `AgentSpec`, `load_spec(path)` | Runtime |
| `prompts` | Prompt parts by name and version; Langfuse lookup with repository fallback | `PromptStore.get(name) -> Prompt(text, version, source)` | Runtime |
| `runtime` | Graph, state, nodes, limits, context assembly, run lifecycle (lease, sweep, cancel) | `RunService.start(...)`, `.resume(...)`, `.cancel(...)`; `assemble_context(...)` | Runtime |
| `models` | Profiles, routing by task category, client to the gateway, usage normalisation, mock model | `ModelRouter.for_task(category, budget_state) -> ModelHandle`; `ModelHandle.invoke/stream` | Runtime |
| `cost` | Price versions, estimate, reserve, settle, reap, reports, reconciliation | `Budget.reserve(...) -> Reservation`, `.settle(...)`; `price(usage, model, at)` | Runtime |
| `tools` | Registry, executor, native tools, `SupportDesk` port and local implementation | `ToolRegistry`, `ToolExecutor.execute(call, principal, approval)` | Runtime |
| `mcp_adapter` | Server configuration, discovery, hash pinning, call | `discover() -> list[ToolSpec]`, `call(...)` | Security |
| `knowledge` | `KnowledgePort`, RAGFlow adapter, in-memory adapter, tenant to dataset map | `search(query, scope, top_k, filters) -> list[Passage]` | Knowledge |
| `memory` | Conversation summary, episodes, facts. Stores and retrieves; never calls a model | `MemoryService.recall(principal, query)`, `.write_fact(...)`, `.store_episode(...)` | Runtime |
| `safety` | Policy decision for a tool call; input and output checks; approvals; audit writer | `decide(call, principal, spec) -> Allow, Deny, NeedApproval`; `check_input`, `check_output`; `Approvals` | Security |
| `persistence` | Pools, tenant transaction, repositories | `tenant_tx(principal)`; repository functions | Platform |
| `observability` | Logging setup, tracer providers, metrics instruments, redaction | `setup(...)`, `metrics` | Platform |
| `api` | App, auth, routes, error model, idempotency, rate limit, streaming | HTTP | UI and Platform |
| `evaluation` | Dataset loader, graders, runner, report | `run_suite(live=False)` | QA |
| `admin` | Commands: seed, prune, reap, reconcile, approve MCP server | CLI | Platform |

## 3. Graph state

Typed state kept in checkpoints. It holds identifiers and working data, never credentials.

| Field | Content |
|---|---|
| `principal` | Tenant id, user id, roles, as verified at run start |
| `conversation_id`, `run_id` | Server-minted; the run id is the checkpoint thread |
| `versions` | AgentSpec, prompt, price versions pinned for the run |
| `messages` | Model-facing messages for this run |
| `pending_calls` | Tool calls requested, with policy decision and approval id |
| `passages` | Retrieved passages used, for citations |
| `counters` | Model calls, tool calls, tokens, cost, consecutive denials, executing time so far |
| `task_category` | From the first classification step |
| `outcome` | Completed, failed, escalated, limit reached, with reason |

## 4. Nodes

| Node | Kind | Does | Leaves on |
|---|---|---|---|
| `precheck` | Code | Input size and pattern checks; redaction of secrets (card numbers, passwords, keys), not of identifiers the tools need; run limits initialised | Blocked input goes straight to `respond` with a fixed message |
| `assemble_context` | Code, one economy call when a summary is due | Classifies the task, builds the model input within budget | Always to `call_model` |
| `call_model` | Model | Reserve, invoke through the router, settle, record | Tool calls to `tool_policy`; answer to `verify_output`; limit reached to `respond` |
| `tool_policy` | Code | For each requested call: registry lookup, schema validation, grant, tenant scope, risk class, approval mode. Writes approval rows. Runs again after a decision, taking arguments from the approval rows | Any approval pending to `await_approval`; otherwise always to `execute_tools`, which emits the result or the typed denial for every call |
| `await_approval` | Code | One `interrupt()` | Always back to `tool_policy` |
| `execute_tools` | Code | For each call: return the stored result if it already ran; otherwise run with timeout, idempotency key, audit. Every call in the batch gets one result; results are fenced | To `call_model` |
| `verify_output` | Code | Whole-answer checks: citations present when knowledge was used; claimed actions match tool results; no prompt leakage. Link, image and secret filtering already ran on the stream | To `respond`; one retry to `call_model` on a fixable failure, with the streamed text retracted |
| `respond` | Code | Persists the assistant message, sources and outcome; emits the final events | End |

Context assembly order, and the order parts are dropped when over budget (last dropped first): system and safety rules; AgentSpec summary; tool descriptions; user context; recent turns; retrieved passages; memory; conversation summary; older turns.

## 5. Tool execution lifecycle

```mermaid
stateDiagram-v2
  [*] --> requested: model emits tool call
  requested --> denied: unknown tool, bad arguments, not granted, wrong scope, R3
  requested --> awaiting_approval: approval mode not none
  requested --> allowed: approval mode none
  awaiting_approval --> allowed: approved or edited, re-validated by policy, hash matches
  awaiting_approval --> denied: rejected or expired
  allowed --> executed: ok
  allowed --> failed: timeout or error (typed, no raw exception to the model)
  allowed --> skipped_duplicate: already ran, stored result returned
  denied --> [*]
  executed --> [*]
  failed --> [*]
  skipped_duplicate --> [*]
```

Every transition writes a `tool_execution` row and an audit row. Retries apply only to tools marked idempotent and only on transient errors.

## 6. Data model outline

Detail belongs to the migrations in `platform-db`. All tables carry `tenant_id`, `uuid` ids and `timestamptz` in UTC unless marked global.

| Schema | Table | Key content |
|---|---|---|
| `agent` | `conversation` | User, title, summary, pinned spec version, status |
| | `message` | Conversation, role, content, sources, run |
| | `run` | Conversation, kind (turn or close), status, outcome, versions, epoch, lease owner and expiry, cancel flag, counters. Its id is the checkpoint thread id |
| | `run_event` | Increasing id, conversation, run, type, payload |
| | `pending_work` (global, identifiers only) | Tenant, kind, reference, due time |
| | `tenant_release` | Pinned AgentSpec version, enabled flag |
| | `tool_execution` | Run, tool-call id, tool, argument hash, redacted arguments, decision, status, stored result, duration |
| | `approval` | Run, tool-call id, tool, arguments, action hash, mode, requester, status, reviewer, expiry, consumed-at |
| | `audit_event` | Actor, action, target, hashes, outcome, correlation id. Insert-only |
| | `idempotency_request` | Key, request hash, status, response |
| | `feedback` | Message, rating, comment, trace id |
| | `tenant_dataset` | Tenant to RAGFlow dataset ids, each with an audience |
| | `mcp_tool_pin` (global) | Server, tool, definition hash, risk class, approved by |
| | `rate_window` | Scope, window, count |
| | `price_version`, `model_price` (global) | Effective-dated prices per token category |
| | `budget`, `budget_balance`, `reservation` | Limits, balances, holds; one global platform row behind two functions |
| | `model_invocation` | One row per attempt: tokens by category, cost, model, latency, fallback, versions, run, node, task |
| | `demo_customer`, `demo_ticket`, `handoff` | Seeded demonstration data |
| `agent_memory` | `memory_episode`, `memory_fact` | As in ADR-0015 |
| `agent_checkpoint` | The checkpointer's four tables | No `tenant_id`; ADR-0005 |

## 7. File ownership for implementation

One agent writes a module at a time; nobody edits another owner's module without a handover.

| Owner | Paths |
|---|---|
| Runtime engineer | `spec`, `prompts`, `runtime`, `models`, `cost`, `tools`, `memory` |
| Knowledge engineer | `knowledge`, the RAGFlow Compose directory, the evaluation corpus |
| Security engineer | `safety`, `mcp_adapter`, `api/auth`, security tests |
| Platform engineer | `persistence`, `observability`, `admin`, Compose files, `tasks.py`, CI, the pull requests in `platform-db` and `platform-infra` |
| UI engineer | `ui/`, `api/routes`, streaming |
| QA engineer | `evaluation`, `tests/` other than unit tests written with each module, the test report |
| Architect | `docs/adr`, `docs/architecture`, review of every merge across module boundaries |

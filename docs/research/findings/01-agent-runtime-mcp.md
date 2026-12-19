# 01 — Agent runtime, LangGraph, MCP, memory and evaluation

Phase 0 research (no code). Date checked for every source: **2026-12-19**.

How to read the status marks:

- **Verified (primary, raw)** — I read the raw primary text myself: PyPI JSON metadata, package source from the published wheel, the MCP spec pages, the MCP `schema.ts`, the OpenAI PDF text.
- **Verified (primary, summarised)** — the primary page was fetched, but read through a summarising fetch tool. Quoted API names and numbers come from that summary; re-read the page before pinning a design to an exact default.
- **Unverified** — could not be confirmed from a primary source in this pass.

---

## (a) Findings

### Q1. Vendor guidance — implementable rules only

**Anthropic, "Building effective agents" (19 Dec 2024)** — Verified (primary, summarised)

- Workflow = LLMs and tools on predefined code paths; agent = the LLM directs its own process and tool use. Use the simplest thing that works; add agentic behaviour only when it measurably improves outcomes.
- Agent loop must read ground truth from the environment each step (tool results), pause for humans at checkpoints or when blocked, and have a stopping condition such as a maximum iteration count.
- Tool design ("agent-computer interface"): invest as much as in a human UI; describe usage, edge cases, input formats and boundaries against sibling tools; make mistakes hard by shaping arguments (poka-yoke); test with many inputs and iterate.
- Frameworks: understand the code underneath; abstraction that hides prompts and responses is a debugging liability.
- The page itself notes that tooling has changed since publication.

**Anthropic, "Effective context engineering for AI agents" (29 Sep 2025)** — Verified (primary, summarised)

- Context is a finite resource with diminishing returns ("context rot"); recall degrades as the window fills.
- System prompt at the "right altitude": neither hardcoded if-else nor vague. Start minimal, add instructions for observed failures.
- Tool set: minimal, self-contained, non-overlapping. If a human cannot say which tool applies, the agent cannot either.
- Just-in-time retrieval: keep lightweight identifiers (ids, paths, queries) in context and load the data at runtime; a hybrid (some pre-loaded, some fetched) is acceptable.
- Compaction: summarise near the limit and restart with the summary; tune the summary prompt for recall first, then precision. Clearing old tool results is the lightest-touch form.
- Structured note-taking: persist notes outside the window and reload.
- Sub-agents return condensed summaries, "often 1,000-2,000 tokens".

**Anthropic, "Writing effective tools for AI agents" (11 Sep 2025)** — Verified (primary, summarised)

- Few tools aimed at high-impact workflows; do not wrap every API endpoint. Consolidate chained calls into one tool (their example: `schedule_event` instead of `list_users` + `list_events` + `create_event`).
- Namespace tools by service and resource.
- Return high-signal fields, not low-level identifiers; resolve opaque ids to names where possible.
- Offer a `response_format` enum (`"concise"` / `"detailed"`); concise used about one third of the tokens in their example.
- Paginate, filter, truncate with sensible defaults. Claude Code caps a tool response at 25,000 tokens by default.
- Errors must be actionable (say what to fix), not codes or tracebacks.
- Unambiguous parameter names (`user_id`, not `user`).
- Improve tools by evaluation: realistic multi-call tasks, verifiable outcomes, held-out set; track accuracy, runtime, tool-call count, tokens, tool errors.

**Anthropic, "How we built our multi-agent research system" (13 Jun 2025)** — Verified (primary, summarised)

- Agents use about 4x the tokens of chat; multi-agent about 15x. Multi-agent is economic only for high-value tasks.
- Poor fit for multi-agent: all agents need the same context, many inter-agent dependencies, few parallelisable subtasks, real-time coordination.
- Production: errors compound in stateful agents, so resume from the failure point instead of restarting; combine model adaptability with deterministic safeguards (retries, checkpoints); deploy so running agents are not disrupted (rainbow deployments).
- Evaluation: start with about 20 real queries; judge outcomes, not fixed step sequences; one LLM-judge prompt giving a 0.0-1.0 score and pass/fail.

**Anthropic, "Scaling Managed Agents: Decoupling the brain from the hands" (8 Apr 2026; authors Lance Martin, Gabe Cemaj, Michael Cohen)** — Verified (primary, summarised). The post exists at the date the PRD cites.

- Three parts: **session** (append-only event log, lives outside the context window), **harness** (the loop that calls the model and routes tool calls), **sandbox** (execution environment). Brain = model + harness; hands = sandboxes and tools.
- Interfaces named: `execute(name, input) -> string` for any hand, `provision({resources})`, `wake(sessionId)`, `getSession(id)`, `emitEvent(id, event)`, `getEvents()`.
- The harness is stateless and disposable: a crashed harness is replaced and resumes from the last session event. A container failure reaches the model as a tool-call error.
- Credentials never reach the place where model-generated code runs. MCP OAuth tokens sit in a vault; a proxy holding a session-bound token makes the external call; the harness never sees credentials.
- Compaction and trimming are irreversible, so durable storage (session) is separated from context management (harness decides what to pass to the model).
- Reported effect: "p50 TTFT dropped roughly 60%" and "p95 dropped over 90%".
- Scope caveat: this describes Anthropic's hosted product for agents that run code in sandboxes. It is an architecture reference, not a requirement to run sandboxes.

**OpenAI, "A practical guide to building agents"** — Verified (primary, raw: PDF text, 34 pages; PDF created 7 Apr 2025. The web page of the same guide is dated 15 Jan 2026 — Verified (primary, summarised))

- "Our general recommendation is to maximize a single agent's capabilities first."
- Split into several agents only for (1) complex logic with many conditional branches, (2) tool overload — and the problem is similarity/overlap, not count: "more than 15 well-defined, distinct tools" can work while "fewer than 10 overlapping tools" can fail.
- A run is a loop until an exit condition: a final-output tool call, a structured output, an error, or a maximum number of turns.
- Prompt templates with policy variables are the suggested way to manage complexity before going multi-agent.
- Guardrails are a layered defence; no single one is enough. Combine LLM-based checks, rules (regex, blocklists, length limits) and moderation.
- Human intervention triggers: exceeding failure thresholds (retries/actions), and high-risk actions (sensitive, irreversible, high stakes — cancelling orders, large refunds, payments).

**OpenAI Agents SDK (Python) — guardrails and handoffs** — Verified (primary, summarised)

- Guardrail types: input, output, tool (before and after each guarded function-tool call).
- Input guardrails run only for the first agent by default; output guardrails only for the agent producing the final output.
- Input guardrails default to `run_in_parallel=True` (agent may already have used tokens and run tools when cancelled); `run_in_parallel=False` blocks so the agent never starts on a tripwire.
- Tripwire exceptions: `InputGuardrailTripwireTriggered`, `OutputGuardrailTripwireTriggered`, `ToolInputGuardrailTripwireTriggered`, `ToolOutputGuardrailTripwireTriggered`.
- A handoff is exposed to the model as a tool named `transfer_to_<agent_name>`; by default the receiving agent sees the whole prior conversation; `input_filter` narrows it.

### Q2. LangGraph — current state

**Versions (PyPI JSON, 2026-12-19)** — Verified (primary, raw)

| Package | Latest stable | Released | `requires_python` |
|---|---|---|---|
| `langgraph` | 1.3.5 | 2026-12-18 | >=3.11 |
| `langgraph-checkpoint` | 4.4.1 | 2026-12-16 | >=3.11 |
| `langgraph-checkpoint-postgres` | 3.3.0 | 2026-12-10 | >=3.11 |
| `langgraph-prebuilt` | 1.2.0 | 2026-12-18 | >=3.11 |
| `langchain` | 1.7.0 | 2026-12-15 | >=3.11,<4.0 |
| `langchain-core` | 1.9.5 | 2026-12-14 | >=3.11,<4.0 |

- Pins: `langgraph` 1.3.5 needs `langchain-core>=1.4.7,<2`, `langgraph-checkpoint>=4.4.1,<5`. `langchain` 1.7.0 needs `langgraph>=1.3.2,<1.4.0`, `langchain-core>=1.9.4,<2`. `langgraph-checkpoint-postgres` 3.3.0 needs `psycopg>=3.2.0`, `psycopg-pool>=3.2.0`, `langgraph-checkpoint>=4.3.0,<5`.
- Release history: `langgraph` 1.0.0 on 2025-10-17, 1.1.0 on 2026-03-10, 1.2.0 on 2026-05-12, 1.3.0 on 2026-12-08. Four patch releases in the eleven days before this check: pin exact versions.
- Python 3.10 dropped in `langgraph` 1.3.0 and `langchain` 1.5.0 / `langchain-core` 1.8 (changelog). Highest supported Python version: Unverified (classifiers not checked).

**Durable execution** — Verified (primary, summarised; defaults confirmed in wheel source)

- A checkpoint is written per super-step, per thread. Per-task writes inside a super-step go to `checkpoint_writes` ("pending writes"): if one node fails, nodes that succeeded in the same super-step are not re-run on resume.
- `durability` keyword on `invoke`/`stream`/`astream`: `"exit"` (persist only when the run exits), `"async"` (persist while the next step runs; a crash can lose the latest checkpoint), `"sync"` (persist before the next step starts). Type is `Literal["sync","async","exit"]`; **default is `"async"`** (source: `pregel/main.py`).
- Resume a failed run with `graph.invoke(None, config)`; answer an interrupt with `Command(resume=...)`.
- Node execution is at-least-once: a retry or a resume re-runs the whole node function. Side effects need idempotency keys derived from durable state; the docs say to use `durability="sync"` for the pattern that persists a generated key before the side effect.
- `RunControl.request_drain()` stops a run cooperatively after the current super-step (`GraphDrained`); resume with `invoke(None, config)` (since 1.2.0).

**`interrupt()` / `Command(resume=...)`** — Verified (primary, summarised)

- `from langgraph.types import interrupt, Command`. Needs a checkpointer and a `thread_id`. Payload must be JSON-serialisable.
- "The node restarts from the beginning of the node where the `interrupt` was called when resumed." Everything before `interrupt()` in that node runs again.
- Docs' rules: side effects before `interrupt` must be idempotent (better: put them after, or in a separate node); do not wrap `interrupt()` in a broad `try/except` (it works by raising); matching of multiple interrupts in one node is "strictly index-based", so do not reorder or conditionally skip them.
- Surfacing: with `version="v2"`, `invoke` returns a `GraphOutput` with `.value` and `.interrupts`; without it, `result["__interrupt__"]`. Parallel interrupts are resumed with a map `{interrupt.id: value}`.
- `interrupt()` inside a tool is supported. `interrupt_before` / `interrupt_after` are documented as debugging breakpoints, "not recommended for human-in-the-loop workflows".

**`AsyncPostgresSaver`** — Verified (primary, raw: package README and wheel source 3.3.0)

- Import `from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver`. Constructor: `AsyncPostgresSaver(conn, pipe=None, serde=None)`; `conn` may be a psycopg 3 `AsyncConnection` or an `AsyncConnectionPool`.
- `from_conn_string()` opens **one** connection with `autocommit=True, prepare_threshold=0, row_factory=dict_row`. For a pool you build it yourself and must pass the same settings: README states `autocommit=True` and `row_factory=dict_row` are required (otherwise `setup()` may not commit and reads fail with `TypeError: tuple indices must be integers or slices, not str`).
- `await checkpointer.setup()` must be called by the application the first time. It creates `checkpoint_migrations`, `checkpoints`, `checkpoint_blobs`, `checkpoint_writes` and applies a versioned `MIGRATIONS` list, recording each version in `checkpoint_migrations`. It is idempotent and it is DDL.
- Retention APIs exist in 3.3.0: `adelete_thread(thread_id)` and `aprune(thread_ids, *, strategy="keep_latest")` (strategies `"keep_latest"` / `"delete"`; `"keep_latest"` raises `NotImplementedError` for threads using `DeltaChannel`; concurrent prunes can raise `SerializationFailure` / `DeadlockDetected`). No built-in TTL: docs say to prune on a schedule.
- Growth: by default every super-step stores the full value of every changed channel, so long message threads grow quickly. `DeltaChannel` (beta, `langgraph>=1.2`) stores deltas; a deepagents note warns rollback is not supported once threads are persisted with it.
- Serialisation: `JsonPlusSerializer` (msgpack). README security note: set `LANGGRAPH_STRICT_MSGPACK=true` or pass `allowed_msgpack_modules` so a compromised database cannot cause code execution on deserialisation. `EncryptedSerializer.from_pycryptodome_aes()` reads `LANGGRAPH_AES_KEY`.
- Scoping: `thread_id` is the primary key for a conversation's checkpoints; `checkpoint_ns` is `""` for the root graph; `checkpoint_id` selects one checkpoint. The checkpoint tables have **no tenant column**.

**Streaming** — Verified (primary, summarised)

- `stream_mode` values: `values`, `updates`, `messages`, `custom`, `checkpoints`, `tasks`, `debug`; plus `tools` (needs `langgraph>=1.2.25`) emitting `tool-started`, `tool-output-delta`, `tool-finished`, `tool-error`, each with `tool_call_id`.
- `version="v2"` (since `langgraph` 1.1): every chunk is `{"type": <mode>, "ns": <tuple>, "data": ...}`. `messages` data is `(token, metadata)`; metadata carries `langgraph_node` and `tags`. `custom` data is written with `get_stream_writer()`.
- **`stream_events()` / `astream_events()` with `version="v3"` on graphs and agents is deprecated as of `langchain` 1.7.0 (15 Dec 2026)** and will be removed; the replacement is `stream()` / `astream()` with stream modes and `version="v2"`. (v3 had only been introduced in May 2026.)
- With HITL: detect an interrupt as an `updates` part containing `"__interrupt__"`.
- PII caveat: before `langchain` 1.7.0, streamed tokens can show PII before middleware redacts state. With `PIIMiddleware(apply_to_output=True)` the reply arrives as one message, not token by token.

**`recursion_limit`** — Verified (primary, raw: wheel source)

- `DEFAULT_RECURSION_LIMIT` in `langgraph` 1.3.5 is **10007**, overridable by env `LANGGRAPH_DEFAULT_RECURSION_LIMIT`. Exceeding it raises `GraphRecursionError`.
- The `create_agent` docs page says an agent "stops only at its recursion limit", which `create_agent` sets to 9,999 steps — Verified (primary, summarised).
- So the framework default is no longer a practical cost or loop guard (0.x default was 25 — from memory, Unverified).

**Store (long-term memory)** — Verified (primary, summarised)

- `BaseStore` (`langgraph.store.base`): `put/get/delete/search/list_namespaces` and `aput/aget/adelete/asearch/alist_namespaces`. `asearch(namespace_prefix, *, query=None, filter=None, limit=10, offset=0)`.
- Namespaces are tuples of strings; search matches by prefix. `Item` has `value`, `key`, `namespace`, `created_at`, `updated_at`, and `score` on semantic queries.
- Semantic index: `index={"embed": ..., "dims": N, "fields": [...]}`; per-write `index=[...]` or `index=False`.
- Postgres: `from langgraph.store.postgres import PostgresStore` (shipped in `langgraph-checkpoint-postgres`), `store.setup()`. `AsyncPostgresStore` is named in the docs.
- Access in a node: `runtime: Runtime[Context]` then `runtime.store`; in a tool: `runtime: ToolRuntime[Context]` then `runtime.store`, `runtime.context`, `runtime.state`.
- Unverified: whether `PostgresStore` semantic search requires pgvector, and whether it supports TTL.

**`create_react_agent` vs `create_agent`** — Verified (primary, summarised)

- `langgraph.prebuilt.create_react_agent` is **deprecated** since LangGraph v1; the replacement is `from langchain.agents import create_agent` (`prompt=` became `system_prompt=`). `langchain` must be installed; `langgraph` + `langchain-core` alone do not provide it.
- `create_agent` parameters seen in docs: `model`, `tools`, `system_prompt`, `middleware`, `response_format`, `checkpointer`, `store`, `context_schema`, `state_schema`, `name`. Per-run data via `context=`.
- Middleware (`from langchain.agents.middleware import ...`) is the customisation primitive. Relevant built-ins and documented defaults:
  - `SummarizationMiddleware(model, trigger=..., keep=("messages", 20))` — no automatic trigger unless `trigger` is set.
  - `ContextEditingMiddleware(edits=[ClearToolUsesEdit(trigger=100000, keep=3)])`.
  - `ModelCallLimitMiddleware(thread_limit, run_limit, exit_behavior="end")`; `ToolCallLimitMiddleware(tool_name, thread_limit, run_limit, exit_behavior="continue")` — limits default to none.
  - `ToolRetryMiddleware` / `ModelRetryMiddleware` (`max_retries=2`, `backoff_factor=2.0`, `initial_delay=1.0`, `max_delay=60.0`, `jitter=True`, `on_failure="continue"`).
  - `ModelFallbackMiddleware`, `PIIMiddleware(pii_type, strategy="redact"|"block"|"mask"|"hash")`, `LLMToolSelectorMiddleware`, `ToolSearchMiddleware` (beta), `TodoListMiddleware`, `ModelRefusalMiddleware`.
  - `HumanInTheLoopMiddleware(interrupt_on={tool: {"allowed_decisions": [...]}}, interrupt_mode="batched"|"per_call")`. Decisions: `approve`, `edit`, `reject`, `respond`. Docs: use `reject`, not `respond`, to deny a side-effecting tool, because `respond` counts as a successful result. `per_call` (needs `langchain>=1.4.6`) is recommended for new agents and is planned to become the default. Resume: batched `Command(resume={"decisions": [...]})`; per-call `Command(resume={interrupt.id: {...}})`. The tool runs only after its decision.
- Hooks for custom middleware: `@before_model`, `@after_model`, `@dynamic_prompt`, `@wrap_tool_call`.
- Removed/moved in v1: `MessageGraph` (use `StateGraph` with a `messages` key), `ValidationNode`, pydantic agent state variants, `HumanInterrupt*` types (now `langchain.agents.middleware.human_in_the_loop`).
- Unchanged per the migration page: custom `StateGraph` graphs, checkpointers, `interrupt()`, `Command`, `Send`. v1 is described as "largely backwards compatible".

**Structured output** — Verified (primary, summarised)

- `response_format=` accepts a schema type (auto-selects), `ToolStrategy(schema, tool_message_content=..., handle_errors=...)` or `ProviderStrategy(schema, strict=...)`. Result in `result["structured_response"]`.
- `ToolStrategy.handle_errors` defaults to `True`: validation errors are fed back to the model as a `ToolMessage` and it retries. Exceptions: `StructuredOutputValidationError`, `MultipleStructuredOutputsError` (`langchain.agents.structured_output`).
- On model refusal `ToolStrategy` ends without a `structured_response`; add `ModelRefusalMiddleware` (`langchain>=1.4.9`) to raise instead.

**Node retries, timeouts, error handlers (Graph API)** — Verified (primary, summarised)

- `RetryPolicy(max_attempts=3, initial_interval=0.5, backoff_factor=2.0, max_interval=128.0, jitter=True, retry_on=default_retry_on)`, attached with `add_node(..., retry_policy=...)`. Default `retry_on` skips programming errors such as `ValueError`/`TypeError`; for `httpx`/`requests` only 5xx is retried.
- `add_node(..., timeout=...)` accepts seconds or `TimeoutPolicy(run_timeout, idle_timeout)`; **async nodes only**; raises `NodeTimeoutError` (since 1.2.0).
- `add_node(..., error_handler=...)` runs after retries are exhausted; signature `(state, error: NodeError)`; may return `Command(goto=...)`. `interrupt()` is not routed to it.
- `set_node_defaults(retry_policy=..., error_handler=..., timeout=..., cache_policy=...)`; not inherited by subgraphs.

### Q3. MCP

**Specification** — Verified (primary, raw)

- Current revision: **`2026-07-28`** (`/specification/latest` resolves to it). Previous: `2025-11-25`.
- Major changes in `2026-07-28`:
  - Protocol is **stateless**: the `initialize` handshake and the `Mcp-Session-Id` header are removed. Each request carries protocol version and client capabilities in `_meta` (`io.modelcontextprotocol/protocolVersion`, `.../clientCapabilities`).
  - `server/discover` is mandatory for servers.
  - Servers no longer initiate requests. Elicitation uses Multi Round-Trip Requests: the result has `resultType: "input_required"` with `inputRequests`; the client retries with `inputResponses` (and `requestState`). Every result has a required `resultType`.
  - The GET endpoint and `resources/subscribe` are replaced by `subscriptions/listen`. SSE resumability (`Last-Event-ID`) is removed: a broken stream loses the in-flight request and the client must re-issue it.
  - Tasks moved out of core into the extension `io.modelcontextprotocol/tasks`.
  - `tools/list` results carry `ttlMs` and `cacheScope`; servers SHOULD return tools in deterministic order.
  - Streamable HTTP POSTs require `Mcp-Method` / `Mcp-Name` headers.
  - Deprecated: Roots, Sampling, Logging; Dynamic Client Registration (RFC 7591) in favour of Client ID Metadata Documents.
- Deprecation policy: minimum twelve-month window.

**Transports** — Verified (primary, raw)

- Two standard transports: **stdio** and **Streamable HTTP** (each message is an HTTP POST to one endpoint; the reply is JSON or a request-scoped SSE stream).
- The old **HTTP+SSE transport is Deprecated** ("deprecated since protocol version `2025-03-26`", reclassified under the lifecycle policy in `2026-07-28`). The LangChain migration page gives a different origin date (2024-11-05); the spec changelog is the authority.
- Streamable HTTP security: servers MUST validate the `Origin` header; SHOULD bind to localhost when local; SHOULD authenticate all connections.

**Authorization** — Verified (primary, raw)

- Authorization is OPTIONAL. HTTP transports SHOULD follow the spec; stdio SHOULD NOT and takes credentials from the environment.
- Based on OAuth 2.1 (draft-13). The MCP server is an OAuth resource server; the MCP client is an OAuth client.
- Servers MUST implement Protected Resource Metadata (RFC 9728); clients MUST use it to find the authorization server, and MUST support both RFC 8414 and OpenID Connect discovery.
- Clients MUST send the RFC 8707 `resource` parameter in authorization and token requests, naming the MCP server's canonical URI.
- Servers MUST validate that a token was issued for them as audience. "MCP servers MUST NOT accept or transit any other tokens." Clients MUST NOT send a server a token not issued by that server's authorization server. Tokens MUST NOT go in the query string.
- Clients MUST validate `iss` (RFC 9207) when present; client credentials are bound to the issuing authorization server.
- Step-up: `403` with `WWW-Authenticate: Bearer error="insufficient_scope", scope="..."`; the client requests the union of old and new scopes, with retry limits.

**Tool annotations** — Verified (primary, raw: `schema.ts` and tools page)

- `ToolAnnotations`: `readOnlyHint` (default false), `destructiveHint` (default true), `idempotentHint` (default false), `openWorldHint` (default true), plus `title`.
- Schema comment: all properties "are **hints**. They are not guaranteed to provide a faithful description of tool behavior"; "Clients should never make tool use decisions based on `ToolAnnotations` received from untrusted servers." Tools page: clients MUST consider annotations untrusted unless from trusted servers.
- Tool errors: protocol errors are JSON-RPC errors; execution errors are results with `isError: true` and SHOULD be given to the model so it can self-correct.
- Tool names: SHOULD be 1-128 chars from `[A-Za-z0-9_.-]`, unique per server only; aggregating clients SHOULD prefix with a server identifier.
- Clients SHOULD: confirm sensitive operations with the user, show tool inputs before calling, validate tool results before passing to the model, set timeouts, log tool use.

**Security Best Practices page** — Verified (primary, raw)

- Sections: Confused Deputy; Token Passthrough; SSRF; **State Handle Hijacking** (replaces "Session Hijacking", which now exists only in the `2025-11-25` version of the page); Local MCP Server Compromise; OAuth Authorization URL Validation; stdio Transport Security in Proxy Scenarios; Mix-Up Attacks; Localhost Redirect URI Impersonation; CIMD Trust Policies; Scope Minimization.
- SSRF applies to a server-deployed MCP client: it fetches OAuth metadata URLs supplied by the MCP server. Clients SHOULD require HTTPS, block private/loopback/link-local ranges (including `169.254.169.254`), validate redirect targets, and operators SHOULD consider an egress proxy. Do not hand-roll IP parsing.
- State handles: servers MUST NOT treat possession of a handle as authentication; SHOULD bind handles to the authenticated user.
- **The page does not mention tool poisoning, rug pulls or prompt injection through tool descriptions.**

**Tool poisoning / rug pull** — Verified (vendor blog, summarised; not a standard)

- Invariant Labs (1 Apr 2025): tool poisoning = instructions hidden in tool descriptions, visible to the model and not to the user; rug pull = the server changes a description after approval; shadowing = one server's description alters how the agent uses another server's tool.
- Mitigations listed there: show full descriptions, pin server/tool versions and verify descriptions with a hash or checksum, isolate servers from each other.
- No official MCP page prescribes description hashing. It is a client-side control we would design ourselves. `ttlMs`/`cacheScope` and `notifications/tools/list_changed` define when a list may legitimately change, which is where a hash check would hook in.

**Python SDK (`mcp`)** — Verified (primary, raw: PyPI) / migration details Verified (primary, summarised)

- Latest: **`mcp` 2.4.0** (2026-12-18), Python >=3.11. v2.0.0 shipped 2026-07-28. Latest v1 line: **1.30.0** (2026-09-07); "The v1.x maintenance line keeps receiving critical bug fixes and security patches."
- v2 breaking changes: `FastMCP` class renamed `MCPServer`; `McpError` -> `MCPError`; `streamablehttp_client` removed in favour of `streamable_http_client`; new high-level `Client` (default `mode="auto"`, probes `server/discover`); WebSocket transport removed; `httpx` replaced by `httpx2`; `LATEST_PROTOCOL_VERSION` is `"2026-07-28"`.
- SSE client/server helpers still appear in v2 (not removed).

**LangChain MCP integration** — Verified (primary, raw: PyPI + GitHub API) / API details Verified (primary, summarised)

- **`langchain-mcp-adapters` is end-of-line**: latest 0.3.2 (2026-08-06), pins `mcp>=1.24.0,<2.0.0`, and the GitHub repository is **archived** (last push 2026-09-16). `MultiServerMCPClient` cannot be used with `mcp` 2.x or the `2026-07-28` protocol features.
- Replacement since `langchain` 1.4.0 (1 Sep 2026): the **`langchain.mcp`** namespace, installed as `langchain[mcp]` (extra pulls `fastmcp>=4.0.11`; `fastmcp` latest 4.2.10, 2026-12-15). It is **beta** (`LangChainBetaWarning`).
- API: `async with MCPAdapter(target) as adapter: tools = await adapter.list_tools()`. Target: an http(s) URL, a script `Path` (stdio), a `{"mcpServers": {...}}` dict, an in-process server, or a prebuilt `fastmcp.Client`. A plain string must look like a URL (deliberate guard against launching a local file).
- Multi-server: tools are prefixed `{server}_{tool}`. One legacy-only server in a shared `MCPConfig` drops the whole fleet to the legacy era; `ClientGroup` keeps a per-server era and per-server auth.
- Behaviour: 300-second per-request timeout by default; `isError=True` becomes a `ToolMessage(status="error")`; timeouts and dropped connections become error `ToolMessage`s (`langchain[mcp]>=1.5.3`); a timed-out call may still run on the server. Structured content goes to `ToolMessage.artifact` (`MCPToolArtifact.structured_content`), not to the model-visible text. Annotations are exposed under `tool.metadata["mcp"]`.
- Elicitation surfaces as a LangGraph interrupt, resumed with `Command(resume={"responses": {...}})`; "Resuming reruns the tool from the beginning". Sampling and roots requests raise an error.
- Auth: `Client(url, auth=<bearer token> | "oauth" | httpx.Auth)`. Tokens are in memory unless a `token_storage` is supplied. Per-user tokens: build the client per run with that user's token.
- Removed relative to the adapters package: `tool_interceptors` (use `@wrap_tool_call` middleware), `handle_tool_errors`, `get_prompt`, `get_resources`, `session()`.
- Not found in the docs: a built-in tool allowlist or description pinning.

### Q4. Memory and evaluation

**Memory** — Verified (primary, summarised)

- Short-term = thread-scoped message history in checkpoints. Long-term = Store, namespaced, shared across threads.
- Semantic memory (facts): either one **profile** document per entity (patched over time) or a **collection** of small documents (higher recall, harder update/delete). Episodic (past events): usually few-shot examples selected per input. Procedural (rules): the agent's own instructions, revised by reflection and saved.
- Writing in the hot path gives immediate availability at the cost of latency and divided attention; writing in the background removes latency but other threads may miss recent context.
- History control with implementation evidence: `SummarizationMiddleware`, `ContextEditingMiddleware`/`ClearToolUsesEdit`, `RemoveMessage` / `REMOVE_ALL_MESSAGES` with the `add_messages` reducer (the resulting history must stay valid, e.g. tool call/result pairs).
- **LangMem**: `langmem` 0.0.30, last released **2025-10-27** (pre-1.0, no release in over a year; repo not archived, last push 2026-12-14). Provides `create_manage_memory_tool` and `create_search_memory_tool` on top of `BaseStore`, and a background memory manager. Its compatibility with `langgraph` 1.3 / `langchain` 1.7: Unverified.

**Evaluation** — Verified (primary, summarised)

- Anthropic, "Demystifying evals for AI agents" (9 Jan 2026):
  - Vocabulary: task, trial, grader, transcript, outcome (final environment state), harness, suite.
  - Graders: code-based (fast, cheap, reproducible, brittle), model-based (flexible, non-deterministic, must be calibrated against humans), human (gold standard, slow).
  - Capability evals start at a low pass rate; regression evals sit near 100%.
  - `pass@k` = at least one success in k; **`pass^k`** = all k succeed, the metric for customer-facing consistency (75% per trial is about 42% over 3).
  - Start with 20-50 tasks drawn from real failures. Grade the outcome, not the exact path. Two experts should agree on pass/fail for a task. Clean environment per trial.
  - Conversational/support agents: check end state (e.g. ticket resolved), constraints (e.g. turn budget), and interaction quality by rubric; simulate the user with a second LLM; verify tool use such as identity verification before a refund.
  - LLM judges: one isolated judge per dimension, an "Unknown" option, calibrate against humans, read transcripts.
- **`agentevals`** 0.0.9, last released **2025-07-24** (pre-1.0; repo not archived). Still the package the LangChain test docs recommend. `create_trajectory_match_evaluator(trajectory_match_mode="strict"|"unordered"|"subset"|"superset", tool_args_match_mode="exact"|"ignore"|"subset"|"superset")`; `create_trajectory_llm_as_judge(prompt=TRAJECTORY_ACCURACY_PROMPT, ...)`; async variants `create_async_*`. Input: OpenAI-style message dicts or LangChain messages. `openevals` is at 0.2.6 (2026-12-06).

---

## (b) Design implications

1. **One agent, built with `langchain.agents.create_agent` on LangGraph, not `create_react_agent`.** Both vendors say single-agent first; `create_react_agent` is deprecated. Keep a hand-written `StateGraph` only where a deterministic workflow step is needed around the agent.
2. **Set our own termination limits; the framework default no longer protects us.** Defaults are 10007 / 9,999 steps. Pass an explicit `recursion_limit` per run and add `ModelCallLimitMiddleware(run_limit=...)` and `ToolCallLimitMiddleware(run_limit=...)`. Hitting a limit routes to human handover (OpenAI's "failure threshold" trigger).
3. **Pin exact versions and upgrade deliberately.** Python 3.11+ is the floor. `langchain` 1.7.0 pins `langgraph<1.4.0`. Minor releases of both carry deprecations and behaviour changes (stream API introduced in May 2026 was deprecated in December 2026).
4. **Streaming to the browser: `astream(..., stream_mode=["messages","updates","tools","custom"], version="v2")` mapped to our own SSE event schema.** Do not build on `astream_events` / `stream_events`. Own the wire format so a LangGraph change stays inside one adapter module.
5. **Every side effect in a tool or node is idempotent.** Interrupt resume, node retry and crash resume all re-run the node from its start, and an MCP call that timed out may still have executed. Derive an idempotency key from durable state (thread id + tool call id), and use `durability="sync"` on runs that perform writes. Put approval in `HumanInTheLoopMiddleware` (`interrupt_mode="per_call"`) so the tool body runs only after the decision, and use `reject` to deny.
6. **Checkpoint schema ownership needs a decision with `platform-db`.** `setup()` executes DDL and keeps its own `checkpoint_migrations` table; the platform rule is that only `platform-db` creates schema and services connect as `platform_app`. Options: run `setup()` from a privileged, versioned step owned by `platform-db`, or have `platform-db` carry the equivalent DDL per pinned checkpointer version. The app must not call `setup()` as `platform_app` at startup.
7. **Checkpoint tables have no `tenant_id` and no row-level security.** Tenancy must be enforced by us: never accept a raw `thread_id` from a client; derive it server-side from tenant + conversation and check ownership before every load. Whether to add `tenant_id` + RLS to these library-owned tables (and survive library migrations) is an open question for `platform-db`.
8. **Use a psycopg 3 `AsyncConnectionPool` with `autocommit=True`, `row_factory=dict_row` (and `prepare_threshold=0` if a transaction-mode pooler is in front).** `from_conn_string()` is one connection and is not suitable for a server. Open question: how `SET app.tenant_id` per transaction coexists with an autocommit pool shared with the checkpointer; a separate pool for business data is the simple answer.
9. **Plan retention from day one.** Schedule `aprune(..., strategy="keep_latest")` for closed conversations and `adelete_thread` for erasure requests; keep the conversation transcript in our own business tables so pruning checkpoints loses nothing users need. Do not adopt `DeltaChannel` yet (beta, blocks `keep_latest`, no rollback).
10. **Harden checkpoint deserialisation.** Set `LANGGRAPH_STRICT_MSGPACK=true`; decide on `EncryptedSerializer` given checkpoints contain customer messages.
11. **Brain / hands / session maps cleanly onto this stack.** Session = our append-only conversation/event tables (source of truth, never compacted). Harness = stateless FastAPI + LangGraph workers (any instance can resume any thread). Checkpoints are harness working state, not the record. Compaction (`SummarizationMiddleware`, `ContextEditingMiddleware`) changes only what the model sees.
12. **Credentials stay out of the model's reach.** Tools receive tenant and user identity from `runtime.context`, never from model-supplied arguments. MCP tokens are fetched per run by our MCP adapter layer from a vault; they are not in prompts, state or checkpoints.
13. **MCP client: use `langchain.mcp` (`MCPAdapter`) behind our own thin port; do not adopt `langchain-mcp-adapters`.** It is archived and capped at `mcp<2`. Because `langchain.mcp` is beta, isolate it so it can be swapped for the `mcp` 2.x `Client` directly.
14. **MCP trust controls are ours to build; the spec only says annotations are untrusted.** Per-tenant server allowlist (explicit enable); per-server tool allowlist; store a hash of each approved tool's name + description + input schema and refuse/quarantine on change until re-approved; never derive "safe to auto-run" from `readOnlyHint`; our own risk tier per tool decides whether approval is needed; treat tool results as untrusted data; `{server}_{tool}` prefixing.
15. **Our service is a server-side MCP client, so the spec's SSRF section applies to us.** HTTPS only, block private/link-local ranges for server URLs and OAuth discovery URLs, no blind redirects, egress restriction. Remote servers over Streamable HTTP only; no new HTTP+SSE integrations; stdio only for the local controlled server in development.
16. **Token model: per-server tokens with RFC 8707 audience; never forward the user's platform token to an MCP server.** For the first controlled internal server, a pre-registered client and service credentials are enough; interactive OAuth with a browser redirect does not fit a headless backend without extra design.
17. **Tool design rules to adopt as review criteria:** few workflow-level tools, non-overlapping; namespaced names; actionable error strings returned to the model; a response size cap with pagination/truncation; `concise`/`detailed` response option for large payloads; ids resolved to readable labels.
18. **Context assembly:** pass identifiers and fetch on demand (RAGFlow retrieval as a tool, not pre-stuffed); set an explicit token trigger for summarisation and for clearing old tool results; keep the system prompt minimal and extend it from observed failures.
19. **Long-term memory: LangGraph Store on Postgres, written by our own code; do not depend on LangMem.** Start with a per-customer profile (semantic) under a `(tenant_id, customer_id, ...)` namespace, written in the background after a conversation. Add episodic/procedural memory only when an eval shows the need. The Store's tables have the same schema-ownership and tenancy questions as items 6-7.
20. **Evaluation: outcome-first, deterministic graders first.** 20-50 tasks from real support failures; assert on end state and on required/forbidden tool calls (e.g. identity check before refund) with code; LLM judges only for tone and completeness, one dimension each, with an "Unknown" option, calibrated against human labels; report `pass^k`, not single-run pass rate. Trajectory matching can be a small in-house comparator or `agentevals` (`superset`/`subset` modes); treat `agentevals` as optional because it has had no release since July 2025.

---

## (c) Corrections to the PRD's claims

| PRD claim | Finding |
|---|---|
| Anthropic Managed Agents post of 8 Apr 2026 | **Confirmed.** "Scaling Managed Agents: Decoupling the brain from the hands", 8 Apr 2026. Note what it is: a description of Anthropic's hosted product for sandboxed, code-running agents. It supports session/harness/hands separation and keeping credentials away from the model; it does not require sandboxes for a support agent with API tools. |
| OpenAI guide of 15 Jan 2026 | **Confirmed for the web page** (dated January 15, 2026). The PDF of the same guide carries a creation date of 7 Apr 2025, so the content is older than the page date suggests. |
| "MCP client/adapter" via LangChain | If this means `langchain-mcp-adapters` / `MultiServerMCPClient` (the task brief for this research names it): **that package is archived and capped at `mcp<2`**. The current path is `langchain.mcp` (`MCPAdapter`, beta) or the `mcp` 2.x SDK directly. |
| MCP security: "session hijacking" | The current spec (`2026-07-28`) has **no protocol sessions**. The section is now "State Handle Hijacking"; "Session Hijacking" applies only to servers on `2025-11-25` or earlier. |
| MCP: OAuth 2.1 + resource indicators + no token passthrough | **Confirmed** as written in the `2026-07-28` authorization spec. Addition: authorization is OPTIONAL in the spec, and Dynamic Client Registration is now deprecated. |
| Tool poisoning / rug-pull mitigations as "MCP standards" | **Not in the official spec or its Security Best Practices page.** They come from security vendors (Invariant Labs, Apr 2025). Present description pinning as our own control, not as spec compliance. |
| "LangGraph interrupt/resume workflows" | Supported, with the caveat that the node (or tool) re-runs from its start on resume, and that static `interrupt_before`/`interrupt_after` are documented as debugging aids only. |
| SSE vs WebSocket ADR (browser streaming) | Unaffected by MCP's deprecation of its HTTP+SSE *transport*; that concerns MCP client-server traffic, not our browser stream. Server-Sent Events remain what MCP Streamable HTTP itself uses for responses. |

I did not read the whole PRD; the rows above cover the claims named in the brief, in `docs/prd/PRD_REVIEW.md` line 66, and in the PRD sections on MCP and interrupts.

---

## (d) Source register

All checked 2026-12-19.

| URL | Source type | What it establishes | Why it applies | Limitations / uncertainty |
|---|---|---|---|---|
| https://pypi.org/pypi/langgraph/json (and same path for `langgraph-checkpoint`, `langgraph-checkpoint-postgres`, `langgraph-prebuilt`, `langchain`, `langchain-core`, `mcp`, `langchain-mcp-adapters`, `fastmcp`, `langmem`, `agentevals`, `openevals`) | Package registry | Latest versions, release dates, `requires_python`, dependency pins | Version pinning and compatibility | Read raw. Versions move weekly; re-check at build time |
| `langgraph` 1.3.5, `langgraph-checkpoint` 4.4.1, `langgraph-checkpoint-postgres` 3.3.0 wheels from PyPI (files `langgraph/_internal/_config.py`, `langgraph/pregel/main.py`, `langgraph/types.py`, `langgraph/checkpoint/postgres/aio.py`, `.../base.py`) | Source code | Default recursion limit 10007; default durability `"async"`; `AsyncPostgresSaver` constructor, `from_conn_string`, `setup()` migrations, `adelete_thread`, `aprune` | Exact runtime behaviour of the pinned versions | Read raw, selected lines only; migration list not read in full |
| https://pypi.org/project/langgraph-checkpoint-postgres/ (README) | Official doc | `.setup()` requirement, `autocommit=True` + `row_factory=dict_row`, `LANGGRAPH_STRICT_MSGPACK` | Checkpointer setup | Read raw |
| https://docs.langchain.com/oss/python/langgraph/checkpointers.md | Official doc | Super-steps, pending writes, durability modes, identifiers, serialisers, retention methods, `DeltaChannel` | Durable execution design | Summarised fetch. `/durable-execution` now serves the persistence overview |
| https://docs.langchain.com/oss/python/langgraph/persistence.md | Official doc | Checkpointer vs store overview; advice to prune on a schedule | Retention | Summarised fetch; overview only |
| https://docs.langchain.com/oss/python/langgraph/interrupts.md | Official doc | `interrupt()` rules, node restart on resume, v2 `GraphOutput`, static interrupts are for debugging | HITL approval design | Summarised fetch |
| https://docs.langchain.com/oss/python/langgraph/fault-tolerance.md | Official doc | `RetryPolicy` defaults, `TimeoutPolicy`, `error_handler`, at-least-once nodes, `RunControl` | Error handling | Summarised fetch |
| https://docs.langchain.com/oss/python/langgraph/streaming.md | Official doc | Stream modes, v2 `StreamPart` shape | SSE mapping | Summarised fetch |
| https://docs.langchain.com/oss/python/migrate/event-streaming.md | Official doc | Deprecation of `stream_events`/`astream_events` v3; `tools` stream mode; PII streaming caveat | Streaming API choice | Summarised fetch |
| https://docs.langchain.com/oss/python/langgraph/stores.md | Official doc | `BaseStore` API, namespaces, index config, `runtime.store` | Long-term memory | Summarised fetch; pgvector/TTL not covered |
| https://docs.langchain.com/oss/python/langchain/long-term-memory.md | Official doc | `create_agent(store=...)`, `ToolRuntime`, `PostgresStore` import and `setup()` | Long-term memory | Summarised fetch |
| https://docs.langchain.com/oss/python/langchain/short-term-memory.md | Official doc | Trimming, `RemoveMessage`, `SummarizationMiddleware`, hooks | History management | Summarised fetch |
| https://docs.langchain.com/oss/python/concepts/memory | Official doc | Semantic/episodic/procedural; profile vs collection; hot path vs background | Memory design | Summarised fetch; conceptual |
| https://docs.langchain.com/oss/python/langchain/agents.md | Official doc | `create_agent` parameters; 9,999-step recursion limit | Agent construction | Summarised fetch; `store` param seen on the long-term-memory page instead |
| https://docs.langchain.com/oss/python/langchain/middleware/built-in.md | Official doc | Built-in middleware and defaults | Limits, summarisation, HITL, PII | Summarised fetch; last ~5% of page not read |
| https://docs.langchain.com/oss/python/langchain/human-in-the-loop.md | Official doc | `HumanInTheLoopMiddleware` decisions, modes, resume shapes | Approval flows | Summarised fetch; whether the model node re-runs in batched mode not stated |
| https://docs.langchain.com/oss/python/langchain/structured-output.md | Official doc | `ToolStrategy`/`ProviderStrategy`, error handling | Structured output | Summarised fetch |
| https://docs.langchain.com/oss/python/migrate/langgraph-v1.md | Official doc | `create_react_agent` deprecation and other v1 removals | 0.x to 1.x changes | Summarised fetch; states "Python 3.10 or later", superseded by the changelog's 3.11 |
| https://docs.langchain.com/oss/python/releases/changelog.md | Official doc | Dated changes for `langgraph` 1.1-1.3 and `langchain` 1.1-1.7 | Upgrade risk | Summarised fetch |
| https://docs.langchain.com/oss/python/migrate/langchain-mcp-adapters.md | Official doc | `langchain.mcp` replaces `langchain-mcp-adapters`; removed APIs | MCP client choice | Summarised fetch |
| https://docs.langchain.com/oss/python/langchain/mcp/index.md, `/mcp/connections.md`, `/mcp/tools.md`, `/mcp/auth.md` | Official doc | `MCPAdapter` API, prefixing, eras, caching, timeouts, errors, elicitation, auth | MCP client design | Summarised fetch; beta API; no allowlist/pinning feature found |
| https://api.github.com/repos/langchain-ai/langchain-mcp-adapters | Repo metadata | Repository is archived (last push 2026-09-16) | MCP client choice | Read raw |
| https://docs.langchain.com/oss/python/langchain/test/evals.md | Official doc | `agentevals` is the recommended trajectory evaluator | Eval tooling | Summarised fetch |
| https://github.com/langchain-ai/agentevals | Repo | Evaluator names and modes | Eval tooling | Summarised fetch; package last released 2025-07-24 |
| https://langchain-ai.github.io/langmem/ | Official doc | LangMem tools and background manager | Memory tooling | Summarised fetch; package last released 2025-10-27; compatibility with current LangGraph unverified |
| https://modelcontextprotocol.io/specification/latest | Spec | Current revision is `2026-07-28` | MCP baseline | Read raw |
| https://modelcontextprotocol.io/specification/2026-07-28/changelog.md | Spec | Stateless protocol, removals, deprecations | MCP client design | Read raw |
| https://modelcontextprotocol.io/specification/2026-07-28/basic/transports.md and `/basic/transports/streamable-http.md` | Spec | stdio and Streamable HTTP; Origin validation | Transport choice | Overview read raw; Streamable HTTP page only grepped for MUST/SHOULD lines |
| https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization.md | Spec | OAuth 2.1 model, RFC 9728/8707/9207, token rules, step-up | MCP auth design | Read raw; sub-pages (client registration, security considerations) not read |
| https://modelcontextprotocol.io/specification/2026-07-28/basic/security_best_practices.md | Spec (guidance) | Attack list and mitigations; no tool-poisoning section | MCP security design | Read raw |
| https://modelcontextprotocol.io/specification/2026-07-28/server/tools.md | Spec | Tool fields, errors, names, client SHOULDs, annotations untrusted | Tool handling | Read raw |
| https://raw.githubusercontent.com/modelcontextprotocol/modelcontextprotocol/main/schema/2026-07-28/schema.ts | Spec (schema) | `ToolAnnotations` fields, defaults, "hints" comment | Tool trust policy | Read raw (annotation block only) |
| https://github.com/modelcontextprotocol/python-sdk | Repo | v2 API surface (`Client`, `MCPServer`), Python 3.11+ | SDK choice | Summarised fetch |
| https://py.sdk.modelcontextprotocol.io/migration/ | Official doc | v1 to v2 changes; v1 maintenance statement | SDK choice | Summarised fetch; only first ~45% of the page read |
| https://invariantlabs.ai/blog/mcp-security-notification-tool-poisoning-attacks | Vendor blog | Tool poisoning, rug pull, shadowing; pinning with hashes | Threat model | Summarised fetch; vendor source, not a standard; dated 1 Apr 2025 |
| https://www.anthropic.com/engineering/building-effective-agents | Vendor engineering blog | Workflow vs agent, simplicity, stopping conditions, tool design | Architecture principles | Summarised fetch; Dec 2024, page notes tooling has changed |
| https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents | Vendor engineering blog | Context budget, just-in-time retrieval, compaction | Context assembly | Summarised fetch |
| https://www.anthropic.com/engineering/writing-tools-for-agents | Vendor engineering blog | Tool design rules, 25,000-token cap example | Tool design | Summarised fetch |
| https://www.anthropic.com/engineering/multi-agent-research-system | Vendor engineering blog | Token multiples, when multi-agent fails, resume-from-failure | Single-agent decision | Summarised fetch; research use case, not support |
| https://www.anthropic.com/engineering/managed-agents | Vendor engineering blog | Brain/hands/session, interfaces, credential isolation, TTFT figures | Runtime separation | Summarised fetch; describes a hosted product |
| https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents | Vendor engineering blog | Eval vocabulary, grader types, `pass^k`, support-agent guidance | Eval design | Summarised fetch |
| https://cdn.openai.com/business-guides-and-resources/a-practical-guide-to-building-agents.pdf | Vendor guide (PDF) | Single-agent first, split criteria, exit conditions, guardrails, human triggers | Architecture principles | Text read raw (quotes checked); PDF created 2025-04-07 |
| https://openai.com/business/guides-and-resources/a-practical-guide-to-building-ai-agents/ | Vendor guide (web) | Page date 15 Jan 2026 | PRD date claim | Summarised fetch |
| https://openai.github.io/openai-agents-python/guardrails/ and `/handoffs/` | Official doc | Guardrail timing and tripwires; handoff as tool | Guardrail concepts (we do not use this SDK) | Summarised fetch; SDK version not checked |

### Not verified in this pass

- Highest Python version supported by `langgraph` / `langchain` (only the 3.11 floor is confirmed).
- Whether `PostgresStore` semantic search needs pgvector; whether the Store supports TTL.
- LangGraph 0.x defaults (e.g. the old recursion limit of 25) — from memory only.
- Whether, in batched HITL mode, the model node re-executes on resume.
- LangMem and `agentevals` compatibility with `langgraph` 1.3 / `langchain` 1.7.
- Which MCP protocol eras RAGFlow's own MCP server speaks (outside this brief).
- Fetch failures: none. One URL (`.../langgraph/durable-execution`) no longer serves the durable-execution page; the content is on `checkpointers.md` and `fault-tolerance.md`.

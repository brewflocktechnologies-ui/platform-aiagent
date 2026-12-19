# ADR-0001: One agent, as an explicit LangGraph state graph

Status: Accepted (Phase 0 review, 2026-12-19)

## Context

The brief and PRD both require one logical agent with a bounded loop. LangGraph offers two ways to build it: the prebuilt agent (`langchain.agents.create_agent` with middleware; `create_react_agent` is deprecated) or a hand-written `StateGraph`. Research (findings 01) shows the default recursion limit is about 10,000, so it guards nothing; that `langchain` 1.x pins a narrow `langgraph` range and moves fast; and that a node restarts from its beginning on resume.

## Decision

Build the agent as our own `StateGraph` with a small fixed set of nodes:

```mermaid
flowchart LR
  S((start)) --> pre[precheck]
  pre -->|blocked| respond
  pre --> ctx[assemble_context]
  ctx --> model[call_model]
  model -->|tool calls| policy[tool_policy]
  model -->|answer| verify[verify_output]
  policy -->|no approval pending| exec[execute_tools]
  policy -->|needs approval| wait[await_approval]
  wait -->|decided| policy
  exec --> model
  verify -->|one retry on a fixable failure| model
  verify --> respond --> E((end))
```

- `precheck`, `tool_policy`, `await_approval`, `execute_tools` and `verify_output` are deterministic code. Within this graph a model is used in two places only: `call_model`, and inside `assemble_context` for one `economy` call that classifies the task and, when history is over its share, summarises it. The only other model use in the service is the `close` run that writes an episode summary (ADR-0015). All three go through the same router, ledger and metering.
- A batch with a mix of allowed, denied and approval-needing calls is handled as ADR-0011 describes: after a decision the graph returns to `tool_policy`, never straight to `execute_tools`.
- `await_approval` contains the single `interrupt()` and nothing else. Side effects happen only in `execute_tools`, each with an idempotency key.
- Limits are ours and live in the graph state: model calls, tool calls, tokens, cost, executing time, consecutive denials. Any limit reached routes to `respond` with a stated reason.
- LangChain is used for two things: the chat-model interface and tool-call message types. Nothing else from `langchain` is imported by the graph.
- Runs that can write use durability `"sync"`.

## Alternatives

| Option | Why not |
|---|---|
| `create_agent` with middleware | Less code at first, but policy, approval binding and budgets would live in middleware hooks whose API is new and changing; the executor would not be ours |
| No framework (as `AI\standalone-agent` does) | Loses durable checkpoints and interrupt/resume, which the brief requires and which are the hard part |
| Planner plus executor agents | Multi-agent; excluded for v1 |

## Consequences

- Eight nodes of our own code to maintain and test; each is a plain function testable without a model.
- We depend on `langgraph` core and the Postgres checkpointer only, pinned exactly.
- Planning is a prompt behaviour inside `call_model`, not a node. A plan node is added only if evaluation shows a need.

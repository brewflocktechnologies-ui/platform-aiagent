# ADR-0011: Human approval bound to the exact action

Status: Accepted (revised after the Phase 0 review: findings 3, 4, 5, 10)

## Context

The agent reads untrusted content, sees private data and can change state. Guidance (Meta's Rule of Two; OWASP ASI09) says such an agent needs a human for state changes. LangGraph `interrupt()` persists a pause, but the interrupted node runs again from its start on resume, and a model turn can request several tools at once.

## Decision

### Modes

Approval mode is a property of the tool: `none`, `user_confirm` or `staff_approval`. An AgentSpec may raise the mode, never lower it. v1 defaults: reads `none`; `ticket.create` `staff_approval`; `memory.write` `user_confirm`; `handoff.escalate` `none`, because its only effect is to pass the conversation to a human.

### Records

- `approval`: tenant, conversation, run, tool-call id, tool, canonical arguments, `action_hash`, mode, requester, status (`pending`, `approved`, `rejected`, `expired`, `superseded`, `cancelled`), reviewer, decided time, expiry, consumed time.
- `action_hash` is SHA-256 over tool, canonical arguments, tenant, conversation, run and tool-call id. Two identical legitimate actions in different turns have different hashes.
- `tool_execution`: one row per tool call, keyed by (run, tool-call id), holding decision, status and the stored result.

### A batch of tool calls

`tool_policy` evaluates every call in the model's turn:

1. It records a decision per call in graph state: allowed, denied (with a typed reason), or needs approval. It emits no result messages.
2. If any call needs approval, nothing in the batch executes yet. `tool_policy` writes one approval row per such call and routes to `await_approval`. Otherwise it routes to `execute_tools`, also when every call was denied: there is no path from `tool_policy` back to the model that skips `execute_tools`. A unique index over (run, tool-call id) for rows that are not `superseded` makes a replay insert nothing while still allowing an edit's replacement row.
3. `await_approval` calls `interrupt()` once with the approval ids and does nothing else. On resume it returns to `tool_policy`.
4. `tool_policy` runs again with the decisions read from the approval rows, not from the resume payload. The resume payload carries approval ids only. For each call it takes the arguments from the approval row (the edited ones, if edited), validates them again against schema, grant and scope, and marks the call allowed, or not approved.
5. `execute_tools` is the only node that emits tool results, and it emits exactly one per call, with a message id derived from the tool-call id so a replay overwrites instead of adding: the tool's result for an allowed call, the typed denial, or "not approved".
6. The run resumes only when none of its approvals is pending (ADR-0006), so step 4 never sees an undecided call.

### Execution and replay

- Before running a call, `execute_tools` looks up `tool_execution` by (run, tool-call id). If a completed row exists it returns the stored result and runs nothing. A replayed node therefore gives the model the same answer as the first time.
- For an approved call it recomputes the hash from what it is about to run, compares it with the approval, and consumes the approval with `UPDATE ... WHERE consumed_at IS NULL` in the same transaction as the tool's write and the `tool_execution` row, where the write is in our database. Zero rows updated means a replay.

### Deciding

- `staff_approval`: the decider has `agent:approve`, is in the same tenant, and is not the requester.
- `user_confirm`: the decider is the owner of the conversation. A role is not enough and not needed.
- The decision is a compare-and-set on `status = 'pending'` and not expired. Only the request that wins records the decision; the `resume` work row is inserted only when no approval of the run remains pending (ADR-0006). A double click or a race with expiry changes nothing.
- **Edit** creates a new approval row with the edited arguments and its own hash, marked approved by the editor, and marks the original `superseded`, in one transaction. The edited arguments pass through `tool_policy` on resume like any others.
- Reject and expiry are decisions like approve: when no approval of the run is left pending the run resumes, and the model is told which actions were not approved. Cancel is different: it ends the run without resuming it (ADR-0006).
- The reviewer sees a rendering made by code from the stored arguments, plus an excerpt of the conversation as evidence (`GET /approvals/{id}`). Model prose is shown as context, labelled as such.
- Expiry default is 24 hours, configurable per tool.

Everything above survives a restart: the pause is a checkpoint, the approval and the work item are rows.

## Alternatives

| Option | Why not |
|---|---|
| Approval as a chat message ("yes") | Replayable; not bound to an action |
| LangChain's human-in-the-loop middleware | Tied to `create_agent` (ADR-0001); no hash binding or expiry |
| Execute the allowed calls of a mixed batch while the others wait | Splits one model turn across an interrupt; results would arrive in two parts and the replay rules double. Revisit if waiting hurts |
| No approval for ticket creation | Violates the Rule of Two for this agent. Can be relaxed per tenant later only with a recorded risk decision |

## Consequences

- Creating a ticket is not instant in the default configuration, and the conversation is paused until the decision, expiry or cancel (ADR-0006). That is the intended trade.
- Reviewers need a queue: the admin console lists pending approvals for the tenant.

## As built (Phase 4, first slice, 2026-12-19)

- `agent.tool_execution` (`platform-db` V60) holds the result of a call that wrote. Tools that read are not stored and run again on a replay.
- A writing tool is a function given the connection of one transaction, in which `execute_tools` looks for a stored result, uses up the approval (`consumed_at`, matched on the recomputed hash), runs the tool and stores the result.
- Deciding: `GET /approvals` and `POST /approvals/{id}/decision`. Somebody who may not decide an approval gets 404, as if it did not exist. A lost race, an expired or a cancelled approval is 409.
- An edit is validated against the tool's argument shape before it is stored (422), and again by `tool_policy` on resume.
- Not built: `GET /approvals/{id}` with an excerpt of the conversation as evidence; expiry per tool (24 hours for all).

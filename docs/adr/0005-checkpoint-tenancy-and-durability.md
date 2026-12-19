# ADR-0005: Checkpoints: tenancy, schema and retention

Status: Accepted for v1; one spike open

## Context

`langgraph-checkpoint-postgres` 3.3.0 creates four tables keyed by `thread_id`. They have no `tenant_id`, and `setup()` runs DDL and keeps its own migration table. The platform requires `tenant_id` with forced row-level security on every table and gives schema ownership to `DB\platform-db`. Write access to checkpoint rows can execute code on load (CVE-2025-64439, CVE-2026-48775). There is no time-to-live on checkpoints.

## Decision

1. **Conversation ids are minted by the server.** A `conversation` row (with `tenant_id`, `user_id`, forced row-level security) is the only way to reach a thread. Every request resolves the conversation through row-level security first. **Each run has its own checkpoint thread: `thread_id` is the run's id**, minted by the server and never accepted from a client. Checkpoints are a run's working state; what a conversation remembers between runs is its `message` rows and summary (ADR-0015). A cancelled or failed run therefore leaves no half-finished thread for the next message to trip over.
2. **Checkpoint tables live in their own schema, `agent_checkpoint`**, granted only to the agent's own login role `agent_app` (ADR-0004), not to the shared `platform_app`. Business tables, memory and checkpoints stay in separate schemas.
3. **The service does not call `setup()` outside local development.** The DDL is taken from the pinned library version and delivered by the schema owner (see ADR-0004). Upgrading the library is a deliberate change that carries its DDL with it.
4. **Hardening.** `langgraph-checkpoint` pinned at the newest release on the day, which must be 3.0.0 or later (the fix for CVE-2025-64439) and must include the fix for CVE-2026-48775, whose patched version research could not confirm and is checked at pin time; `LANGGRAPH_STRICT_MSGPACK=true`; the pool uses `autocommit=True` and `row_factory=dict_row` as the library requires.
5. **Retention.** A finished run's thread is deleted after a short inspection period (default seven days); threads are also deleted when the conversation is deleted. Driven by the work index (ADR-0006).
6. **Spike in Phase 2:** apply a row-level-security policy to the checkpoint tables (`thread_id` must exist in `run`) and run the checkpointer test suite against it. If it holds, adopt it as defence in depth and the platform contract is met literally. If it does not, the exception is recorded here and in the platform's instructions.

## Spike result (Phase 2, 2026-12-19): row-level security holds

The three checkpoint tables have forced row-level security: a row is visible and writable only when its `thread_id` is a run of the tenant that is set (`platform-db` V52). The checkpointer of `langgraph-checkpoint-postgres` 3.3.0 works under it, given one condition the service now meets: each executing run has its own connection, from a separate pool, with `app.tenant_id` set for the session, and the pool resets the setting when the connection returns. Evidence: `tests/integration/test_agent.py` (`test_t5_…`, and the kill-at-every-node test, which reads and writes checkpoints under the policy). The platform contract is therefore met without an exception for these tables; they still have no `tenant_id` column of their own. Not run: the library's own test suite against the policy.

## Alternatives

| Option | Why not |
|---|---|
| Tenant-prefixed thread ids only | Relies on string checks; leaks tenant ids into keys |
| Fork the checkpointer to add `tenant_id` | We would own a fork of a fast-moving library |
| Encrypt checkpoints with the library's `EncryptedSerializer` (it exists; findings 01) | Deferred to the Phase 2 spike: it needs a key, its rotation and a backup of it, and it does not replace access control |

## Consequences

- Until the spike is done, checkpoint isolation rests on one application code path. It gets its own tests (threat T5).
- Schema changes need coordination with the schema owner on every checkpointer upgrade.

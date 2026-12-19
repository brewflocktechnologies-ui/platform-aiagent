# ADR-0004: Schema through platform-db; psycopg 3, no ORM, no Alembic

Status: Accepted, conditional on ADR-0002 option A

## Context

The brief proposes SQLAlchemy and Alembic. The platform assigns all schema to `DB\platform-db` (Flyway, expand-then-contract, forced row-level security, grants per table to `platform_app_rw`). The LangGraph checkpointer requires psycopg 3.

## Decision

- Tables for this service are Flyway migrations in `platform-db`, in three schemas: `agent` (conversations, runs, events, tools, approvals, audit, cost), `agent_memory`, `agent_checkpoint`. Every table has `tenant_id` and forced row-level security. The exceptions, each to be accepted by the schema owner: global reference tables (price versions, MCP tool pins); the platform budget row, reached only through two functions (ADR-0013); the work index `pending_work`, which holds identifiers only (ADR-0006); the checkpoint tables (ADR-0005).
- **A dedicated login role, `agent_app`,** not the shared `platform_app`. Every platform service uses `platform_app`, and write access to checkpoint rows is code execution in this service, so the agent's schemas are granted to `agent_app` alone. It has no `BYPASSRLS`, owns nothing, and gets the same session limits. This is a request to `platform-db`; the platform contract names `platform_app`, so the root instructions need a line for it.
- The agent's schemas grant `DELETE` where deletion is a requirement (conversations, messages, events, memory, checkpoints, work items, expired idempotency keys). `audit_event` and `model_invocation` grant `INSERT` and `SELECT` only and hold no message content. `tool_execution` and `approval` also grant `UPDATE` (status, stored result, decision); on erasure of a conversation their content columns (arguments, stored result) are set to null and the row, with its hashes, stays.
- Vendor databases `litellm` and `langfuse` are created the way Keycloak's and Unleash's are, each with its own login role, and migrate themselves.
- One driver, psycopg 3. Our own tables are accessed with plain SQL in small repository modules returning Pydantic models. No ORM.
- One code path opens a transaction and sets `app.tenant_id` with `set_config(..., true)`; repositories can only be used inside it. Background jobs get their tenant from the work index and use the same path.
- Idempotency and audit tables follow the shape `platform-db` already uses for the platform schema, so the two stay recognisable.
- Two pools: ours (transactions) and the checkpointer's (`autocommit`, `dict_row`), sized together below the server's connection limit.
- A CI job boots Postgres, applies the `platform-db` migrations at the pinned commit, and runs the repository tests against it.
- The previous image must run against the new schema, so rollback is real.

## Alternatives

| Option | Why not |
|---|---|
| Alembic in this repository | Forbidden by the platform; two migration systems on one database |
| SQLAlchemy ORM | A second way to reach the database beside the tenant transaction; nothing here needs an identity map |
| asyncpg | The checkpointer cannot use it |

## Consequences

- Every table change is a pull request in another repository, merged first.
- For fast local iteration before that pull request merges, `platform-db` is checked out on the story branch; the platform stack applies migrations from the checkout.
- Under ADR-0002 option B this ADR flips to plain SQL migration files in this repository applied by a one-shot container; still no ORM.

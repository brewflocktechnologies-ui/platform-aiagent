# ADR-0010: Business tools behind a port, seeded data in v1

Status: Accepted

## Context

The PRD says the Spring platform (`platform-core`) is the source of truth for customers and tickets. The brief asks for demonstrator tools on seeded demo data. `platform-core` has no ticket API today.

## Decision

- Tools call a `SupportDesk` port: `get_customer`, `create_ticket`, `get_ticket`, `enqueue_handoff`.
- v1 implementation `LocalSupportDesk` stores demo customers, tickets and the handoff queue in this service's own tables (`demo_customer`, `demo_ticket`, `handoff`), tenant-scoped under row-level security, seeded by an admin command.
- A later `PlatformCoreSupportDesk` calls `platform-core` with a service credential and the verified user identity. The graph, registry and policy do not change.
- Tools return only allowlisted fields, never whole rows.

## Consequences

- The demo tables are named `demo_*` so nobody mistakes them for the platform's ticket model.
- Because v1 writes are in our own database, ticket creation and approval consumption share one transaction and need no outbox. The platform-core implementation will need an idempotency key honoured by `platform-core`, and that is recorded as its entry condition.

# ADR-0002: Run inside the platform stack, not as a separate island

Status: **Accepted.** The owner chose option A, platform member, on 2026-12-19.

## Context

The brief describes a self-contained product: its own PostgreSQL, reverse proxy, Prometheus and Grafana, started by one Compose command from this directory and deployable alone to a VPS.

This directory is inside a platform whose root instructions bind every repository, and whose owner decided on 2026-12-12 that no service repository contains a database or gateway container:

- One Postgres 18, one Traefik v3, Keycloak, Valkey, S3 storage, NATS, and Prometheus, Grafana, Loki, Tempo and Alloy already run from `INFRA\platform-infra`, which also has a single-server Compose file.
- Schema belongs to `DB\platform-db` (Flyway).
- Browsers reach back ends only through `BE\platform-bff`.

The two cannot both hold.

## Options

| | A. Platform member (recommended) | B. Standalone island |
|---|---|---|
| Postgres, gateway, metrics stack | Reused from `platform-infra` | Own containers in this repository |
| Schema | Migrations delivered through `platform-db`; vendor databases (`litellm`, `langfuse`) added the way Keycloak's and Unleash's are | Own migration tool here |
| Sign-in | Keycloak tokens; console through the BFF | Own token issuer |
| Start from this directory | `up` starts the agent and the local MCP server with the mock model; profiles add the model gateway, RAGFlow and Langfuse. Requires the platform stack running, checked by `doctor` | One command starts everything |
| VPS | Deployed with the platform stack | Deployed alone |
| Memory | Smaller: nothing duplicated | Larger |
| Cost | Table changes need a pull request in `platform-db`; BFF needs an agent route | Breaks the platform's rules; a second Postgres, gateway and metrics stack to operate |

## Decision (proposed)

Option A. This service's Compose file defines only what is new: `agent-api`, the model gateway, the local MCP server, and the RAGFlow and Langfuse appliances. It joins the external network `platform-local`, publishes no port, and is routed by Traefik as `agent.platform.localhost`.

The parts of the brief this changes are recorded, not dropped: "PostgreSQL", "reverse proxy", "Prometheus", "Grafana" and "backup of the database" are satisfied by the platform stack; this repository documents how it attaches to them and tests that it does.

## Consequences

- Cross-repository work, each with its own pull request: `platform-db` (agent schemas, checkpoint DDL, vendor databases), `platform-infra` (route file, Grafana dashboards, alert rules, scrape or OTLP target), `platform-bff` (proxy route to the agent API, streaming without buffering).
- A developer who cloned only this repository cannot run it. The README says so first.
- If the owner chooses B, ADR-0004, ADR-0014 and ADR-0016 flip to their recorded alternatives; the application code does not change, because every attachment is a URL in the environment.

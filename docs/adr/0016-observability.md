# ADR-0016: Langfuse for agent traces, OpenTelemetry to the platform stack for the rest

Status: Accepted

## Context

Langfuse self-hosted is v4 (seven services; vendor minimum 4 cores, 16 GiB, 100 GiB; the vendor says Compose has no high availability or backup). The Python SDK is v5, built on OpenTelemetry, and no longer infers tokens. The platform already runs Prometheus, Grafana, Loki, Tempo and Alloy. OpenTelemetry Python traces and metrics are stable; logs are not; the GenAI attribute conventions are not stable.

## Decision

1. **Langfuse** runs from its official Compose at a pinned version as an appliance in the `observability` profile. ClickHouse, Redis and its object store are private to it. Its PostgreSQL is the database `langfuse` on the platform server if the hands-on check in Phase 2 passes; otherwise its bundled one, recorded as an exception.
2. **Tracing to Langfuse** from the agent only, through `langfuse.langchain.CallbackHandler` on an isolated tracer provider. Each trace carries tenant, user, conversation, run, AgentSpec version, prompt versions and task category, set with the SDK's attribute propagation around the run. Usage and cost from our metering are written onto the generation through the SDK; the exact call is confirmed in Phase 2 by reading back the stored observation, since the callback alone does not take them.
3. **Langfuse being down never blocks or fails a run.** Langfuse data is not an audit record.
4. **Application telemetry:** one global tracer provider (FastAPI, httpx, psycopg) and OpenTelemetry metrics, exported over OTLP to the platform's Alloy, which feeds Tempo and Prometheus. The application trace id is put on the Langfuse trace so the two can be joined.
5. **Logs:** structlog, JSON to stdout, with trace id, run id, tenant id and correlation id; a redaction processor removes tokens and configured personal-data patterns. Alloy collects container output for Loki.
6. **Dashboards and alerts** for the agent are files in this repository under `ops/`, installed into the platform's Grafana and Alertmanager through `platform-infra`.
7. **Budget alerts come from the ledger** (metrics from ADR-0013), because self-hosted Langfuse has no summed-spend alert. Langfuse monitors cover quality and latency drift.
8. **Prompts:** the repository's versioned files are the source of record and the fallback. A release publishes them to Langfuse under a label equal to the AgentSpec version, and the agent loads only the label its pinned AgentSpec names (cached in the process for a short time; a miss or an outage uses the repository copy, and the trace records which was used). Drafts can be written and tried in Langfuse, but a draft reaches production only by going through the reviewed release of ADR-0018. Editing in Langfuse cannot change what production loads.
9. `GET /api/v1/admin/metrics` returns a JSON operational summary read from our own tables (runs, tool calls, approvals, cost by tenant, model, task). It is not the Prometheus endpoint.

## Alternatives

| Option | Why not |
|---|---|
| Langfuse Cloud | Customer data leaves the server; an owner decision. It would remove 16 GiB from the footprint. The owner chose it on 2026-12-19 (Hobby plan), then asked for the local Langfuse first, with cloud keys to follow. The agent is the same for both: only the host and the keys differ. Message content is not sent unless `TRACE_CONTENT=true` |
| Own Prometheus and Grafana in this repository | Duplicates the platform stack (ADR-0002) |
| `/metrics` scrape endpoint | A second metrics SDK and an endpoint to protect |

## Consequences

- The full stack does not fit a 16 GB machine (findings 05: about 32 GB, 8 vCPU, 200 GB for everything). `core` runs without Langfuse; tracing is then a no-op.
- Backups of Langfuse are cold volume archives, owned by operations.

## As built (Phase 2, 2026-12-19)

- **Local Langfuse 4.101.0** in `compose.yaml`, profile `observability`: web, worker, ClickHouse, Redis, MinIO. No published port; the page is `http://langfuse.platform.localhost` through the gateway. Its PostgreSQL is the database `langfuse` on the platform's server: **the hands-on check passed** (created by `platform-db`'s `vendor-databases.sql`, migrated by Langfuse itself, PostgreSQL 18.7, UTC). Telemetry to the vendor is off; its AI gateway is left out. Measured idle: about 1.4 GiB for the five containers, against the vendor's 16 GiB minimum.
- **Tracing is written by hand, not with the LangChain callback handler** (a change from decision 2): `observability/tracing.py` opens one `agent` observation per executing segment, one `generation` per model attempt and one `tool` per tool call. A run is one trace (its id is derived from the run id), whichever instances execute it. The reason: the numbers on a generation are then exactly the ledger's (tokens in exclusive buckets, our cost), and what text leaves is ours to decide. The cost: graph nodes are not traced as spans.
- Each trace carries the person, the conversation as its session, the AgentSpec version, and tenant, run and attempt as metadata. Message text is sent only with `TRACE_CONTENT=true`.
- It runs on its own tracer provider. Every call swallows its own errors; with Langfuse stopped, runs complete as usual (checked live).
- `uv run tasks.py trace-check` asks a real question and compares the stored trace with the ledger rows of the run.
- **Read API:** this Langfuse serves `GET /api/public/v2/observations`; the older `/api/public/traces/{id}` answers 404 ("events only").
- **Not built:** application telemetry to the platform's Alloy (decisions 4 to 6), prompts published to Langfuse (8), `GET /admin/metrics` (9), the application trace id on the Langfuse trace.
- **Open question for the owner of `platform-infra`:** ClickHouse, Redis and MinIO of Langfuse run from this repository's Compose file, as this ADR decided. The platform contract says a service repository holds no database container; they serve Langfuse only, but the stack could equally live in `platform-infra`.

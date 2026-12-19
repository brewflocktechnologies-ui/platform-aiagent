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
| Langfuse Cloud | Customer data leaves the server; an owner decision. It would remove 16 GiB from the footprint. **Chosen by the owner on 2026-12-19 (Hobby plan)** for now: traces carry ids, timings, token counts and cost; message content is not sent unless the owner decides otherwise |
| Own Prometheus and Grafana in this repository | Duplicates the platform stack (ADR-0002) |
| `/metrics` scrape endpoint | A second metrics SDK and an endpoint to protect |

## Consequences

- The full stack does not fit a 16 GB machine (findings 05: about 32 GB, 8 vCPU, 200 GB for everything). `core` runs without Langfuse; tracing is then a no-op.
- Backups of Langfuse are cold volume archives, owned by operations.

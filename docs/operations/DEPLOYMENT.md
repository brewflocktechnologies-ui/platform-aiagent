# Deployment guide: the stage server

How the agent service is put on the single server the platform uses for stage. **Not yet run against a real server**: `compose.stage.yaml` merges and asks for what it needs (`uv run tasks.py check`), and that is all that has been verified. Steps that depend on work in another repository are marked **Open**.

The service is a member of the platform stack (ADR-0002). It brings no database, no gateway and no sign-in: `INFRA\platform-infra`'s `compose.yaml` with `compose.stage.yaml` must already be running on the server with the profile `identity`. Local development is `README.md` and `CLAUDE.md`, not this file.

## What runs

| Container | From | Memory limit | Needed |
|---|---|---|---|
| `platform-aiagent` | `AGENT_IMAGE`, built from this repository | 512 MB | Always |
| `platform-aiagent-gateway` (LiteLLM, pinned by digest) | Profile `models` | 1 GB | Always on a server: without it the service refuses to start |
| RAGFlow, six containers | `knowledge/ragflow`, its own Compose project | About 2.5 GB in use | For the tool `knowledge_search`; without it the agent has no knowledge tool and says so |
| Langfuse, five containers | Profile `observability` | About 7 GB of limits | **Not on this server.** Use a Langfuse Cloud project |

No container publishes a port. The gateway routes `https://AGENT_HOST/` (console, `/healthz`, `/readyz`) and nothing under `/api`: browsers reach the API through the BFF, other services over the Docker network.

## Before the first deployment

| # | What | Where | State |
|---|---|---|---|
| 1 | Schema `agent` and `agent_checkpoint` migrated (V50 to V69) | `platform-db`, merged into `dev` on 2026-12-20 (pull request #19); on the server `docker compose run --rm db-roles` in `platform-infra` runs the migrations first | **Done.** They were renumbered from V45 to V63 on the way in: the design-studio work had taken those numbers |
| 2 | The login `agent_app` with its password | `platform-db`'s `roles.sql` creates it when given `-v agent_password=...` | **Open**: `platform-infra`'s `db-roles` job does not pass that variable yet. Locally `uv run tasks.py db-role` does it, reading `platform-infra`'s `.env`; on the server it is one `psql -f roles.sql` by hand with the three passwords until the job is changed |
| 3 | A DNS name for the console, pointing at the server | DNS | Yours |
| 4 | `/bff` on that host routed to `platform-admin-bff`, and a BFF route to this API | `platform-infra`, `platform-admin-bff` | **Open**. Until then the console shell loads and cannot sign in or chat |
| 5 | An audience for this API in the realm | `platform-infra` (realm file) | **Open**. Until then `AUTH_AUDIENCE` stays `platform-core`: the service accepts the tokens the BFF obtains for platform-core |
| 6 | An image of this service in a registry the server can pull from | No pipeline publishes one | **Open**. By hand: below |
| 7 | A provider key with a spending limit set in the provider's console | Google AI Studio | Yours |
| 8 | A Langfuse Cloud project and its two keys | Langfuse | Optional; yours |

## Build the image

On a machine with this repository, at the commit to deploy:

```powershell
docker build -t REGISTRY/platform-aiagent:TAG .
```

```powershell
docker push REGISTRY/platform-aiagent:TAG
```

The tag is the commit's short hash, never `latest`: a rollback is the previous tag. The image holds the code, the console, and `agents/` (the AgentSpec, prices, model chains and MCP pins), so a change to any of those is a new image. It holds no secret. Scan it before it is used (`trivy image --severity HIGH,CRITICAL --ignore-unfixed`); the local image had no finding on 2026-12-19.

## The server's `.env`

In the folder that holds `compose.yaml`, `compose.stage.yaml` and `gateway/config.yaml`, readable by the deploying user only. Values, never committed:

| Variable | Value |
|---|---|
| `COMPOSE_FILE` | `compose.yaml:compose.stage.yaml` |
| `COMPOSE_PROFILES` | `models` |
| `AGENT_IMAGE` | `REGISTRY/platform-aiagent:TAG` |
| `AGENT_HOST` | The console's host name |
| `ENVIRONMENT` | `stage` (the default of the override) |
| `AUTH_ISSUER` | `https://<auth host>/realms/platform`: exactly the issuer in the tokens. Plain http stops the service at start |
| `AGENT_DB_PASSWORD` | The password given to `agent_app` in step 2 |
| `GEMINI_API_KEY` | The provider key. Only the gateway container receives it |
| `VOYAGE_API_KEY` | With knowledge: the key of the embedding model (`voyage-4`, a model API key of MongoDB Atlas). Only the gateway container receives it |
| `LITELLM_MASTER_KEY` | A long random value starting with `sk-`. The agent's key to the gateway |
| `RUNS_ENABLED` | `true`. Set `false` and restart to stop every run of the release (runbook, "Stop everything") |
| `RAGFLOW_URL`, `RAGFLOW_API_KEY` | Written by the knowledge setup below; leave out to run without knowledge |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | Of the cloud project; leave all three out to send no traces |
| `TRACE_CONTENT` | Leave `false`: with `true`, what people write is sent to Langfuse |

Limits with defaults that may be set here too: `USER_DAILY_BUDGET` (5), `TENANT_DAILY_BUDGET` (50), in US dollars per UTC day; `RATE_USER_PER_MINUTE` (20), `RATE_TENANT_PER_MINUTE` (300); `MAX_ACTIVE_RUNS` (8); `DB_POOL_MAX` (10).

## Start

```bash
docker compose pull
```

```bash
docker compose up -d --no-build --wait
```

`--wait` returns when both containers are healthy. Then check, from the server:

```bash
curl -fsS https://AGENT_HOST/readyz
```

`{"status":"ready"}` means the process is up and the database answers as `agent_app`. `/api` on that host must answer 404 from the gateway.

In the service's log (`docker compose logs agent-api`), one line each at start: `models` (the model names per profile: no `mock` may appear), `mcp` (the two tools of the local server), `started` (environment and the pinned AgentSpec).

What cannot be checked yet on a server: a signed-in conversation, because it needs the BFF route (step 4). `uv run tasks.py smoke` does it locally with a Keycloak token and local addresses; it has no server mode.

## Knowledge (RAGFlow)

`uv run tasks.py knowledge-up` starts the appliance, creates its account and key without its web pages, registers the embedding model at the gateway, and writes `RAGFLOW_URL` and `RAGFLOW_API_KEY` into `.env`. It needs this repository and `uv` on the server, and reads `knowledge/ragflow/secrets.env`, which it creates on the first run (git-ignored; back it up with the server's other secrets: the appliance's stores keep the passwords of their first start).

**Open:** it has only run on a developer's machine. The appliance has no server override: check its memory limits against the server before starting it.

A tenant's documents are added with `uv run tasks.py knowledge-ingest <tenant-id> customer <file>...`. There is no ingestion API.

## Release

1. `uv run tasks.py check` and `uv run tasks.py test` on the commit; `uv run tasks.py eval-live` when prompts, the AgentSpec, tools or retrieval changed.
2. If the release has migrations: merge and apply `platform-db` first (`docker compose run --rm db-roles` in `platform-infra`). Migrations here only ever add; the previous image runs on the newer schema.
3. Build and push the image; set `AGENT_IMAGE`; `docker compose up -d --no-build --wait`.

The container is stopped with 30 seconds to finish. A run that was executing is given back and continued by the next start from its last checkpoint; an answer that was half streamed is withdrawn and written again. With one instance there is a gap of up to the lease (30 seconds) before queued and interrupted runs move again.

## Roll back

Set `AGENT_IMAGE` to the previous tag and `docker compose up -d --no-build --wait`. A migration is not rolled back: it is forward only, and the older image must be able to run on it (it can, as long as a migration only adds).

One thing does not roll back: a checkpoint written by a newer image may hold state an older one does not know. A run in flight during a rollback may fail; a new message in that conversation starts a fresh run.

## More than one instance

The design allows it (ADR-0006): instances share nothing but the database, and a run is taken over by another instance when its owner dies (`uv run tasks.py failover`, locally: 8 of 8). `compose.yaml` fixes `container_name`, so a second instance on the same server needs a second service entry or a second project. Each instance opens up to `DB_POOL_MAX + MAX_ACTIVE_RUNS` connections (18 by default) as `agent_app`: count them against the server's `max_connections`.

## Not covered here

- TLS, the firewall, Docker's own hardening, backups of PostgreSQL: `platform-infra`.
- Dashboards and alerts on a server. The service exposes metrics on port 9091 inside Docker and sends traces to an OTLP collector (`compose.monitoring.yaml`, `OTLP_TRACES_ENDPOINT`), and `platform-infra` has the scrape target, the dashboard, the alert rules and Loki collection for both, merged on 2026-12-20. The stage server has no monitoring stack at all, so none of it runs there yet.
- A pipeline that builds, scans and publishes the image.
- Production. This is the stage server; a production deployment is a separate decision.

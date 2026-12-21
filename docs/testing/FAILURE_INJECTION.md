# Failure injection: every dependency, and what happens without it

What this service does when something it depends on is away. Each row says how it was taken away and what
was observed; rows marked **not injected** are read from the code and have not been tried, which is said
plainly rather than implied. Injected on a developer's machine on 2026-12-20 unless another date is given.
The last four code-path rows were injected on 2026-12-21; one of them disproved what this file claimed.

The probe for most rows is `uv run tasks.py smoke` (a real token, a message through the gateway, an answer)
and the counters at `/metrics`, which survive the fixture tenant being deleted.

| Dependency | Taken away by | The person sees | The service | Evidence |
|---|---|---|---|---|
| The platform's PostgreSQL | `docker network disconnect platform-db_platform-db-net platform-aiagent` | — (not injected with a message in flight) | `/healthz` stays 200, `/readyz` answers 503 `NOT_READY` within seconds, so the gateway stops routing to the instance. It recovers by itself when the database comes back | Injected: 200/200 before, 200/503 during, 200 after reconnecting |
| The model gateway (LiteLLM) | `docker stop platform-aiagent-gateway` | The message is accepted (202) and never answered: the run ends `FAILED`, reason `model unavailable` | Each model of the chain is tried once, not retried: a refused connection is not a transient error. `model_attempt_failed` with `OpenAIConnectionError` for each | Injected: `smoke` 5 of 6 (the answer line fails), counters `agent_model_attempts_total{status="FAILED"}` 1 per model and `agent_runs_total{outcome="failed"}` 1 |
| The model provider (quota, HTTP 429) | A local endpoint answering 429 as the first model of the chain, behind the real client and the real `Router` | A slower answer, or none if every model is refused | The router waits 2 s then 4 s on the same model, then the next of the chain | Injected 2026-12-21, both cases: every model refusing → 3 attempts with gaps of **2.0 s and 4.0 s**, then `ModelUnavailable`, 6.0 s in all; first model refusing with a real one behind it → the same 3 attempts, then the gateway answered, 7.6 s in all. Also seen in the wild on 2026-12-19 during `eval-live`: 7 refusals, one case unanswered. LiteLLM's own `rpm: 1` was tried first and does not limit a single deployment in memory: 3 of 3 calls answered |
| RAGFlow (knowledge) | `knowledge-down` | An answer, with no sources, saying the knowledge base could not be reached | The tool answers with its failure; the run is not failed | `uv run tasks.py knowledge-check`, 2026-12-19 |
| Langfuse (tracing) | `docker stop platform-aiagent-langfuse` | Nothing: the answer is normal | Nothing in the log either. The SDK exports in its own thread and drops what it cannot send; `tracing_failed` covers only the calls this service makes, not the export | Injected: `smoke` 6 of 6, zero `tracing_failed` lines |
| The platform's collector (Alloy) | `docker stop platform-local-alloy-1` | Nothing | As above: spans are dropped by the exporter's own thread, silently | Injected together with Langfuse: `smoke` 6 of 6 |
| Keycloak (the signing keys) | `docker stop platform-keycloak` | Nothing, until the service restarts | **Not what this file used to claim.** `PyJWKClient` caches keys by `kid`, so a warm instance keeps accepting tokens signed by a key it has already seen: Keycloak being away costs nothing until the process restarts. A cold instance can fetch no keys and refuses every token with 401 | Injected 2026-12-21, `GET /api/v1/me` with one valid token throughout: Keycloak up 200; Keycloak stopped, verifier warm **200**; agent restarted with Keycloak still down, verifier cold **401**; Keycloak started, healthy in 10 s, fresh token 200. The old claim ("without them no token can be checked") was true only of the cold case |
| The local MCP server | Its command replaced with a module that does not exist, against the real `mcp_adapter.discover` inside the running container | Those two tools are missing from the answer | `mcp_server_unavailable` is logged and the server costs its tools and nothing else; a tool whose hash no longer matches costs only that tool | Injected 2026-12-21: server present → both tools offered; server away → `mcp_server_unavailable error=ExceptionGroup`, **zero** tools; one pin changed → `mcp_tool_changed tool=convert_units`, the other tool still offered. The service was not restarted with a broken server, so "the rest of the agent is unaffected" is shown at the registry, not end to end |
| Another instance of this service | `docker kill -s KILL` while it streams | The half-written answer is withdrawn and the whole answer arrives once | The other instance takes the run over when the lease runs out (about 30 s), charges the dead instance's hold as `ORPHANED`, and finishes from the checkpoint | `uv run tasks.py failover`, 8 of 8, 2026-12-20 |
| Traefik (the gateway) | `docker stop platform-traefik` | The console and health are unreachable | Nothing of this service's own: it publishes no port, so there is no way in but the gateway | Injected 2026-12-21: `docker port platform-aiagent` is empty, console 200 before, **no answer at all** (curl 000) with Traefik stopped while the service answered 200 on its own loopback, 200 again 3 s after starting it. Owned by `platform-infra` |

## What this says

- **The run survives what is not essential to it.** Knowledge, tracing and the collector can all be away
  and a person still gets an answer. Only the database and the model gateway stop it.
- **A tracing outage is invisible here.** Nothing in this service's log says that spans are being dropped;
  it is noticed in Langfuse or Grafana. A metric for dropped spans would close that, and is not built.
- **A database outage is announced by `/readyz` only.** The sweeper did not log anything in the ten seconds
  it had no database: its queries were waiting, not failing. `/readyz` is what takes the instance out of
  rotation, and what an alert should watch.
- **The gateway being down fails fast rather than retrying**, because a refused connection is not treated
  as transient. Right for a gateway that is down; it also means a gateway restart during a run costs that
  run, which a retry of the first model would have saved.

## Not covered

- A slow dependency rather than an absent one (a model that answers in 90 seconds, a database that takes
  seconds per statement): no delay was injected.
- A partial failure: one model of the chain refusing while the other answers, or RAGFlow answering with
  nonsense.
- The database going away while a run is executing, and what the person's message does during the outage.
- Any of this on a server, or with more than one instance except the failover check.

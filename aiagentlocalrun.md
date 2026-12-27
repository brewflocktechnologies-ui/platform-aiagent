# Running the AI agent locally, and testing it end to end

Every command below was run on a developer's Windows machine on 2026-12-21, and the output shown is what
it printed. Where something was not run, it says so.

Three repositories take part. **Start them in this order**, because each waits on the one before it:

| Order | Repository | What it gives the agent |
|---|---|---|
| 1 | `INFRA\platform-infra` | PostgreSQL, Traefik (every host name), Keycloak (sign-in), Valkey (the BFF's sessions) |
| 2 | `DB\platform-db` | The schema `agent` and the login `agent_app` — applied by the stack's own migration job |
| 3 | `AI\platform-aiagent` | The agent itself, its model gateway, and the console |
| 3b | `BE\BFF\platform-admin-bff` | Only needed for the console's own path (`console-check`) and for signing in with a browser |

Shell: **PowerShell** for everything except the two `bash scripts/...` lines, which need Git Bash or WSL.

---

## 0. Before the first run

**Docker Desktop must be running**, with about 16 GiB available to it if you want RAGFlow as well
(`.wslconfig` on Windows). Without RAGFlow, 8 GiB is enough.

You need **two `.env` files that are not in git**. Neither holds anything secret in this document — set
your own values.

**`AI\platform-aiagent\.env`** — copy `.env.example` and fill it in. The minimum for a working agent:

```powershell
Copy-Item .env.example .env
```

| Key | Why |
|---|---|
| `AGENT_DB_PASSWORD` | The password of the database login `agent_app`. Any value; step 2 creates the login with it |
| `GEMINI_API_KEY` | The provider key. **Only the gateway container reads it**, never the agent |
| `VOYAGE_API_KEY` | For knowledge only: the embedding model `voyage-4`. A model API key of MongoDB Atlas; without a payment method there it answers three requests a minute |
| `COMPOSE_PROFILES=models` | Starts the model gateway with the service |
| `MODEL_GATEWAY_URL=http://model-gateway:4000` | Where the agent sends model calls |
| `LITELLM_MASTER_KEY` | Any long random value starting `sk-`. The agent holds this, never the provider key |

Leave every other key commented out for a first run. Without `GEMINI_API_KEY` the service still starts
and still answers, on a **mock model** — useful for the test suite, useless for judging answers.

**`BE\BFF\platform-admin-bff\.env`** needs `KEYCLOAK_CLIENT_SECRET` and `VALKEY_PASSWORD`; see that repository's
`docs/operations/LOCAL_DEVELOPMENT.md`. Skip this if you are not doing step 7.

---

## 1. Start the platform

```powershell
cd E:\AGENTICAI-SUPPORT-PLATFORM\INFRA\platform-infra
docker compose up -d
```

Then add Keycloak and Valkey, and wait until they are healthy. This is a bash script:

```powershell
bash scripts/up-local.sh cache identity
```

`cache` is Valkey (the BFF keeps sessions there) and `identity` is Keycloak. The script also runs
`keycloak-dev-users.sh`, which creates the realm users **`admin@example.test`** (with the realm role
`platform-admin`) and `name@example.test`. Their password is `KEYCLOAK_TEST_USER_PASSWORD` in
`INFRA\platform-infra\.env`.

Check it:

```powershell
bash scripts/status-local.sh
```

The database migration job runs as part of `docker compose up -d` and applies `platform-db`, schema
`agent` included. You do not run Flyway yourself, and **you never write SQL for this service** — the
schema belongs to `platform-db`.

---

## 2. Create the agent's database login

Once per machine, and again whenever you change `AGENT_DB_PASSWORD`:

```powershell
cd E:\AGENTICAI-SUPPORT-PLATFORM\AI\platform-aiagent
uv sync
uv run tasks.py db-role
```

This creates the login `agent_app` with the password from your `.env` (and the database `langfuse`, if
you set `LANGFUSE_DB_PASSWORD`). The agent connects as `agent_app` and never as `postgres` or
`platform_app` — its settings refuse an administrator login.

---

## 3. Check everything the agent needs

```powershell
uv run tasks.py doctor
```

Seven lines, all `ok`, is what you want:

```
ok    Docker is running
ok    platform stack is up (gateway and database containers)
ok    platform database answers
ok    schema agent is migrated (platform-db)
ok    login agent_app exists (tasks.py db-role)
ok    .env has AGENT_DB_PASSWORD
ok    Keycloak is up (platform stack, identity)
```

Each line names what fixes it. Do not go on with a `FAIL` here — every later step depends on all seven.

---

## 4. Start the agent

```powershell
uv run tasks.py up
```

It builds the image and waits for health. It ends with the address:

```
up: http://agent.platform.localhost
```

That host is the console. `/api` is **not** routed from outside: a browser reaches the API only through
the BFF, and other services reach it over the internal Docker network.

```powershell
uv run tasks.py logs
```

---

## 5. The quick live check

```powershell
uv run tasks.py smoke
```

Six checks through the gateway with a real Keycloak token:

```
ok    gateway /healthz is 200
ok    gateway /readyz is 200 (database reachable as agent_app)
ok    gateway / serves the console
ok    gateway does not route /api (404 from Traefik)
ok    Keycloak token accepted; none and a tampered one refused
ok    a member's message is queued and answered
```

If smoke passes, the agent works. The fourth line is worth reading twice: `/api` returning 404 from
Traefik is correct, not a fault.

---

## 6. The full end-to-end run

This is the one to run when you want to know the whole thing works. About two minutes, a fraction of a
cent on the real model.

```powershell
uv run tasks.py e2e
```

It creates a throwaway tenant, holds a conversation, calls a tool, **restarts the service with an
approval pending**, resumes, decides the approval, and checks the audit record. Run on 2026-12-21:

```
      answer: 'It is currently 2026-12-21T02:28:19+00:00.'
      after the approval: "I've saved that your plan is Team."
      later turn: 'Team'  (turns: 6)
ok    1 every service it needs is up
ok    2 the console is served (not a browser: criterion B)
ok    3 a conversation is created
ok    4 a question is accepted
ok    5 the token says who, the header which tenant
ok    6 the agent answers
skip  7 knowledge is searched: skipped: RAGFlow is not running
ok    8 a permitted tool is called
skip  9 the answer is grounded where it should be: skipped: see knowledge-check
ok    10 the answer was streamed, not posted whole
ok    11 every model call is metered and traceable
ok    12 the conversation and its checkpoints are stored
ok    16 an approval is asked for, before the restart
ok    13 the service is restarted and comes back
ok    14 the conversation is resumed, with its history
ok    15 the history is in order, question then answer
ok    17 the approval outlived the restart and is decided
ok    18 the confirmed write happened
ok    18 and it is on the audit record
ok    and a later turn uses what came before
```

**Steps 7 and 9 skip unless RAGFlow is running** (step 9 below). With it, this is 20 of 20.

`e2e` does not use a browser. Step 2 only checks that the console is served.

---

## 7. The console's own path (needs the BFF)

This is the closest thing to a person using the agent, without a person. Start the BFF first:

```powershell
cd E:\AGENTICAI-SUPPORT-PLATFORM\BE\BFF\platform-admin-bff
docker compose up -d --build --wait
```

```powershell
cd E:\AGENTICAI-SUPPORT-PLATFORM\AI\platform-aiagent
uv run tasks.py console-check
```

Thirteen checks, about a minute. It signs in through the BFF **on the console's own host**, holds a
conversation through `/bff/agent/...`, confirms an approval, and reads the cost report. Run on
2026-12-21:

```
      costs: spent today 0.00197260, projected 0.02165324, 1 day/model/outcome rows, 1 people
      7 deltas: first at 8.4s, last at 9.4s (spread 1.0s), answer complete at 9.4s
ok    the console's host reaches the BFF
ok    it signs a person in there
ok    the browser holds a session cookie, never a token
ok    the agent answers through the proxy
ok    a question is answered
ok    the answer is streamed
ok    and it arrives as it is written, not in one burst at the end
ok    an approval reaches the browser
ok    and is decided through the proxy
ok    the confirmed write happened
ok    the cost report refuses a member
ok    an administrator reads the cost report
ok    and it has what this conversation spent
```

The two measured lines matter more than the ticks. **"7 deltas … spread 1.0s"** is the proof that the
answer arrives while it is being written: a buffered response would arrive as one burst at the end. The
`costs:` line is the real cost report, in dollars, for that conversation.

It reads `KEYCLOAK_TEST_USER_PASSWORD` from `INFRA\platform-infra\.env` and signs in as
`admin@example.test`. No token ever reaches the client — only a session cookie.

### Signing in yourself

Open **http://agent.platform.localhost** and sign in as `admin@example.test` with that password. You
will need a **workspace id**: the console asks for one, because the agent has no memberships API to fill
a picker from yet. Use a tenant you are a member of.

**This is the one step nobody has done.** Every check above drives the same origin, the same session
cookie and the same calls a browser makes, but no person has typed the password into the console. It is
the last gap in acceptance criterion B — see `docs/RELEASE_READINESS.md`.

---

## 8. Everything else worth running

| Command | What it proves | Cost |
|---|---|---|
| `uv run tasks.py test` | The whole suite, 253 tests. **It stops the running service first** | Free, mock model |
| `uv run tasks.py check` | Format, lint, types, import rules, advisories, secret scan of the history | Free |
| `uv run tasks.py model-check` | Every model's price and usage against the gateway | A fraction of a cent |
| `uv run tasks.py approval-check` | A fact is saved only after the person confirms (9 checks) | ~1 minute |
| `uv run tasks.py memory-check` | A closed conversation is remembered, then forgotten | ~1 minute |
| `uv run tasks.py mcp-check` | The local MCP server's two tools answer a question | ~30 seconds |
| `uv run tasks.py failover` | Two instances; kills the one executing a run, the other finishes it | ~1 minute |
| `uv run tasks.py load` | Rising numbers of conversations, `docs/testing/LOAD_TEST.md` | ~3 minutes, mock model |
| `uv run tasks.py eval-live` | 29 graded cases on the real model | ~6 minutes, ~2 cents |
| `uv run tasks.py trace-check` | A run's Langfuse trace against its ledger rows | Needs Langfuse keys |

`test` runs integration tests against the shared local database as `agent_app`. A running service would
execute their queued runs itself, which is why it stops the service — with plain `pytest`, stop it
yourself.

---

## 9. Knowledge (RAGFlow), optional

RAGFlow is a 2.5 GB appliance and the heaviest part of the stack. Only needed for the two knowledge
steps of `e2e` and for `knowledge-*`.

```powershell
uv run tasks.py knowledge-up
uv run tasks.py knowledge-ingest <tenant-id> customer .\some-document.md
uv run tasks.py knowledge-check
uv run tasks.py knowledge-down
```

`knowledge-up` creates RAGFlow's account and API key and writes `RAGFLOW_URL` and `RAGFLOW_API_KEY` into
your `.env`. It needs the model gateway, which supplies its embedding model.

---

## 10. Tracing and monitoring, optional

**Langfuse locally**: add `observability` to `COMPOSE_PROFILES`, set the `LANGFUSE_*` keys, run `db-role`
once more (it creates the database), then `up`. The page is http://langfuse.platform.localhost.

**The platform's monitoring stack** (Prometheus, Grafana, Alertmanager, Loki, Tempo):

```powershell
cd E:\AGENTICAI-SUPPORT-PLATFORM\INFRA\platform-infra
$env:COMPOSE_PROFILES='observability'; docker compose up -d
```

Do **not** set `COMPOSE_FILE` here — that repository's `.env` already lists its five compose files, and
overriding it drops `compose.local.yaml` and with it Traefik's published port 80.

Then join the agent to it:

```powershell
cd E:\AGENTICAI-SUPPORT-PLATFORM\AI\platform-aiagent
docker compose -f compose.yaml -f compose.monitoring.yaml up -d agent-api
```

On Windows, use `-f` flags rather than `COMPOSE_FILE=a:b` — the separator there is `;`, not `:`.

Prometheus is at http://127.0.0.1:9090 and finds the agent at `platform-aiagent:9091` through a target
file that `platform-infra` owns. Check the scrape with:

```powershell
curl.exe -s "http://127.0.0.1:9090/api/v1/targets?state=active" | Select-String aiagent
```

---

## Stopping

```powershell
cd E:\AGENTICAI-SUPPORT-PLATFORM\AI\platform-aiagent
uv run tasks.py down
```

```powershell
cd E:\AGENTICAI-SUPPORT-PLATFORM\INFRA\platform-infra
bash scripts/down-local.sh
```

Neither removes a volume, so your database survives. **Never add `-v`** unless you mean to lose every
tenant, conversation and migration on the machine.

---

## When something is wrong

| What you see | What it usually is |
|---|---|
| `doctor` fails on the schema or the login | The stack is up but its migration job has not finished, or `db-role` was never run |
| The service will not start outside `ENVIRONMENT=local` | By design: no mock model for real people, and no plain-http issuer |
| A 401 from the API with a valid token | The agent restarted while Keycloak was down. Its key cache is empty and it can fetch none — restart it once Keycloak is healthy |
| The console shows yesterday's page | The browser cached it. `ui/` is **copied into the image**, so after editing it you need `up --build`, then a hard reload |
| `000` from curl on any `*.platform.localhost` host | Traefik is down, or its port 80 was lost by overriding `COMPOSE_FILE` in `platform-infra` |
| `CONVERSATION_BUSY` (409) | The previous message in that conversation is still being answered. One run at a time per conversation |
| A model call fails with 429 | The provider's quota. The router waits 2 s, then 4 s, then tries the next model of the chain |

Dependency by dependency, with what was measured when each was taken away:
`docs/testing/FAILURE_INJECTION.md`. What an operator does: `docs/operations/RUNBOOK.md`.

---

## What this document does not cover

- **Running on a server.** Nothing here has. The server override is `compose.stage.yaml` and the guide is
  `docs/operations/DEPLOYMENT.md`, which lists six open prerequisites in other repositories.
- **A browser sign-in by a person**, as said in step 7.
- The agent dashboard (`FE\DASHBOARD\platform-agentweb`) and the chat widget, which do not talk to this
  service yet.

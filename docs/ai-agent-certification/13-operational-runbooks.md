# 13. Operational runbooks

What an operator can do today with what exists. More detail: `docs/operations/RUNBOOK.md` and `docs/operations/DEPLOYMENT.md`. None of these runbooks has been exercised as written here.

API routes are under `/api/v1`, are not routed by the gateway, and need a signed-in token. No command obtains one for an operator: use the BFF path or call from inside the Docker network. `tasks.py` commands need this repository and `uv`.

## 1. Suspend an agent's certification

**When:** an agent, or the platform, must no longer be shown as certified.

1. Set `suspended: "<reason>"` in `certification/agents/<id>.yaml` (platform: `certification/platform.yaml`).
2. `uv run tasks.py certify-status`

**This does not stop the agent.** It is a record. To stop traffic see runbook 9. For a tenant's own agent, `POST /api/v1/admin/agents/{slug}/archive` stops new conversations only.

**Verify:** the subject shows `SUSPENDED`; the command exits 1.
**Recorded:** the manifest change in git. To lift it, remove the line.

## 2. Re-certify after a change

**When:** `certify-status` shows `EXPIRED`, or before releasing a change to a certified part.

1. `uv run tasks.py certify-status` (add `--agent <id>` for one agent). It names the changed parts and the gates to prove again.
2. Read what changed in those gates.
3. Run a whole profile (there is no partial run): `uv run tasks.py certify --profile local-full`, and `--agent <id>` for each agent affected.
4. Open `report.md` in the evidence folder the command prints.
5. After reading it: the same command with `--record`. This runs the profile again and records that run.

**Verify:** `certify-status` no longer says `EXPIRED`.
**Recorded:** `certification/status/<subject>.json` and `history.jsonl` (commit them). A local result reads "LOCAL VERIFIED — CLOUD / PRODUCTION CERTIFICATION PENDING".

## 3. Model provider outage or rate limit

**When:** runs end `FAILED` with `model unavailable`; `model_attempt_failed` repeats in the log.

1. `docker compose logs --since 10m model-gateway` shows the provider's HTTP status.
2. 429: the quota. Wait, or raise it at the provider. The router does not wait as long as the provider asks (control G08-29).
3. 401 or 403: the key. See runbook 8.
4. Gateway unhealthy: `docker compose up -d model-gateway`.
5. Moving to another provider: No command exists: there is no switch on a running service and no cross-provider failover; it is a change of `agents/models.yaml` or the agent definition and a new image (control G12-14 measures it).
6. Re-sending a failed run: No command exists: there is no retry route (control G08-14). The person sends again.

**Verify:** `uv run tasks.py model-check` (live, a fraction of a cent).
**Recorded:** `agent.model_invocation` (every attempt), `agent_model_attempts_total`, logs.

## 4. Knowledge base (RAGFlow) outage

**When:** answers have no sources and say the knowledge base could not be reached. Runs still complete.

1. `docker ps --filter name=platform-aiagent-ragflow`
2. `uv run tasks.py knowledge-up` (safe to repeat).
3. If documents are lost: `uv run tasks.py knowledge-ingest <tenant-id> customer <file>...` from the source files. RAGFlow's volumes have no backup. Ingesting a file that is already there adds a second copy (control G12-16).

**Verify:** after recovery, `uv run tasks.py knowledge-check`. It stops RAGFlow itself as part of the check: do not run it during an incident or on a server in use.
**Recorded:** `tool.completed` events; logs. No alert and no health check for the knowledge base exist (control G02-21).

## 5. Runaway cost for a tenant

**When:** `agent_budget_refused_total` rises, or costs look wrong.

1. See the spend: `GET /api/v1/admin/costs` and `GET /api/v1/admin/budgets` (tenant administrator).
2. Cap the whole tenant (platform administrator): `PUT /api/v1/admin/tenants/{id}/budget` with `{"hard_limit": "0"}`, or a small amount in US dollars per UTC day.
3. Or cap people (tenant administrator): `PUT /api/v1/admin/budgets/user` with `{"hard_limit": "0"}`; add `"user_id"` for one person.
4. A hard limit stops new model calls. It does not stop a call in flight or an approved tool.
5. Spend outside the ledger (embeddings, judge): No command exists: they are not metered (control G06-04).
6. A limit across all tenants: No command exists: set one in the provider's console (control G06-03).

**Verify:** the next message gets the fixed budget answer, event `budget.warning` with `hard: true`.
**Recorded:** audit event `budget.changed`. Note the old value first, and restore it afterwards.

## 6. Stuck runs

**When:** a conversation answers 409 `CONVERSATION_BUSY`, or runs stay `QUEUED` or `RUNNING`.

1. Check `GET /readyz` and the log for `sweep_failed`.
2. Look (read only, as administrator, `docker exec -i platform-db-local psql -U postgres -d platform`):

```sql
SELECT status, count(*), min(created_at) FROM agent.run
WHERE status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED') GROUP BY 1;
SELECT kind, count(*), min(due_at) FROM agent.pending_work GROUP BY 1;
```

3. A lapsed lease (30 s) with a healthy instance is taken over by the sweep without action.
4. The person can cancel their run: `POST /api/v1/runs/{id}/cancel`.
5. Cancelling another person's run: No command exists: cancel is owner-only (control G01-10).
6. A growing queue: a second instance or a higher `MAX_ACTIVE_RUNS` (see RUNBOOK).

**Never** change `agent.run`, `agent.reservation` or `agent.budget_balance` by hand.
**Verify:** the two queries fall to normal. **Recorded:** run events, `agent_work_failed_total`, logs.

## 7. Roll back a release

**When:** a release misbehaves. Stage only; never run on a server.

1. Set `AGENT_IMAGE` to the previous tag in the server's `.env`.
2. `docker compose up -d --no-build --wait`
3. Do not roll back a migration: they are forward only.

A run in flight may fail if the newer image wrote state the older one does not know (control G02-15); a new message starts a fresh run.
A tenant's own agent: move its alias back to the previous version through the `/api/v1/admin/agents` routes (`docs/api/openapi.json`).

**Verify:** `curl -fsS https://AGENT_HOST/readyz`; the log line `started` shows the pinned AgentSpec.
**Recorded:** No command exists: nothing records which image was deployed, by whom (control G11-16). Write it in the work item.

## 8. Rotate a provider key

**When:** a key is exposed, refused, or due. Never print or commit a key.

Platform key:

1. Create the new key at the provider.
2. Set `GEMINI_API_KEY` in `.env`.
3. `docker compose up -d model-gateway`
4. Revoke the old key at the provider.

A tenant's own key (only with `compose.byok.yaml`): the tenant administrator sends `PUT /api/v1/admin/model-credentials/{provider}` with the new key (replaced in place). To remove: `DELETE` on the same path; later runs use the platform's key for that provider.

`LITELLM_MASTER_KEY`: set it, restart gateway and service together, then `uv run tasks.py knowledge-up` again. **Never change `LITELLM_SALT_KEY`.**

**Verify:** `uv run tasks.py model-check` for the platform key. For a tenant key there is no test call: a wrong key shows as failed runs.
**Recorded:** audit `model_credential.set` or `.removed` for tenant keys. A platform key rotation records nothing: write it in the work item.

## 9. Emergency stop

**There is no kill switch** (controls G01-10, G12-09). Use the closest action and know what it leaves running.

| Scope | Action | What it does not stop |
|---|---|---|
| One tenant | Tenant hard budget 0 (runbook 5) | Calls in flight, approved tools |
| One tenant agent | Archive it | Conversations under way |
| All model calls | Revoke the provider key at the provider | Tools; tenants with their own keys |
| The whole service | `uv run tasks.py down` (local). On a server: No command exists in `tasks.py`; use Compose in the deployment folder, as `down` does (`docker compose down`) | Nothing runs while it is down. **Unfinished runs resume at the next start** |

**Verify:** `GET /readyz` fails when the service is down; no new rows in `agent.model_invocation`.
**Recorded:** budget changes and archive in audit. Stopping the service records nothing: write down time, reason and who.

## 10. Request a waiver

**When:** a non-critical control fails and a named person accepts the risk for a time.

Add to the manifest of the subject:

```yaml
waivers:
  - control: <G..-..>
    reason: <why, at least 10 characters>
    risk: <what can happen, at least 10 characters>
    approved_by: <name>
    expires: <date>
```

Then run the profile again.

Rules (`certification/policy.py`):

- A critical control cannot be waived.
- A waiver shows as `WAIVED`, never `PASS`. It no longer blocks the verdict or the level, so read the waiver list in every report.
- An expired waiver is refused and listed in the report.

**Verify:** the report shows the control `WAIVED` with reason, risk, approver and date, and no refused waiver.
**Recorded:** the manifest change in git and `result.json`.

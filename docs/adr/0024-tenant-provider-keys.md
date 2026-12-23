# ADR-0024: Claude, and a tenant's own provider key

Status: Accepted (PRODUCTOPS-52). Builds on ADR-0012, and keeps its rule: provider keys exist only in
the model gateway.

## Context

Every tenant was answered by Gemini with the platform's key. A tenant may want Claude, and may want (or be
required) to pay its provider itself, with its own key. The agent image must still hold no provider key.

## Decision

1. **Claude is configuration.** `gateway/config.yaml` lists `claude-sonnet-5-5` and `claude-haiku-5-5` with
   `ANTHROPIC_API_KEY`; `agents/prices.yaml` has their prices from Anthropic's price page (read
   2026-12-22); `agents/models.yaml` has the profiles `claude-balanced` and `claude-economy`. An agent is
   answered by Claude by naming such a profile. Still `ChatOpenAI` on the gateway's OpenAI route for every
   model: ADR-0012's Anthropic route (`ChatAnthropic`) is not built, so prompt-cache control stays unused.
2. **A tenant's key is kept by the gateway, in its own database.** With `compose.byok.yaml` the gateway
   runs with the database `litellm` (created by `platform-db`'s `vendor-databases.sql`),
   `STORE_MODEL_IN_DB` and a salt key it encrypts with. A key is registered as one model per model of the
   provider, named `tenant-<tenant id>-<model>`, through the gateway's `/model/new`. Only
   `models/vault.py` does this. Checked on the pinned image: it starts read-only in this mode, the key is
   not returned by `/model/info`, and a registered model answers at once.
3. **We keep a reference, never the key.** `agent.model_credential` (tenant, provider, last four
   characters, who, when; forced row-level security). `GET /admin/model-credentials`,
   `PUT` and `DELETE /admin/model-credentials/{provider}`, permission `agent.admin`, audited
   (`model_credential.set`, `model_credential.removed`) with the provider's name only.
4. **A run asks for its tenant's copy.** At the start of every segment the agent reads which providers its
   tenant has a key for; the router then asks the tenant's copy of each model of such a provider. With its
   key and no other: a refused tenant key never falls back to the platform's key for that provider, only
   to the next model of the chain. The tenant comes from the run's claim, never from a request.
5. **Same price, same ledger, same budgets.** The attempt is priced and recorded under the model's name.
   What a tenant's key does to a model is counted against that tenant's copy only (the circuit breaker
   key is per tenant), so one tenant's wrong key rests nothing for another.
6. **Order of writes.** Giving a key: gateway first, then the row, so a row never names a key the gateway
   lacks. Taking it back: row first, then the gateway, so no run asks for a key being removed; a repeated
   `DELETE` finishes a removal the gateway did not answer (502 `KEY_NOT_KEPT`).
7. **Off by default** (`MODEL_CREDENTIALS=false`): the routes answer 409 `MODEL_CREDENTIALS_OFF`. Since
   2026-12-23 a run still reads the table whenever a gateway is configured: a tenant that recorded a key for a
   provider is never answered with the platform's key for it, and with the feature off its models of that provider
   are refused (`OWN_KEY_UNUSABLE`) instead of silently answered (certification control G06-07).

## Consequences

- The gateway's database is state to back up, and the salt key can never change: keys stored with it could
  not be read again. It is one more secret of the server, beside the master key.
- The agent's gateway key is the gateway's master key, which may register models. Per-caller gateway keys
  and one gateway team per tenant (ADR-0012, decision 9) are still not used.
- A key is not tried when it is given (every model attempt goes through the meter, and this one would
  not): a wrong key shows as runs that fail with "model unavailable".
- Changing `agents/models.yaml` or `agents/prices.yaml` makes the regression gate stale once a baseline
  exists (ADR-0023): by design, a change of model is to be measured.
- Not done: rotation of the salt key, a tenant's own models or endpoints (only keys for the providers the
  release lists), usage reports that separate a tenant's own spend from the platform's.

## Amended after review, 2026-12-22

- **A key is replaced in place.** `Vault.keep` asks the gateway to update each of the tenant's models
  (`/model/update`) and adds one only when the gateway has none (`/model/new`). Nothing is removed first,
  so a gateway that fails midway leaves every model with a key, old or new; the answer says the change
  may be half done and the same request again finishes it. Probed on the pinned gateway: update of a name
  that does not exist is 400, of one that does is 200, one copy remains, and the next call uses the new
  key at once.
- **One provider per agent.** A definition is refused when `triage_profile` or a routed profile uses a
  model of another provider than `profile`, or when `profile` itself spans two (`runtime/validate.py`,
  from the `providers` map of `agents/models.yaml`). Before, a tenant with its own Claude key had its
  sorting, summaries, memory notes and cheaper answers sent to Gemini on the platform's key. A version
  published before this rule is not checked again.
- Still open: what a tenant spends on its own key is held against the platform's budgets and is not
  marked in the ledger; the gateway key the service holds can call any tenant's copy of a model.

## Amended 2026-12-23: whose key paid, and what the gateway holds

- Every model attempt records `own_key` (`agent.model_invocation.own_key`, platform-db V76.1): true when
  the tenant's copy of the model answered. `GET /admin/costs` groups by it and a run's attempts show it.
  The cost is still what the call would have cost at our prices and still counts against the limits;
  whether it should is a product decision that is not taken. A hold charged as orphaned or by the reaper
  is recorded as the platform's, since the reservation does not say.
- `GET /admin/model-credentials` shows `offered` (provider -> models of the release) and `held` (provider
  -> models the gateway has this tenant's key for; null when the gateway did not answer). Fewer held than
  offered: a model was added since the key was given, send the key again. Held and not recorded: a
  removal did not finish, send the DELETE again. Nothing repairs either by itself.

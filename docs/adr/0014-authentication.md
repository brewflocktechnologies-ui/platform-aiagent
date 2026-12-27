# ADR-0014: Keycloak tokens verified by the API; console behind the BFF

Status: Accepted. Revised in Phase 1 (2026-12-19): the tenant and the permissions come from the platform's own records, not from token claims. Since 2026-12-27 `platform-admin-bff` (Go) stands where this text says `platform-bff` (PRODUCTOPS-57); the decision is unchanged

## Context

The platform signs people in through `platform-bff` with Keycloak; no token reaches a browser. The platform stack already runs Keycloak with test users and can mint tokens for them. `python-jose` is stale; FastAPI's own tutorial uses PyJWT.

## Decision

### API

- The API accepts a bearer token and verifies it with PyJWT: algorithm fixed to RS256, issuer exact, audience contains this API, expiry and not-before with small leeway, keys from the realm's JWKS cached by `kid`.
- **The token says who, never which tenant.** Phase 1 found that the platform's tokens carry no tenant claim and no tenant roles: `platform-core` selects the tenant with the `X-Tenant-ID` header and checks membership in the database, and permissions are rows in `platform.role_permission`. The agent does the same, so there is one way on the platform.
- `X-Tenant-ID` is only a request. `agent.enter_tenant(issuer, subject, tenant)`, a function in `platform-db`, answers the platform user and the permissions of their tenant role when they are an active member of an active tenant, and sets `app.tenant_id` for that transaction; otherwise it answers nothing. It is the service's only view of platform tables: `agent_app` has no right on schema `platform`.
- `Principal(tenant_id, user_id, permissions)` is built from that answer inside the tenant transaction. Nothing in a body, a tool argument or model output can set the tenant.
- A refusal is the same 403 whether the tenant does not exist, the person is not a member, or the permission is missing.
- Settings are `AUTH_ISSUER`, `AUTH_JWKS_URL`, `AUTH_AUDIENCE`. `ENVIRONMENT` defaults to `production`; a plain-HTTP issuer is accepted only when it is explicitly `local`.
- There is no built-in token-minting mode. Local development uses the platform's Keycloak. Automated tests generate a key pair and serve its JWKS from the test process.

### Permissions

Platform permissions, seeded by `platform-db` and attached to tenant roles there. The service checks a permission, never a role name.

| Permission | Tenant roles that have it (seed) | Can |
|---|---|---|
| `agent.use` | Owner, admin, member | Chat, own conversations and memory, confirm own `user_confirm` actions |
| `agent.approve` | Owner, admin | Decide `staff_approval` requests that are not their own |
| `agent.admin` | Owner, admin | Configuration views, tenant cost reports, retry failed runs, delete a user's memory |

Platform administration (cross-tenant cost reports, release pins, MCP server approval, budgets) is the realm role `platform-admin` in the token, as in `platform-core`.

Cross-tenant reads go through report functions defined with the schema (`SECURITY DEFINER`, aggregates only), not by bypassing row-level security in the service.

### Token lifetime and long runs

- A run acts with the principal verified when it started; that snapshot is stored in graph state and is valid only for that run's executing time, which is capped by the run limits.
- A decision on an approval is always authorised by the decider's own fresh token, never by the stored snapshot.
- A stream is authorised when it connects and is closed when the session behind it ends; the browser reconnects through the BFF, which refreshes or refuses.
- An expired token on any request is 401 with the standard error body; the console sends the user back to sign in and resumes the stream afterwards.

### Console

- The console's host (`agent.platform.localhost`) is routed by Traefik: `/` to the static console served by agent-api, `/bff` to `platform-bff`. Same origin, so the BFF session cookie works and the browser never holds a token.
- The console signs in with the BFF's existing login endpoint from its own small sign-in page, and calls the API as `/bff/agent/...`, which the BFF proxies to agent-api with the user's token.
- agent-api's `/api/v1` is not routed publicly; only the BFF and other services reach it.
- Service callers use Keycloak client-credentials tokens with this API as audience.

## Open

| Question | Owner |
|---|---|
| An audience for this API in the realm. Until then the service accepts the audience `platform-core`, which is what the BFF's tokens carry (`AUTH_AUDIENCE`) | `platform-infra` (Keycloak realm) |
| Whether `TENANT_MEMBER` should have `agent.use` by default | Product owner |
| A BFF proxy route to the agent API that streams `text/event-stream` unbuffered and without a response timeout | `platform-bff` |

Until the BFF route exists, the API is exercised by tests and by `curl` with a token from the platform's token script; the console cannot sign in. That dependency is on the roadmap for Phase 1.

## Alternatives

| Option | Why not |
|---|---|
| A local signing-key mode in the service | A token would sit in the browser and the guard would be one setting. The platform already has Keycloak locally |
| API keys per tenant (as in `AI\standalone-agent`) | No user identity, so no per-user ownership, budgets or approval roles |
| Own user store and login | A second identity system beside Keycloak |

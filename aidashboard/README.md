# AI agents dashboard

Where the people of a workspace make, publish, try and watch their AI agents. Plain HTML, CSS and JavaScript
modules: no framework, no build step, nothing loaded from another address.

Address: `http://agent.platform.localhost/dashboard/`, served by the agent service itself (`api/app.py`). It needs
the platform stack with Keycloak and Valkey, `platform-core` and `platform-admin-bff` (`aiagentlocalrun.md`, step 7).

## What it does, and the API behind it

All paths are under `/api/v1`, reached as `/bff/agent/...`.

| Page | Who | Routes |
|---|---|---|
| Agents: make, copy, rename, archive | administrator | `/admin/agents`, `.../clone`, `.../archive` |
| One agent: draft, check, publish, go back to a version, name one | administrator | `/admin/catalogue`, `/admin/agents/validate`, `/admin/agents/{slug}`, `.../publish`, `.../versions`, `.../aliases/{alias}` |
| Conversations: the answer as it is written, sources, stop, end | everybody | `/agents`, `/conversations`, `.../messages`, `.../events`, `.../close`, `/runs/{id}/cancel` |
| Approvals, and their history | everybody; history: administrator | `/approvals`, `.../decision`, `/admin/approvals` |
| Your memory | everybody | `/memory`, `/memory/facts/{id}`, `/memory/episodes/{id}` |
| Runs, costs and limits, knowledge, model keys, people, audit | administrator | `/admin/runs`, `/admin/costs`, `/admin/budgets`, `/admin/knowledge-sources`, `/admin/model-credentials`, `/admin/users/{id}/memory`, `/admin/audit` |

The workspaces of a person and the names of its people come from `platform-core` (`/bff/api/v1/me/tenants`,
`/bff/api/v1/memberships`).

## Rules

- **The workspace is in the address** (`#/t/<workspace>/...`) and nowhere else: two tabs can hold two workspaces.
- **A client belongs to one workspace** (`js/api.js`). Leaving a workspace aborts its requests, and a page draws
  into its own element, so an answer for one workspace can never appear in another. Do not add a "current
  workspace" that a request reads when it is sent.
- **The service decides.** What the menu hides is a convenience: every refusal comes from the API.
- **Text goes in as text.** No `innerHTML`, no inline script or style. The page's Content-Security-Policy refuses
  them and `tests/unit/test_dashboard.py` fails for them.
- **Money is a string** and is never calculated with.
- A new call must be in `docs/api/openapi.json`: the same test compares them.

## Tests

```powershell
uv run pytest tests/unit/test_dashboard.py    # served, no markup from text, routes in the contract, scripts parse, logic
uv run tasks.py dashboard-check               # live, about 15 seconds: every flow, two people, two workspaces
```

## Not possible yet, because the API has no route for it

- Trying a draft before it is published. Copy the agent and publish the copy to try a change without anybody noticing.
- Bringing an archived agent back.
- Adding documents to the knowledge base (`uv run tasks.py knowledge-ingest`).

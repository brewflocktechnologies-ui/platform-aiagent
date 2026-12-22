# ADR-0020: Agent registry

Status: Accepted (PRODUCTOPS-52)

## Context

The service ran one agent: `agents/support.yaml`, loaded at start and used for every tenant. A tenant
could not have a second agent, or a specialised copy of the first, without a release. The API is to
come first; a dashboard that manages agents is built on it later.

## Decision

| Question | Decision |
|---|---|
| Who owns an agent | The tenant. Three tables in schema `agent` (`platform-db` V70 to V73), forced row-level security like every other table |
| The agent of the release | Stays a file and is not a row. A conversation with no agent is answered by it, so everything from before the registry works unchanged. Its name (`support`) is reserved; it is cloned, never changed |
| What a tenant writes | A `Definition` (`spec.py`): instructions, tools, limits, model profile, routing, retrieval, memory, link hosts. The registry gives name and version |
| Editing | The draft is one column of `agent.agent`. It is kept only in the shape of a definition. An edit may carry `unchanged_since`, and is refused when somebody saved in between |
| Publishing | The draft is checked and frozen as the next row of `agent.agent_version`. The service has SELECT and INSERT on that table and nothing else, so a version cannot change after it was published |
| Which version answers | The alias `production` (`agent.agent_alias`). Publishing moves it. Moving it back to an earlier version undoes a publication; nothing is deleted |
| What a run uses | The version `production` pointed at when the run was queued, stored in `agent.run.agent_version_id`. Every attempt, and the continuation after an approval, uses that version (`runtime/specs.py`) |
| A conversation | Belongs to one agent from its first message (`agent.conversation.agent_id`). A later message is answered by the version in production then |
| What a definition may contain | Only what the release offers (`runtime/validate.py`): tools of the registry, model profiles of `agents/models.yaml` whose models have a price, limits at or below the platform's ceilings (`AGENT_MAX_RUN_COST` for the cost of a run). A tenant cannot add a tool, an MCP server, a model or a price |
| Specialising | `POST /admin/agents/{slug}/clone` makes a new agent whose draft is what the source answers with now, and records the source in `parent_agent_id` |
| Removing | An agent is archived, never deleted: runs and conversations point at it. An archived agent starts no new conversation; those under way go on |
| Rights | `agent.use` lists agents and starts conversations. Everything else is under `/admin/agents` and needs `agent.admin` |
| Second instance | Nothing shared in memory. A version is immutable, so each instance loads it once and may keep it |
| Audit | `agent.created`, `agent.published`, `agent.alias_moved`, `agent.archived`: slug, version and a prefix of the hash, never the instructions |

## Consequences

- Memory (facts and episodes) and budgets stay per person and per tenant, shared by all of a tenant's
  agents. Per-agent memory or budgets would be a further decision.
- Closing an idle conversation, and whether it is remembered, follow the conversation's own agent.
- The model router now holds every profile of `agents/models.yaml`, not only those the shipped agent names.
- Not in this step: prompts as separate versioned parts, per-agent model settings such as temperature,
  per-tenant provider keys, per-agent MCP servers, evaluation gates before publishing. Each needs its own
  decision; the registry is what they attach to.

# What is the AI agent made of, and how does it answer? {#aiagent}

The model is the smallest part. It chooses words and tool calls; everything that must be true is enforced around it, in code and in the database.

- The brain is one model call at a time, routed, priced and metered before it runs.
- The hands are a tool registry: a tool that reads runs freely, a tool that writes waits for a person.
- The memory, the knowledge and the tenant all come from the database, never from the model.
- The rules are checks in code, not sentences in a prompt.

@answer scope="platform-aiagent at commit c052e01 · local only · nothing has run on a server"
@meta locale=en repo_url=https://github.com/brewflocktechnologies-ui/platform-aiagent.git repo_revision=c052e01b674ddb06af4f49c479fdc9389a675ee8

@source spec title="The agent's own definition" path=agents/support.yaml lines=1:14
@source graph title="The eight graph nodes" path=src/agent_platform/runtime/graph.py lines=403:429
@source router title="Every attempt is metered" path=src/agent_platform/models/router.py lines=92:158
@source tenancy title="The database decides the tenant" path=src/agent_platform/persistence/db.py lines=57:69
@source prices title="Prices per model" path=agents/prices.yaml lines=1:9
@source mcpcfg title="MCP servers and tool hashes" path=agents/mcp.yaml lines=1:13
@source golden title="The golden dataset" path=evals/golden.yaml lines=1:20
@source queue title="A message is queued, not answered" path=src/agent_platform/api/routes.py lines=121:142

## What is the agent made of? {#anatomy span=12}

@diagram architecture id=agent-parts source=anatomy.architecture.json title="The parts of the agent"

Only the brain is uncertain. Each of the other parts either happens or fails, and says which.

@facts id=part-kinds
| Thinks | one call to a provider, priced before it runs |
| Remembers, Rules | rows and functions in PostgreSQL |
| Acts | Python functions with a declared argument shape |
| Knows | a separate appliance, searched per tenant |

## How does a question become an answer? {#golden-path span=12}

@diagram architecture id=answer-path source=golden-path.architecture.json title="The golden path, browser to provider and back"

@steps id=golden-steps
| ask | Support agent | Signs in on the console's own host and types a question. | answer-path | person |
| session | platform-bff | Exchanges the password for a token, keeps it, returns a session cookie. | answer-path | bff |
| queue | Agent API | Commits a run row and answers 202 with a run id. It answers nothing else. | answer-path | api |
| claim | Run executor | Claims the run with a lease and an epoch, so one instance owns it. | answer-path | runs |
| think | Agent graph | Runs its nodes, checkpointing each step, pausing if a write needs a yes. | answer-path | graph |
| call | Model router | Holds budget, calls the gateway, settles the real cost after the answer. | answer-path | router |
| stream | Console | Reads stored events, so the words appear as they are written. | answer-path | console |

## What is configured, and where? {#configuration}

| What | Where | Changing it means |
| --- | --- | --- |
| Who the agent is, and which tools it may use | `agents/support.yaml` | A new version; the file's hash is recorded on every run |
| The price of every model | `agents/prices.yaml` | A model with no price here is never called |
| Which MCP servers and tools are allowed | `agents/mcp.yaml` | A tool whose hash changed is dropped until someone reads it |
| Behaviours worth keeping | `evals/golden.yaml` | 29 cases, graded by code, never by a model |
| Budgets, rate limits, how many runs at once | the environment | No environment value lives in code or committed config |
| Tables, roles and grants | `platform-db`, schema `agent` | Another repository; this one writes no SQL schema |

## What is enforced, not asked for? {#guardrails}

| Rule | How it is enforced |
| --- | --- |
| A person sees only their tenant | Forced row-level security on `app.tenant_id`; `agent.enter_tenant` decides membership {good:Database} |
| The token never picks the tenant | `X-Tenant-ID` is treated as a request and checked against membership {good:Database} |
| A write happens once, after a yes | The approval, the write and its record share one transaction {good:Code} |
| A costly call cannot slip through | Budget held before the attempt, settled after it {good:Code} |
| Tool output cannot give orders | Passages and memory reach the model fenced as data; secrets are removed {good:Code} |
| An MCP tool cannot change under us | Each tool is pinned by the hash of its name, description and schema {good:Code} |

@callout id=limits level=warning title="What this page does not claim"
| Nothing here has run on a server. Every figure and behaviour was verified on a developer's machine. |
| Two business tools, `ticket.create` and `handoff.escalate`, are not built; they write to another service. |
| The gateway keeps no spend log, so cost is reconciled against Langfuse rather than against the proxy. |

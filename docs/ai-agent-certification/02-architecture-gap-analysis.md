# 02. Architecture gap analysis

Assessment of the generic agent platform against the 12 certification gates. Sources: `certification/controls.yaml` and the analysts' documents 08 to 11 and `findings/`. No test or live check was run for this document.

Labels: **VERIFIED IN CODE**, **VERIFIED BY TEST** (a test or recorded run asserts it; not run here), **CONFIGURED BUT NOT VERIFIED**, **MISSING**, **UNKNOWN / NOT ACCESSIBLE**. Paths without a prefix are under `src/agent_platform/`.

## Summary

Scope `platform` only (282 of 300 controls; the 18 `agent` controls are proven per agent). Counted by loading `controls.yaml` and grouping by gate on the `implemented` field (absent means `yes`). Controls with `not_applicable` are counted apart. "Yes, no evidence" is a subset of "yes": built according to the assessment, but no evidence reference is defined, so a run reports `NOT_TESTED`.

| Gate | Name | Total | Yes | Partial | No | N/A | Yes, no evidence |
|---|---|---|---|---|---|---|---|
| 01 | Agent purpose and autonomy | 11 | 8 | 0 | 3 | 0 | 2 |
| 02 | LangGraph architecture | 21 | 13 | 1 | 7 | 0 | 1 |
| 03 | AI quality and evaluation | 23 | 17 | 1 | 4 | 1 | 0 |
| 04 | Tool and integration reliability | 16 | 8 | 7 | 1 | 0 | 0 |
| 05 | Memory and persistence | 11 | 9 | 0 | 2 | 0 | 1 |
| 06 | Security and safety | 36 | 28 | 4 | 3 | 1 | 12 |
| 07 | Identity and multi-tenancy | 21 | 18 | 0 | 3 | 0 | 0 |
| 08 | Reliability and recovery | 29 | 26 | 0 | 2 | 1 | 12 |
| 09 | Scalability and performance | 40 | 30 | 2 | 8 | 0 | 15 |
| 10 | Observability and auditability | 27 | 22 | 2 | 3 | 0 | 6 |
| 11 | Deployment and release engineering | 27 | 24 | 0 | 3 | 0 | 11 |
| 12 | Governance and lifecycle | 20 | 15 | 0 | 5 | 0 | 3 |
| **All** | | **282** | **218** | **17** | **44** | **3** | **63** |

"Yes" does not mean passed. A control passes only when its evidence ran and passed in that run.

## Gate 01: Agent purpose and autonomy

**Exists.** Manifests (`certification/platform.yaml`, `certification/agents/`), agent definitions (`agents/support.yaml`, `agents/examples/billing.yaml`), ceilings on definitions (`runtime/validate.py`). Model and tool call counts bound a run (VERIFIED BY TEST).

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G01-05 (high) | No handoff or escalate tool. Staff approval is the only route to a human | MISSING | Build the handoff tool of ADR-0011 |
| G01-07 (critical) | `executing_ms` is recorded, never enforced. Worst case about 36 min shipped, about 2 h at the ceiling | MISSING | Wall-time limit around graph execution and at node entry |
| G01-10 (critical) | No stop for a tenant, an agent or all runs | MISSING | Stop flag at node entry and before tool writes, admin cancel |

## Gate 02: LangGraph architecture

**Exists.** One explicit graph (`runtime/graph.py`), run lifecycle (`runtime/lifecycle.py`), claim-proving checkpoints (`persistence/checkpoints.py`), recovery after a kill at every node (VERIFIED BY TEST).

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G02-06 (high) | `recursion_limit` not set; state counters bound the loops | VERIFIED IN CODE | Set it just above the longest legal path |
| G02-07 (medium) | No node `RetryPolicy` | MISSING | Decide and record; add to read-only nodes if wanted |
| G02-08 (high) | No node timeout; writing tools have no application timeout | MISSING | Time-limit writing tools; add a run deadline |
| G02-09 (high, partial) | A database error while streaming is caught as a model error and can fail the run for good | VERIFIED IN CODE, no test | Re-raise `LeaseLost` and `Unavailable` in the router |
| G02-14 (high) | Built-in agent, prompts and graph code are not pinned; no old-checkpoint resume test | MISSING | Record graph and state version on the run |
| G02-15 (high) | No migration of in-flight checkpoints; runs may fail on rollback | MISSING | Drain or fail cleanly on a version mismatch |
| G02-17 (high) | No provider capability registry. A Claude profile with sampling passes publication and then fails every run | MISSING | Capability map in `agents/models.yaml`, checked in `runtime/validate.py` |
| G02-21 (medium) | The `Knowledge` port has no `capabilities()` or `health()` | MISSING | Add both (document 10, section 5) |

## Gate 03: AI quality and evaluation

**Exists.** Code graders (`evaluation.py`), golden cases (`evals/golden.yaml`), accepted baseline (`evals/baseline.json`), regression gate (`tasks.py eval-gate`), advisory judge (`models/judge.py`), retrieval evaluation (`evals/knowledge/`, `tasks.py knowledge-eval`). G03-22 (reranking) is not applicable: no reranker.

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G03-08 (high) | No grader reads tool arguments | MISSING | `expect.args` per tool |
| G03-10 (high) | No escalation tool and no grader | MISSING | Not applicable with owner sign-off, or build tool and cases |
| G03-13 (high) | No agreement of the judge with human labels, no variance; the judge is the default answering model | MISSING | Label a sample, use another judge model, repeat runs |
| G03-15 (high) | Validation checks profile, price and single provider only, not tools, output shape, sampling, context size | MISSING | Check definition needs against the capability map |

## Gate 04: Tool and integration reliability

**Exists.** Tool registry and approvals (`tools/registry.py`, `runtime/graph.py`), pinned MCP tools (`mcp_adapter/`, `agents/mcp.yaml`), bounded model retries, fallback and breaker (`models/router.py`), reading-tool timeout, message rate limit (VERIFIED BY TEST).

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G04-06 (high, partial) | The agent holds the model gateway's master key | VERIFIED IN CODE | Scoped virtual key; separate credential for model registration |
| G04-07 (high, partial) | Writing tools unbounded; no service-set `statement_timeout`; no run wall clock | VERIFIED IN CODE | Bound writing tools and SQL; test a slow model and knowledge base |
| G04-08 (medium, partial) | No jitter; tools, knowledge and MCP calls are not retried | VERIFIED IN CODE | Random jitter in the router sleep |
| G04-09 (medium, partial) | Breaker for models only, per process | VERIFIED IN CODE | Breaker for knowledge and MCP, or accept timeouts |
| G04-10 (high, partial) | Only message posts are limited; event streams, lists, unauthenticated requests are not | VERIFIED IN CODE | Cap streams per person; limit other routes at the gateway |
| G04-12 (high) | No reconciliation of external side effects. No tool has one today; provider keys are reconciled by hand | MISSING | Make it a condition of any external write tool |

## Gate 05: Memory and persistence

**Exists.** Run-scoped checkpoints under forced row-level security, memory scoped by tenant and person (`persistence/memory.py`), erasure of memory with audit (VERIFIED BY TEST). G05-11 (backup and restore) needs a server.

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G05-08 (high) | Only memory and idempotency keys expire. Checkpoints, runs, events, messages are kept for ever | MISSING | Retention job |
| G05-09 (high) | No route deletes a conversation; checkpoints have no cascade | MISSING | Delete-conversation and delete-user routes that remove checkpoint threads |

## Gate 06: Security and safety

**Exists.** Fenced untrusted text (`runtime/prompts.py`), output filter and secret patterns (`safety.py`), approvals bound by hash, per-run, per-user and per-tenant budgets (`persistence/ledger.py`), tenant keys held by the gateway only (`models/vault.py`). Threat model: `docs/security/THREAT_MODEL.md`. G06-31 (inter-agent communication) is not applicable. Twelve controls are built but have no evidence; most need a server (document 07).

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G06-03 (critical) | No platform-wide or monthly spending ceiling | MISSING | Platform balance scope (ADR-0013); until then a limit at the provider |
| G06-04 (critical) | Embedding calls of RAGFlow and judge calls are neither metered nor limited | MISSING | Limit ingestion; budget on RAGFlow's own gateway key |
| G06-07 (critical) | Start without `compose.byok.yaml` and tenant keys are ignored: the platform key is used silently | VERIFIED IN CODE | Always read the tenant's providers; fail the run when a key is recorded and the router is not keyed |
| G06-23 (critical, partial) | Approval matched by call id without comparing the tool; a reading tool does not consume it | VERIFIED IN CODE | Compare tool names; refuse a repeated call id |
| G06-27 (critical, partial) | A secret typed in an earlier turn reaches the model provider unmasked (`runtime/graph.py`, `precheck`). Trace content is not redacted | VERIFIED IN CODE, not reproduced | Mask every `HumanMessage`; two-turn test; redact or forbid trace content |

## Gate 07: Identity and multi-tenancy

**Exists.** Token check (`api/auth.py`), membership decided by `agent.enter_tenant`, forced row-level security (`persistence/db.py`), datasets taken from `agent.knowledge_source` (VERIFIED BY TEST). No unauthorized cross-tenant path was found by reading (document 08); that is not a proof.

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G07-05 (medium) | No metadata filter on retrieval | MISSING | Not applicable until needed; declare through `capabilities()` |
| G07-07 (high) | Audience is bound by the agent only: any caller of the shipped agent reads staff documents | MISSING | Intersect with the caller's audiences before any customer-facing caller |
| G07-08 (high) | No per-document permission | MISSING | Record as a product limit, or a document table in `platform-db` |

## Gate 08: Reliability and recovery

**Exists.** Leases, heartbeat and sweep, poison-run limit, idempotent writes, degraded answers when knowledge is away (VERIFIED BY TEST). G08-06 (queue) is not applicable. G08-05 (critical, checkpointer outage) is built but has no evidence. Backup, failover and disaster controls need a server.

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G08-14 (high) | A failed run ends with a reason code; nobody is told | MISSING | Handoff tool and a staff queue of failed runs |
| G08-29 (high) | The router retries after 0.2 to 10 s and ignores the provider's retry delay (27 to 43 s measured 2026-12-22) | VERIFIED IN CODE | Wait within the run's limit, or end with a reason the person can act on |

## Gate 09: Scalability and performance

**Exists.** Cap of 8 runs per instance and 20 per tenant, histograms for request, run and model time (`observability/metrics.py`), `tasks.py load`, `five-users`, `failover`. No latency or throughput target exists. Scale and capacity controls need a server.

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G09-04, 07, 08, 09 (medium) | Time to first token, tool, retrieval and database latency are not measured | MISSING | Histograms, pool gauges, retrieval event |
| G09-15 (high) | No limit per provider or model; backoff holds a run slot | MISSING | Per-provider semaphore |
| G09-17 (high) | Each open event stream queries the pool of 10 every second; streams unlimited | MISSING (the problem is VERIFIED IN CODE) | Poll less when the listener is healthy; cap streams |
| G09-22 (high, partial) | Shutdown cancels runs at once; the model call is repeated and the first charged in full | VERIFIED IN CODE | Stop claiming on SIGTERM and drain |
| G09-23 (high) | One tenant (cap 20) can take all 8 slots | MISSING | Per-tenant cap below the slots, or round-robin claim |
| G09-42 (high) | The provider key is a free-tier key of 15 requests a minute per model; 9 of 51 runs failed with five users without pacing | VERIFIED BY TEST (live run 2026-12-22) | A paid account or a second provider in the chain |

## Gate 10: Observability and auditability

**Exists.** Run events, JSON logs with request id (`observability/logging.py`), traces (`observability/tracing.py`), nine metric families, audit table that the service cannot change (`persistence/audit.py`). Dashboard and alerts in `platform-infra`: CONFIGURED BUT NOT VERIFIED.

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G10-10 (medium) | No graph or state version on run, trace or checkpoint | MISSING | Add to `run.versions` |
| G10-13 (medium) | No node spans | MISSING | Open a span at node entry |
| G10-16 (medium) | Retrieval is a generic tool span | MISSING | Span with top_k, hits, duration |
| G10-25 (high, partial) | No log redaction processor; trace content unfiltered when on | VERIFIED IN CODE | Redaction processor; apply `SECRETS` to traces |

## Gate 11: Deployment and release engineering

**Exists.** `Dockerfile`, `compose.yaml`, `compose.stage.yaml` (never run on a server), `uv.lock`, `.github/workflows/ci.yml`, `docs/operations/`. Some controls marked built are probes that would fail by reading today: `trivy-action@master` follows a branch, one image in `compose.yaml` has no tag, and CI has no gitleaks step (VERIFIED IN CODE).

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G11-09 (medium) | No graph or build revision on a run | MISSING | Record graph hash and image revision |
| G11-18 (critical) | Agent and RAGFlow both hold the gateway master key | VERIFIED IN CODE | Embed-only key for RAGFlow; admin key used by `models/vault.py` only |
| G11-26 (high) | A change of knowledge adapter does not trigger the regression gate | VERIFIED IN CODE | Add the files to `WATCHED`; record the provider in results |

## Gate 12: Governance and lifecycle

**Exists.** Certification engine and catalogue (`certification/`, this folder), agent registry with immutable versions (`persistence/agents.py`), release-wide provider list. Owners are empty in all three manifests, so G12-20 and G12-21 fail (VERIFIED IN CODE).

| Control | Gap | Label | Remediation |
|---|---|---|---|
| G12-07 (medium) | No scheduled regression run | MISSING | Cron trigger in CI |
| G12-09 (critical) | Conversations under way keep running; the shipped agent cannot be disabled | MISSING | Disabled state checked at run start and before tools |
| G12-13 (medium) | No per-tenant provider allowlist | MISSING | Check at publication |
| G12-15 (high) | No document deletion or tenant offboarding for knowledge | MISSING | `delete_document` and an offboarding command |
| G12-16 (medium) | Re-ingesting adds a second copy; the old one is still retrieved | MISSING | Replace by name |

## Prioritised remediation

Critical first.

| Order | Action | Controls |
|---|---|---|
| 1 | Mask secrets in every earlier turn and in trace content | G06-27, G10-25 |
| 2 | Kill switch: tenant, agent and platform stop, admin cancel | G01-10, G12-09 |
| 3 | Fail closed when a tenant key is recorded and the router is not keyed | G06-07 |
| 4 | Bind an approval to its tool; refuse repeated call ids | G06-23 |
| 5 | Narrow the gateway keys of the agent and RAGFlow | G11-18, G04-06 |
| 6 | Run wall-time limit and writing-tool timeouts | G01-07, G02-08, G04-07 |
| 7 | Platform-wide ceiling; meter or limit embedding and judge calls | G06-03, G06-04 |
| 8 | Add evidence to critical controls that have none | G08-05, G11-21 |

Then high.

| Order | Action | Controls |
|---|---|---|
| 9 | Honour the retry delay; paid provider account; per-provider limit | G08-29, G09-42, G09-15 |
| 10 | Fix the database error misread as a model error | G02-09 |
| 11 | Fairness between tenants, stream cap, rate limits | G09-23, G09-17, G04-10 |
| 12 | Drain on shutdown | G09-22 |
| 13 | Capability registry | G02-17, G03-15 |
| 14 | Graph version, recursion limit, checkpoint compatibility | G02-06, G02-14, G02-15 |
| 15 | Retention and deletion, including documents | G05-08, G05-09, G12-15 |
| 16 | Audience by caller; document permission or a recorded limit | G07-07, G07-08 |
| 17 | Human handoff and escalation | G01-05, G08-14, G03-10 |
| 18 | Evaluation: arguments, judge reliability, watched knowledge files | G03-08, G03-13, G11-26 |
| 19 | Side-effect reconciliation before any external write tool | G04-12 |

Medium: G02-07, G02-21, G04-08, G04-09, G07-05, G09-04, G09-07, G09-08, G09-09, G10-10, G10-13, G10-16, G11-09, G12-07, G12-13, G12-16.

High controls with no evidence that a local run could prove (G10-21, G11-07) also need evidence.

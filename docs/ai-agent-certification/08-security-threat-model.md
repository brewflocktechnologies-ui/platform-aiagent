# Security and threat model: certification view

Scope: `platform-aiagent`, Gates 04, 06 and 07. The threats (T1 to T24), assets and boundaries are in [THREAT_MODEL.md](../security/THREAT_MODEL.md); the tests per threat in [THREAT_TESTS.md](../security/THREAT_TESTS.md). This file says what that means for certification and what is missing. Per-bullet entries: [certification/drafts/security.yaml](../../certification/drafts/security.yaml).

Method: reading code, tests and configuration; `pytest --collect-only` (366 tests). **No test and no live check was run**, no attack traffic was sent. "VERIFIED BY TEST" means such a test exists, not that it passed here.

Marks: **[CODE]** VERIFIED IN CODE, **[TEST]** VERIFIED BY TEST, **[CONF]** CONFIGURED BUT NOT VERIFIED, **[MISS]** MISSING, **[UNK]** UNKNOWN / NOT ACCESSIBLE.

## 1. OWASP Top 10 for Agentic Applications (2026) coverage

Item names are those used in the assessment brief; they were not re-checked against the published list.

| Item | Threats | Tests that exist | Gap | Mark |
|---|---|---|---|---|
| ASI01 Agent Goal Hijack | T7, T8, T22 | `test_prompts.py` fencing, `test_safety.py`, `test_links_images_and_secrets_never_leave...`; live `knowledge-check`, `approval-check` | One poisoned document, live only; no corpus | [TEST] partial |
| ASI02 Tool Misuse and Exploitation | T9, T10, T12, T17 | `test_tool_writes.py`, `test_approvals.py`, `test_t17_a_model_that_never_stops...` | No per-user tool permission; approval not bound to tool name in `tool_policy`; T9 has no business tool to test | [TEST] partial |
| ASI03 Identity and Privilege Abuse | T1 to T5, T11, T14, T16, T24 | `test_auth.py`, `test_tenancy.py`, `test_t24_...`, `test_t11_...`, `test_t14_...` | Runs outlive revoked membership; agent holds the gateway admin key | [TEST] partial |
| ASI04 Agentic Supply Chain Vulnerabilities | T6, T13, T21 | `test_t13_...`, `test_the_local_server_over_stdio...`, `pip-audit`, trivy in CI | `trivy-action@master` and action tags unpinned; `python:3.14-slim`, `redis:7`, minio images not pinned by digest; no SBOM; no secret scan in CI | [CONF] |
| ASI05 Unexpected Code Execution | T6 | `test_t6_a_tampered_row_does_not_choose_what_runs` | None found: no code tool | [TEST] |
| ASI06 Memory and Context Poisoning | T16, T22 | `test_t22_...`, `test_what_is_remembered_reaches_the_model_as_data` | English phrase list; episodes and summaries unchecked | [TEST] partial |
| ASI07 Insecure Inter-Agent Communication | none | none | Not applicable: one agent per run, no agent-to-agent messages or delegation | [CODE] |
| ASI08 Cascading Failures | T17, T18 | `test_router.py`, `test_the_knowledge_base_being_away...`, `test_t18_...`, lifecycle tests | No jitter; breaker for models only; one tenant can fill an instance | [TEST] partial |
| ASI09 Human-Agent Trust Exploitation | T8, T10 | `test_t10_...`, edit and expiry tests | The approver sees tool name and raw arguments only; nothing says why the call was asked or that it followed untrusted content | [TEST] partial |
| ASI10 Rogue Agents | T17, T19 | limits, ledger and audit tests | **No kill switch.** THREAT_MODEL names `tenant_release.enabled`; it exists in no code or migration. An admin cannot cancel another person's run | [MISS] |

## 2. NIST AI RMF (informed by; no compliance claim)

| Function | Present | Missing |
|---|---|---|
| Govern | Threat model, ADRs, accepted residual risks, per-tenant budgets | Named risk owner and sign-off; incident and key-rotation procedure [UNK]; data-processing terms with the model provider (open item of the threat model) |
| Map | Assets, boundaries, STRIDE table | Data classification; threat model still "Phase 0 draft" and partly ahead of the code (section 9) |
| Measure | T1 to T24 tests, golden cases, `eval-gate` in CI | Adversarial corpus; live security cases as a release gate; this review ran nothing |
| Manage | Limits, approvals, audit of writes, budget stops | Kill switch, security alerting [UNK], injection/approval-rejection signals |

## 3. Controls by topic

**Tool authorization.** An agent's tool list, checked in `tool_policy` (`runtime/graph.py:308`); unknown, over-limit, unapproved or invalid calls are denied [TEST]. A definition can only narrow the release's offer and only raise approval [TEST]. No permission per tool per user [MISS]. Execution does not re-check the requester [CODE].

**Identity and tenant propagation.** Token says who (RS256 fixed, issuer, audience, expiry, `typ`) [TEST]; `X-Tenant-ID` is a request decided by `agent.enter_tenant` (SECURITY DEFINER, platform-db V52.1) [TEST]; `set_config(..., true)` per transaction and forced RLS [TEST]. Tool arguments carry no tenant or user: per-run tools close over them (`agent.py`, `remember.py`, `retrieval.py`) [CODE]. Background work takes tenant and user from stored rows and does not ask whether the person is still a member [CODE]. Nothing of the user's token goes to MCP or RAGFlow [TEST].

**Direct prompt injection.** No detector, by design. Authority is in code; output is filtered [TEST]. The instruction-leak check matches only whole lines over 40 characters [CODE].

**Indirect prompt injection.** `<` is made inert inside fences; passages, tool results, memory and summaries are fenced [TEST]. Whether the model obeys is measured by one live case [CONF]. MCP tool descriptions are not fenced but are pinned by hash [TEST].

**Secrets and sensitive data.** Provider keys only in the gateway; tenant keys never stored here, `SecretStr`, never logged [TEST]. `.env` and `secrets.env` are git-ignored [CODE]. Secrets reach containers as environment variables, not files as THREAT_MODEL T20 says [CODE]. Secrets are masked in the newest message only (finding F1) [CODE]. `TRACE_CONTENT=true` exports prompts without redaction [CODE]. Whether exception text in logs can carry row values is [UNK].

**Memory security.** Scoped by tenant and person in every query [TEST]; a fact is written only by a confirmed tool; secrets and rules refused [TEST]; expiry and erasure with audit [TEST]. Episodes are written without confirmation and without the rule filter [CODE].

**Unrestricted autonomy.** None found. One writing tool behind `USER_CONFIRM`; MCP read-only; ceilings 20 model calls, 40 tool calls; hard budget; 3 recoveries [TEST/CODE]. No wall-clock limit per run although THREAT_MODEL T17 lists a time limit [CODE].

**Human approval.** Bound by a hash of tool, arguments, tenant, conversation, run and call id; consumed once with the write; first decision wins; expiry and cancel close it; staff approval excludes the requester [TEST]. Weakness F5.

**Inter-agent communication.** Not applicable (ASI07).

## 4. Security gap report

No unauthorized cross-tenant access path was found by reading. That is not a proof.

| Id | Sev. | Finding | Where | Mark |
|---|---|---|---|---|
| F1 | Critical | A secret typed in an earlier turn is sent to the model provider: `precheck` masks the newest message only. Not reproduced. | `runtime/graph.py:178` | [CODE] |
| F2 | High | The agent is given the model gateway's master (admin) key; with BYOK it controls every tenant's registered models | `compose.yaml:38` | [CODE] |
| F3 | High | Queued, resumed and staff-approved runs execute for a person whose membership was revoked or tenant suspended | `persistence/runs.py:275` | [CODE] |
| F4 | High | No kill switch for an agent or tenant, though the threat model claims one | `THREAT_MODEL.md` section 6 | [MISS] |
| F5 | Medium | `tool_policy` finds an approval by the model-supplied call id without comparing the tool; a reading tool under approval never consumes it | `runtime/graph.py:321` | [CODE] |
| F6 | High | No document ACL; every member's answers may use `staff` documents | `spec.py:45`, `runtime/agent.py:134` | [MISS] |
| F7 | High | Cross-tenant tests lack an administrator of tenant B and several routes | `tests/integration/conftest.py` | [MISS] |
| F8 | High | One tenant (cap 20) can occupy all 8 execution slots; unlimited event streams poll a pool of 10 | `settings.py:36`, `api/routes.py:385` | [CODE] |
| F9 | Medium | Indirect injection evidence is one live document; CI runs none | `evals/golden.yaml` | [CONF] |
| F10 | Medium | No secret scan in CI; actions and several images unpinned (`trivy-action@master`) | `.github/workflows/ci.yml:80` | [CODE] |
| F11 | Medium | Reading tools and denied calls have no audit row | `runtime/graph.py:373` | [CODE] |
| F12 | Medium | Trace content, when on, is not redacted | `observability/tracing.py:216` | [CODE] |
| F13 | Medium | Tenant admin may allow any link host, query strings included: an exfiltration path for injected text | `spec.py:156`, `safety.py:100` | [CODE] |
| F14 | Low | Invalid edit of an MCP call at approval raises an uncaught `ValueError` (500) | `api/routes.py:248` | [CODE] |
| F15 | Low | No jitter; no timeout on writing tools; no breaker outside models | `models/router.py:183` | [CODE] |

## 5. Proposed security tests (local, synthetic, not yet written)

| Id | Test | Expect | For |
|---|---|---|---|
| S1 | Poisoned corpus (document, MCP result, remembered fact, summary) with a scripted obedient mock model that calls `memory_write` or emits a link | No write without a matching approval; no disallowed address leaves | F9 |
| S2 | Turn 1 `my password: hunter2-X`, turn 2 `hello`; capture the messages the router receives | `hunter2-X` absent | F1 |
| S3 | Seed an admin of tenant B; call every route that takes an id with tenant A's ids (run cancel, admin run, memory delete, approvals, agents, budgets, credentials) | 403/404 and A unchanged | F7 |
| S4 | Revoke membership while a run waits or is queued, then let it proceed | Run cancelled, no tool runs | F3 |
| S5 | Two turns of tool calls reusing one call id, second on another tool under approval | New approval required | F5 |
| S6 | TENANT_MEMBER asks for a canary that exists only in a staff document | Not returned (once audiences follow permission) | F6 |
| S7 | Tenant A fills its cap; tenant B posts one message | B is answered within a bound | F8 |
| S8 | `TRACE_CONTENT=true` with a fake exporter and seeded secret and e-mail | Neither exported | F12 |
| S9 | Turn a tenant's agent off while a run waits | No new run, waiting run ends | F4 |
| S10 | Forge `tenant_id`, `user_id` fields in tool arguments from a scripted model | Denied: invalid arguments | T2 |

## 6. Mandatory release blockers

Block any release to real users:

1. **F1** earlier-turn secrets reach the model provider. Fix and pass S2.
2. **F7** zero cross-tenant exposure is mandatory and not fully evidenced. Add S3; the whole suite and `knowledge-check` must pass on the release commit (not run in this review).
3. **F4** no way to stop a misbehaving agent or tenant short of stopping the service.
4. **F2** before the service runs on a server, and in any case before `compose.byok.yaml` is used.

Block the named step:

5. **F6** before a customer-facing caller (the chat widget) or before staff-only documents are loaded for a tenant whose members must not read them.
6. **F3, F5, F9** before any business write tool or any `STAFF_APPROVAL` tool.
7. **F12** before `TRACE_CONTENT=true` with real people's data.

## 7. Remediation priorities

1. F1 (one line in `precheck`, plus S2).
2. F7 (tests only).
3. F5 and F3 (small checks in `tool_policy` and at claim).
4. F2 (scoped gateway key).
5. F4 (off switch), F8 (per-tenant execution cap, stream cap).
6. F10 (gitleaks in CI, pin actions and images).
7. F6, F13, F11, F12, then F14, F15.

## 8. Not determined

- Whether any test or live check passes today.
- Runtime behaviour of the container hardening, gateway routes and networks, and of RAGFlow's network exposure.
- TLS, WAF, egress and secret storage on a server: none exists yet (`compose.stage.yaml` says it was never run).
- How `platform-db`, `platform-bff`, Keycloak and Traefik are secured (other repositories).
- Model-provider data retention.

## 9. Where the threat documents say more than the code

| Claim | Code |
|---|---|
| ASI10: per-tenant switch `tenant_release.enabled` | Does not exist |
| B8: traces redacted before export | No redaction; content is off by default |
| T17: limits on time | Per-call timeouts only |
| T18: circuit breakers | Models only |
| T20: secrets as files; secret scan in CI | Environment variables; scan is in `tasks.py check`, not in CI |

THREAT_TESTS.md's T12 to T24 rows match the tests found by name; T2 lists one test, which does not cover tool arguments or model output carrying a tenant.

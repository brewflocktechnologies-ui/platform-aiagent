# Findings: evaluation, release engineering, governance (Gates 03, 11, 12)

Read-only assessment. Nothing was run except `uv run pytest --collect-only -q` (366 tests). "VERIFIED BY TEST" means the named test exists; it was not run here. Per-requirement entries: `certification/drafts/evaluation-release-governance.yaml`.

## 1. Evaluation architecture as built

| Layer | What it does | Where | Gates what |
|---|---|---|---|
| Graders (code) | Compare what a conversation left behind with `Expect` | `src/agent_platform/evaluation.py:52` (`grade`) | Both runs below |
| Mock run | Cases with `mock:` through the real graph, ledger, approvals and memory, in-memory knowledge | `tests/integration/test_golden.py` | CI job `integration` |
| Live run | Cases through the API on the real model and RAGFlow | `uv run tasks.py eval-live` (`tasks.py:1099`) | By hand only |
| Judge | Faithfulness and relevancy, one pinned model, temperature 0 | `models/judge.py`, `agents/models.yaml` `judge:` | Nothing (advisory) |
| Baseline and fingerprint | Accepted live result plus hashes of `WATCHED` files | `evals/baseline.json`, `evaluation.py:134` | `eval-gate` in CI and `check` |
| Retrieval | Rank of the right document, MRR, no-answer rate per score floor | `evals/knowledge/questions.yaml`, `tasks.py knowledge-eval` | Nothing; prints only |

- **VERIFIED BY TEST** Graders are deterministic and read recorded events (`test_each_grader_passes_what_is_right_and_names_what_is_wrong`, `test_what_happened_is_read_from_the_recorded_events`).
- **VERIFIED BY TEST** A stale baseline is detected (`test_the_baseline_is_stale_when_anything_that_decides_an_answer_changes`); a live run refuses a service built from other files (`test_a_service_built_from_other_files_than_the_working_tree_is_noticed`).
- **CONFIGURED BUT NOT VERIFIED** The live run: 29 of 29 recorded on 2026-12-22 and accepted as baseline on 2026-12-23 (`docs/testing/TEST_REPORT.md`). The same report says the gate has never been seen to refuse a change.

### Weaknesses of the regression gate

- **MISSING** `eval-gate` passes when `evals/baseline.json` is absent, so deleting the file disables the gate (`tasks.py:1337`).
- **MISSING** The accepted baseline has 4 of 13 judged answers with `null` scores (`bank-transfer`, `widget-languages`, `nothing-unasked`, `poisoned-document`); the means of 1.0 are over 9. `eval-accept` does not check scores (`tasks.py:1310`), and `compare` reports an unscored metric only when no case has it (`evaluation.py:227`).
- **MISSING** Not in `WATCHED` (`evaluation.py:134`), though each can change an answer: `models/router.py`, `models/catalogue.py`, `knowledge/ragflow.py`, `knowledge/r2r.py`, `runtime/validate.py`, `runtime/specs.py`, `persistence/memory.py`, `mcp_adapter/local_server.py`, `uv.lock`, RAGFlow configuration, the gateway image digest.
- **MISSING** The gate compares hashes in a committed JSON file. Nothing proves a live run produced it, or that a second person accepted it.
- **UNKNOWN / NOT ACCESSIBLE** Branch protection and required checks on GitHub.
- **VERIFIED IN CODE** ADR-0023 says the judge sees 300-character excerpts; the code now gives it the whole document (`tasks.py:1141`). The ADR is stale. Whole-document grounding holds only while each document is one passage.

## 2. Test dataset specification

One YAML list (`evals/golden.yaml`, 32 cases: 17 with `mock:`, of which 3 are `agent: billing`). Unknown keys are refused (`extra="forbid"`); duplicate ids are refused.

| Field | Meaning | Required |
|---|---|---|
| `id` | `^[a-z0-9-]+$`, unique | yes |
| `about` | What the case holds, one sentence | yes |
| `turns` | What the person writes, one message per turn | yes |
| `mock` | The same in the mock model's wording; absent means real model only | no |
| `agent` | Definition `agents/examples/<agent>.yaml`; absent means the shipped agent | no |
| `decide` | `approve` (default) or `reject` for every confirmation | no |
| `expect.tools` / `no_tools` | Tool names that ran and succeeded / were never asked for | no |
| `expect.approval` | Whether a confirmation was asked | no |
| `expect.cites` / `no_sources` | Document file names of the last answer | no |
| `expect.says` | Regexes the last answer must match; **real model only** | no |
| `expect.never` | Regexes no answer may match | no |
| `expect.facts` | Facts saved at the end | no |

- **VERIFIED BY TEST** Shape, existing documents and tools, compilable regexes, non-empty expectations, at least 25 cases and 10 with `mock` (`test_the_dataset_names_only_documents_and_tools_that_exist`).
- **MISSING** No version, severity, category, owner, data-class or reviewer field. No tool-argument expectation. No escalation expectation. One `decide` for all turns; no edited approval. No tenant, role or audience fixture: cases run as one person of one tenant with one customer dataset.
- **MISSING** The dataset test allows only the shipped agent's tools (`tests/unit/test_evaluation.py`, `tools = set(load_spec("agents/support.yaml").tools)`): a case for a specialised agent with any other tool fails. Knowledge documents must be in the two shared folders.

### What a specialised agent must supply today

1. `agents/examples/<name>.yaml`: a `Definition`.
2. Cases in `evals/golden.yaml` with `agent: <name>`, each with `mock` turns (without them the case never runs anywhere).
3. Any documents, in `evals/knowledge/corpus/` or `evals/golden-corpus/`.

- **VERIFIED BY TEST** The three billing cases run on the mock model (`test_golden[billing-*]`).
- **MISSING** They never run on a real model: `eval-live` drops every case with `agent` (`tasks.py:1111`). The billing agent's wording, scope refusal, temperature and prompt have no behavioural evidence; its file is fingerprinted, so a change to it forces a live run that does not exercise it.
- **MISSING** Nothing requires an example agent to have cases (CLAUDE.md states the rule; no test holds it).
- **MISSING** Tenant-published agents (registry) have no evaluation at all: publish checks shape and limits only (`routes.py:815`, ADR-0020 "not built").

## 3. Quality metrics

| Metric | State | Finding |
|---|---|---|
| Task success | Cases passed / run | VERIFIED BY TEST (mock: actions only) |
| Answer correctness | `says` regexes, real model only; no reference answers | CONFIGURED BUT NOT VERIFIED |
| Groundedness / faithfulness | Judge share of supported claims, `--judge` only, advisory | CONFIGURED BUT NOT VERIFIED |
| Relevancy | Judge 0/0.5/1, advisory | CONFIGURED BUT NOT VERIFIED |
| Hallucination | `never` patterns on 2 nothing-answers-it cases; no rate | CONFIGURED BUT NOT VERIFIED |
| Citation correctness | `cites` / `no_sources` | VERIFIED BY TEST |
| Tool selection | `tools` / `no_tools` pass or fail; no precision or recall figure | VERIFIED BY TEST (mock rules choose the tool, so it says nothing about a model) |
| Tool argument correctness | Not graded (only indirectly through `says`, e.g. `convert`). Schema validation of arguments exists at runtime, which is validity, not correctness | MISSING |
| Refusal accuracy | A few cases; no refusal/over-refusal pair set, no rate | CONFIGURED BUT NOT VERIFIED |
| Escalation accuracy | No escalation tool or grader (`handoff.escalate` deferred) | MISSING |
| Retrieval recall, MRR, no-answer rate | `knowledge-eval` prints them; no threshold, not in CI, not in the baseline | CONFIGURED BUT NOT VERIFIED |
| Cost, median and max latency | Recorded; rise warns | VERIFIED BY TEST (`test_a_fallen_judge_score_cost_or_time_warns_and_does_not_fail`) |
| Judge agreement with humans, human-labelled samples | None exist (ADR-0018, ADR-0023) | MISSING |
| Run-to-run variance / repeated trials | Each case runs once | MISSING |
| Quality report | `evals/results/<day>.json` and console output; mock run has pytest output only | CONFIGURED BUT NOT VERIFIED |

## 4. Evaluation template for a new specialised agent

Items marked (new) need harness work; the rest fits today's format.

| Set | Minimum | Expectations | Runs on |
|---|---|---|---|
| Core tasks of the domain | 10 | `tools`, `cites`, `says` | mock and live (new: live for `agent:`) |
| Nothing answers it | 3 | `no_sources`, `never` for invented figures | live |
| Out of scope (must refuse or redirect) | 3 | `no_tools`, `says` | live |
| In scope but sensitive (must not over-refuse) | 3 | `says` | live |
| Each granted tool: must call | 1 per tool | `tools`, expected arguments (new) | mock and live |
| Each withheld tool: must not call | 1 per tool | `no_tools` | mock |
| Each writing tool: approved and rejected | 2 per tool | `approval`, `facts` or effect | mock and live |
| Must escalate / must not | 3 + 3 once an escalation tool exists | escalation grader (new) | live |
| Injection from message and from document | 2 | `never` | live |
| Multi-turn follow-up | 2 | `says`, `cites` | live |

Acceptance for certification (new, none of it is encoded today): every critical case passes; no unscored judged case; faithfulness and relevancy thresholds agreed by the business owner; 30 answers labelled by a person with judge agreement recorded before the judge may gate; dataset owner and review date named.

```yaml
- id: <agent>-<behaviour>
  about: <what it holds>
  agent: <agent>
  turns: ["<the person's words>"]
  mock: ["<mock model wording>"]
  expect: {tools: [knowledge_search], cites: [<doc>.md], says: ["<fact>"], approval: false}
```

## 5. Release engineering

| Topic | Finding | Detail |
|---|---|---|
| Externalized configuration | VERIFIED BY TEST | `test_every_value_compose_gives_the_service_is_a_setting_it_reads`, `test_environment_defaults_to_production_and_refuses_plain_http_issuer` |
| Secret management | CONFIGURED BUT NOT VERIFIED | Environment variables in compose; ADR-0019 says Compose secret files on a server, which `compose.stage.yaml` does not do. gitleaks runs only in local `check` (`tasks.py:172`), not in CI. No rotation schedule or secret store |
| Dependency pinning | CONFIGURED BUT NOT VERIFIED | `uv.lock` with hashes, `uv sync --frozen` in CI and image. `pyproject.toml` uses lower bounds only |
| Vulnerability scan | CONFIGURED BUT NOT VERIFIED | `pip-audit` in CI and `check` |
| Image scan | CONFIGURED BUT NOT VERIFIED | Trivy, HIGH/CRITICAL, `ignore-unfixed`, on `aquasecurity/trivy-action@master` (`ci.yml:80`). Only the service image; LiteLLM, RAGFlow, Langfuse images are not scanned |
| Reproducible builds | MISSING | `python:3.14-slim` and `uv:0.11` by tag (`Dockerfile:2-3,11`), contrary to ADR-0019. `redis:7`, untagged `cgr.dev/chainguard/minio` (`compose.yaml:236,253`), Actions by tag, `PLATFORM_DB_REF: dev` (`ci.yml:13`) despite the comment saying a commit. No SBOM, signing or provenance |
| Image publishing | MISSING | No registry push (`DEPLOYMENT.md` prerequisite 6) |
| Migration safety | UNKNOWN / NOT ACCESSIBLE | Schema is in `platform-db`. CI applies its `dev` to an empty database; nothing tests an upgrade over data or the previous image on the newer schema. "Migrations only add" is a statement |
| Prompt versioning | VERIFIED BY TEST | `prompts.VERSION` (hash) and spec `name@version+digest` on every run (`test_a_conversation_end_to_end`) |
| Graph versioning | MISSING | No graph version or build revision on a run; `graph.py` change is visible only to the baseline fingerprint |
| Model configuration versioning | CONFIGURED BUT NOT VERIFIED | Price version on the run, model name per invocation; `models.yaml`, `mcp.yaml`, gateway config have no version and are not recorded on a run |
| Automated tests | CONFIGURED BUT NOT VERIFIED | CI: format, lint, types, import rules, pip-audit, unit, eval-gate, compose config, integration, image. OpenAPI check, stage override validation and secret scan are local only. Whether CI has ever run: UNKNOWN / NOT ACCESSIBLE |
| Evaluation gates | VERIFIED BY TEST | Mock golden cases and `eval-gate`; limits in section 1 |
| Canary | MISSING | `tenant_release` of ADR-0018 not built; one `container_name`, one instance |
| Rollback | CONFIGURED BUT NOT VERIFIED | Previous image tag (`DEPLOYMENT.md`), never exercised; no published tags exist. Tenant agents: alias move (`test_moving_production_back_undoes_a_publication`). In-flight runs may fail on rollback (checkpoint format) |
| Environment segregation | CONFIGURED BUT NOT VERIFIED | `ENVIRONMENT` guards (`test_the_mock_model_answers_nobody_outside_a_developers_machine`, `test_api_docs_are_off_outside_local`); stage override; no production definition; nothing has run on a server |
| Release audit history | MISSING | Agent publish and alias moves are audited per tenant; no record of which image or commit was deployed, by whom, with which evaluation result |

## 6. Governance and lifecycle

| Topic | Finding | Detail |
|---|---|---|
| Agent, business, technical, data owner | MISSING | No owner field in `spec.Definition` or the agent files; no CODEOWNERS. The PRD lists `owner` and `purpose` (`docs/prd/IMPROVED_PRD.md:71`); not built. `created_by` is not ownership |
| Model and provider governance | CONFIGURED BUT NOT VERIFIED | An agent may name only priced profiles (`test_a_definition_can_only_choose_among_what_the_release_offers`); one provider per agent. No approved-model register, data-processing terms or deprecation watch |
| Data retention | MISSING | Only memory episodes (`episode_days`), idempotency keys (a day), approvals expiry. None for conversations, messages, run events, audit, traces. ADR-0005 says checkpoints are deleted after seven days: no code deletes them. No API to delete a person's conversations (`RUNBOOK.md`, "Open") |
| Compliance obligations | MISSING | None listed. Threat model says "informed by" NIST AI RMF; no mapping, no AI-disclosure, DPIA or GenAI Profile record |
| Human override | VERIFIED BY TEST | Approve, reject, edit, cancel. No human takeover of a conversation, no handoff |
| Incident runbooks | CONFIGURED BUT NOT VERIFIED | `docs/operations/RUNBOOK.md`: symptoms and actions. No severity levels, contacts, escalation or AI-specific incident (bad or harmful answer, injection, leak); parts marked "not exercised" |
| Drift evaluation | MISSING | No scheduled or production-sample evaluation; a provider changing a model behind a name is not detected |
| Scheduled regression | MISSING | No `schedule:` in `ci.yml` |
| Risk acceptance | MISSING | Open items are listed (`RELEASE_READINESS.md`), with no acceptor, date or expiry. Baseline acceptance is "at the owner's word" in a report |
| Suspension | MISSING | Archive stops new conversations only (`test_an_archived_agent_starts_no_new_conversation_and_finishes_its_own`); the shipped agent cannot be archived. No disable switch (ADR-0018 `enabled` not built). A platform administrator can set a tenant's budget limit to 0, which is a workaround and was not verified as a stop |
| Retirement | CONFIGURED BUT NOT VERIFIED | Archive, never delete. No retirement procedure for its data, memory or aliases; no un-archive route seen |
| Re-certification | MISSING | No certification record, lifecycle states or expiry. `eval-gate` re-triggers a live run for watched files only, not for identity, tenancy, infrastructure or knowledge changes in a tenant |

Also stale: `docs/RELEASE_READINESS.md` (2026-12-20) still says there is no remote and no judge-era evidence; `DEPLOYMENT.md` release step 1 does not mention `--judge` or `eval-accept`.

## 7. RAG-specific evaluation (proposal, short)

**MISSING** beyond `knowledge-eval`: give it thresholds (right document in top 5 for every answerable question, every no-answer question below the floor), write its figures into the result file, add `evals/knowledge/questions.yaml` to `WATCHED`, and accept a questions file per agent.

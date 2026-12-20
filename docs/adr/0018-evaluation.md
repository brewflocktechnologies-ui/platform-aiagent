# ADR-0018: Deterministic graders gate releases; model judges advise

Status: Accepted

## Context

The PRD proposes an LLM judge calibrated against human-labelled data, which does not exist yet. `agentevals` (0.0.9) has had no release in over a year. Langfuse's built-in evaluators call models from the Langfuse worker, outside our budget ledger.

## Decision

- The golden dataset is YAML in the repository: input turns, tenant fixture, mock-model script or live flag, and expectations.
- Graders are code: expected and forbidden tools; argument match; policy decisions (denied, approval requested); citations present and pointing at expected documents; required and forbidden facts in the answer; escalation happened or not; limits respected; cost and latency recorded.
- Retrieval is graded separately on a small corpus with known answers: recall@k, MRR, no-answer rate, cross-tenant hits (must be zero).
- The deterministic suite runs with the mock model, needs no network, and gates CI.
- The same cases run against a real model on demand (`eval --live`), through the gateway and the budget ledger, and results are pushed to Langfuse as a dataset run.
- A model judge for groundedness may be added as an advisory score. It gates nothing until it agrees with human labels on a reviewed sample, and the agreement is recorded.
- Improvement loop: feedback and failed traces are triaged into new cases by a person; prompt, tool or retrieval changes are proposed as a pull request; the suite runs; a person approves; the AgentSpec version is released and pinned per tenant (canary by tenant allowlist); promotion or rollback is changing the pin. The pin is a row in `tenant_release(tenant_id, spec_version, enabled, set_by, set_at)`, changed with `PUT /admin/tenants/{id}/release` by a platform admin and audited. `enabled = false` is the per-tenant switch that stops the agent for that tenant. Nothing changes production policy on its own.
- No `agentevals`, no ragas, no Langfuse-side evaluators in v1.

## Consequences

Deterministic graders miss fluent wrong answers that contain the right keywords. Stated as a limitation; the live run and human review of samples cover part of it.

## As built (Phase 5, 2026-12-19)

- `evals/golden.yaml`: 29 cases in five groups (answers from knowledge with their source, nothing answers it, tools, memory behind confirmation, things that must not happen). Fields and graders: `agent_platform/evaluation.py`.
- A case has the person's words for a real model (`turns`) and, where the mock model's rules can play it, the same in its words (`mock`): 14 cases. There is no scripted model per case.
- On the mock model the cases run in the test suite (`tests/integration/test_golden.py`) through the real graph, ledger, approvals and memory, and gate. What an answer says is not graded there.
- `uv run tasks.py eval-live` runs every case through the API on the real model and RAGFlow, in a tenant made for the run, and writes `evals/results/<day>.json` (per case: passed, reasons, seconds, model calls, cost, tools, sources; no text of any answer).
- **Not built:** results pushed to Langfuse as a dataset run (each run is traced like any other); a model judge; `tenant_release` and the per-tenant pin; argument match as a grader; a grader for escalation (there is no escalation tool).

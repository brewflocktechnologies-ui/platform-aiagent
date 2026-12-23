# ADR-0023: The regression gate

Status: Accepted (PRODUCTOPS-52). Builds on ADR-0018, and keeps its rule: code graders gate, a model
judge advises.

## Context

`eval-live` ran the golden dataset on the real model when somebody thought of it, and wrote a file nobody
compared with anything. A change of prompt, model, price or agent definition could lower the quality of
answers without any check noticing. Before a second provider is added (BYOK), a change of model has to
be measurable.

## Decision

| Part | What it is |
|---|---|
| Baseline | `evals/baseline.json`: a result of `eval-live` that a person read and accepted with `uv run tasks.py eval-accept`. A result with a failed case is not accepted. Committed with the change it measures |
| What a result records | Per case as before, plus the judge's scores; the fingerprint of everything that decides an answer; the prompts' version; the judge's model, prompt version and cost. Still no text of any answer |
| Fingerprint | A hash of each watched file (`evaluation.WATCHED`): the shipped agent, the example agents, models, prices, MCP pins, `runtime/prompts.py`, the dataset and its documents |
| The gate in CI | `uv run tasks.py eval-gate`, in the `static` job and in `tasks.py check`. No model and no network: it fails when a watched file is not what the baseline was measured with, and names the files. The live run itself is made by a person, where the provider key and RAGFlow are |
| Comparison | `eval-live` compares its result with the baseline (`evaluation.compare`). A case that fails now is a regression, whether it passed before or is new. A fallen judge score, a cost more than 25 % higher or a median turn more than 50 % slower is a warning |
| Judge | `eval-live --judge`: one pinned model (`judge:` in `agents/models.yaml`; not a profile, so no agent can use it), temperature 0, through the gateway, inside the service's container (`models/judge.py`). Two metrics on answers that cite a document: faithfulness (claims of the answer supported by the passages it was given, as a share) and relevancy (0, 0.5 or 1). A reply that is not the JSON asked for is no score, never a guessed one |
| Advisory | A judge score fails nothing (ADR-0018) until its agreement with a person's labels on a reviewed sample is recorded. `Tolerance.score_drop` (0.05) is what a mean may fall before it is mentioned |

RAGAS and promptfoo were not added: the two metrics are two prompts and a division, the judge has to go
through our gateway and price file, and neither library would remove the need for human labels.

## Consequences

- Until the first baseline is accepted `eval-gate` passes and says so; from then on every change to a
  watched file needs a live run. That is the cost of the gate, about six minutes and two cents.
- The judge sees 300 characters of each cited passage (what a message stores as its source excerpt), not
  the whole passage: a claim supported further down a passage counts as unsupported. Scores are
  comparable with each other, and low in absolute terms for long passages.
- The golden cases of a tenant's own agent (`agent:`) are not in the live run yet, so the baseline does
  not cover them; the mock run gates them.
- Scores of two judge models, or two versions of the judge's prompts, are not comparable: changing
  either needs a new baseline. The result records both so that this can be seen.
- Not built: results pushed to Langfuse as a dataset run; human labels and the agreement figure.

## Amended after review, 2026-12-23

- `eval-live` refuses to run when the service it would measure holds a watched file in another state
  than the working tree (`tasks.unbuilt_files`, `evaluation.unbuilt`): before, a prompt edited and not
  rebuilt could be accepted as measured. Only files the image has are compared (the package and
  `agents/`); `evals/` and `gateway/config.yaml` are read from the working tree by the command itself.
- Watched as well: the graph, the run's assembly, retrieval, the tool registry, the judge, the graders,
  the gateway's model names, the safety rules and the definition's defaults.
- Still true: with no `evals/baseline.json` the gate passes. The first baseline needs a live run with a
  provider key; when it exists, a missing baseline should fail. Watching whole source files means a
  comment makes the baseline stale; fingerprinting the resolved definition and prompt text is the better
  design and is not built.

- 2026-12-23, after a third review: the comparison also reports a file the service should hold and does
  not (a new example agent, a new module), and `gateway/config.yaml` when the gateway holds another one
  or was started before the file last changed.

- 2026-12-23, after a fourth review: the gate fails when there is no baseline (one has existed since
  2026-12-22, so its absence is a change); it also watches the router, the model catalogue, the MCP adapter,
  what is recalled about a person, and `uv.lock`. Not done: nothing proves that an accepted file came from
  a live run; that needs the run to happen where the gate can see it (a scheduled job with a provider key).
  `compose.yaml` is not watched: it changes for reasons that do not touch an answer.

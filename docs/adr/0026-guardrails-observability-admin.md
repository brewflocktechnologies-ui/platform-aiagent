# ADR-0026: An agent's own checks, traces without Langfuse, and what an administrator reads

Status: Accepted (PRODUCTOPS-52). Builds on ADR-0007 (what may leave the agent), ADR-0016 (traces) and
ADR-0020 (agents).

## Context

Three gaps of the evaluation that a dashboard and a second tenant would meet first. The checks on input
and output were the same for every agent and an answer that cited no document was only recorded. Traces
reached the platform's collector only when Langfuse was configured, there was no figure for how long
anything took, and nothing said which agent a run belonged to. An administrator could read costs and the
audit log, but not the runs themselves.

## Decision

1. **`guardrails` in a definition**: checks an agent turns on, beside those that are always on (length,
   secrets, links and images, quoted instructions, answer shape). Each is plain code, and each use is an
   event `guardrail.applied` and a count in `agent_guardrail_total{check, action}`.
   - `personal_data: allow | redact`. `redact` gives the model "[email address]" and "[telephone number]"
     in place of what the person wrote, in every message of the person the model is about to read. The
     conversation keeps the person's words.
   - `citations: record | retry | require`. An answer given after documents were found that cites none of
     them: recorded as before; or asked once more and then let through; or asked once more and then
     replaced by `wording.unsupported`. One retry per run, shared with the other reasons to ask again.
2. **Traces with a collector alone.** With `OTLP_TRACES_ENDPOINT` and no Langfuse keys the same spans (a
   run, its model attempts, its tool calls) are made with plain OpenTelemetry. A run's trace id is the
   run's id, so its segments are one trace. No message text on this path. A run's trace carries `agent`.
3. **How long, beside how many**: histograms `agent_run_executing_seconds`,
   `agent_model_attempt_seconds`, `agent_http_request_seconds` (by the route as declared; the event
   stream left out). `agent_runs_total` gains the label `agent` with two values, `shipped` and `own`.
4. **Read-only routes for an administrator** (`agent.admin`): `GET /admin/runs` (filters, `before` for
   the next page), `GET /admin/runs/{id}` (steps, model attempts, tools, approvals, trace id),
   `GET /admin/approvals`, `GET /admin/knowledge-sources`. Names, states, times, tokens and costs only:
   never a message, a tool's arguments or its result. No schema change.

## Consequences and what is left

- Redaction finds addresses and numbers written as such, in Latin digits. Names, postal addresses and
  national identifiers pass; a nine-digit order number written with spaces is taken for a telephone
  number. The model's own earlier answers are not redacted. It is not a compliance control.
- No detection of prompt injection and no moderation: neither can be done honestly with a list of
  phrases, and a model-based check is a metered call that needs its own golden cases first.
- An agent's name is not a metric label: tenants make agents, and the label would never stop growing.
- FastAPI, psycopg and httpx are still not instrumented for traces (three more dependencies; not added).
- Still not an API: adding and removing documents (`knowledge-ingest` only), MCP servers (a file of the
  release), starting an evaluation. The example agents do not use `guardrails`, so no golden case covers
  them on a real model.

## Amended after review, 2026-12-22

- `personal_data: redact` and the secret filter now cover every earlier turn any model call reads: the
  sorting prompt, the summary it writes, and the note written when a conversation closes
  (`graph._guarded`). The count in `guardrail.applied` is of the new message only.
- The telephone pattern no longer takes a date with a time, a machine address, or amounts for a number,
  and finds two groups of five digits. The e-mail pattern needs a host that ends in letters.
- A fence is `prompts.fenced`: what could close it is removed until none is left, in any spelling, and
  tool results use it too.
- An answer of a promised shape is validated as the model gave it and then filtered text by text, so a
  long number stays a number. When such an agent has nothing it may say (withheld, unsupported), the run
  fails with the reason instead of answering in words.
- Asking again for sources has its own turn (`recited`), beside the one for shape or a quoted instruction
  (`retried`): a run may now ask the model up to twice more.

## Amended after the second review, 2026-12-23

The first amendment's fixes were read by two more reviewers, who found them incomplete.

- **A fence makes its content inert** (`prompts.inert`: `<` and `>` become `&lt;` and `&gt;`) instead of
  looking for the closing tag, which missed spellings of it and every other tag. Passages and the names
  of their documents go through it; the tool result around passages we built ourselves is marked `made`
  and is not escaped twice. The model reads `&lt;` where a document had `<`.
- **A telephone number is redacted only where its writing says it is one**: from a plus sign, with an
  area code in brackets, as three-three-four digits, or after a word such as "call" or "mobile". Groups of
  digits alone are orders, tickets, invoices, parcels and accounts, and are kept. Known misses: a number
  written bare (`020-7946-0958`, `98765 43210` without a word before it), names, postal addresses. Every
  pattern is bounded: 20,000 hostile characters take milliseconds, where they took 1.6 seconds.
- **An answer of a promised shape is not streamed in parts**: it is given whole in `message.completed`
  once it has the shape, before and after filtering. Its sources are `[n]` inside its texts or numbers
  under a top-level `citations`; the check for a quoted instruction reads its decoded texts.
- `GET /admin/catalogue` carries the JSON Schema of a definition; refusals are declared in the API
  description as they are answered; the lists of agents, versions and pending approvals stop at 500.

## Amended after the third review, 2026-12-23

- A fence makes only `<` inert: nothing reads as a tag without it, and "Settings > Billing" reaches the
  model as written. A document's name, which sits in an attribute, has `>` made inert as well.
- A number grouped as a telephone number is kept when the words before it name it as something else
  (order, id, RMA, tracking, SKU, code, reference, invoice, ticket, case and the like). More ways of
  introducing a number are recognised ("call us on", "phone number", "telephone").
- A break in the middle of an answer of a promised shape is tried again: nothing of it was shown
  (`on_text` answers False and the router does not count the text as shown).
- A structured answer nested too deep to walk is treated as misshapen instead of failing the node; a
  citation is a number of at most four digits; the names in a structured answer are filtered as its
  texts are.
- Every list pages the same way (`limit`; `before` and `before_id` by time; `after` or `before` by name
  or number).

## Amended after the fourth review, 2026-12-23

- A line of the instructions is kept out of what is streamed, not only out of the stored answer
  (`safety.LeakGuard`): the end of the text waits while it may still become such a line, and once one is
  whole nothing more is shown. The check on the whole answer stays as it was.
- An address is one in any writing: `HTTPS://`, `//host/x`, `www.host/x`. A tag of a page (`img`, `a`,
  `iframe`, `script` and the like) is removed, whole or not at all when it arrives in pieces.
- A tenant's answer shape may hold no `pattern`, no `patternProperties`, no `$id` or `$schema`, and a `$ref`
  only into itself. The shape is checked against every answer on the loop that serves every tenant.
  Not done: a time limit on the check itself, which a shape made of very deep nesting could still stretch.
- A run that a limit stopped (message too long, model call limit, budget) ends COMPLETED with the reason
  kept on the run and in `run.completed`; for an agent that promised a shape it ends FAILED with that
  reason, since it has no sentence to give.
- A call nobody is shown (sorting, a summary, a closing note) is tried again after a break. Any break
  after text arrived is charged the hold, whoever saw the text.
- `GET /admin/catalogue` gives what each model is known to do.

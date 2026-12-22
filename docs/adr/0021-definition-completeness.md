# ADR-0021: What a definition says beyond tools and limits

Status: Accepted (PRODUCTOPS-52)

## Context

After ADR-0020 a tenant's agent could choose its instructions, tools, limits and model profile. How the
model picks its words, the shape of an answer, who must agree to a tool call and what the agent says
when it does not answer were the same for every agent, in code.

## Decision

| Part of `Definition` | What it does | Checked when published |
|---|---|---|
| `sampling` (`temperature`, `top_p`) | Sent with every answering call. Left out: the provider's default. Not used by the sorting call or the memory note | Ranges |
| `output.response_schema` | The answer is one JSON object of this JSON Schema. The provider is asked for it (`response_format`), and the answer is checked here again with `jsonschema`: asked once more when it does not fit (event `answer.misshapen`), then the run fails. No answer of the wrong shape is stored | A valid schema, `type: object`, at most 8000 characters |
| `tool_rules` (`approval`, `timeout` per tool) | This agent's tools with more agreement or another time limit | Only tools of the agent; approval at least what the tool needs by itself (`NONE` < `USER_CONFIRM` < `STAFF_APPROVAL`), so a tool that writes can never lose its confirmation |
| `wording` (`too_long`, `limit`, `withheld`, `budget`) | What the person reads when the agent does not answer | 1 to 500 characters each |

`GET /admin/catalogue` (permission `agent.admin`) names everything a definition may use: tools with
their description, arguments, approval and whether they write; model profiles with their models; the
ceilings of the limits. It is what a dashboard fills its pickers from.

The version of the service's own prompts (`prompts.VERSION`, pinned on every run) is now the hash of
`runtime/prompts.py` instead of a number someone must remember to raise.

## Consequences

- A definition published before this reads as before: every new part has a default.
- A streamed answer of a fixed shape arrives as pieces of JSON; a client waits for `message.completed`.
- Not done here: the sorting call still reads its JSON with a pattern (a provider's structured output
  there would turn a provider that refuses it into a run without sorting, and no real model was at hand
  to try); the two tools made per run are still named in `runtime/agent.py` rather than registered;
  the service's own prompts (sorting, memory note, the fences) are not per agent.
- `response_format` with tools in one request, and `temperature` on the configured Gemini models, have
  not been tried on a real model.

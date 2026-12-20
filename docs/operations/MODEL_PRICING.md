# Model prices

How the service knows what a model call costs, and how to change it. Code: `cost.py`; file: `agents/prices.yaml`; decision: ADR-0013.

## The file

`agents/prices.yaml` holds a `version` and, per model, four prices in US dollars per million tokens: `input`, `output`, `cache_read`, `cache_write`. It is part of the image.

| Model | Input | Output | Cache read | Cache write | Source |
|---|---|---|---|---|---|
| `gemini-3.5-flash-lite` | 0.30 | 2.50 | 0.03 | 0.30 | The provider's price page, paid tier, read 2026-12-19 |
| `gemini-3.1-flash-lite` | 0.25 | 1.50 | 0.025 | 0.25 | The same |
| `mock` | 1.00 | 5.00 | 0.10 | 1.25 | Made up, so that budgets can be tested without a provider |

Version in force: `2026-12-19`. The table above is a copy for reading; the file is what counts.

- Output includes the model's thinking tokens.
- The provider does not charge for writing its implicit cache; the `cache_write` price is there for a provider that does.
- The embedding model RAGFlow uses (`gemini-embedding-001`) is not priced here and not in the ledger: those calls are made by the appliance, not by the agent. They appear only on the provider's invoice.

## How a cost is computed

1. The provider's usage is turned into four buckets that do not overlap: cached tokens are taken out of the input count, where LangChain reports them as part of it.
2. Each bucket is multiplied by its price, the sum divided by a million, and rounded to eight decimal places. Money is `Decimal` throughout.

Example, `gemini-3.5-flash-lite`: 1,200 fresh input tokens, 800 read from cache, 300 output: (1,200 × 0.30 + 800 × 0.03 + 300 × 2.50) / 1,000,000 = $0.00113400.

Every invocation row stores the price version it was priced with. A new version changes no past row.

A model without a price is not called: the hold raises, the run ends `FAILED` with reason `model has no price`.

## Changing a price, or adding a model

1. Read the provider's price page for the tier of the key in use. Note the date in the file's comment.
2. Change `agents/prices.yaml` and set `version` to the date. Never change a price under an existing version.
3. For a new model, also add it to `gateway/config.yaml` and to a chain in `agents/models.yaml` (`docs/architecture/MODEL_ROUTING.md`).
4. Start the service locally and run:

```powershell
uv run tasks.py model-check
```

It calls every model of the chains once plain and once streamed, and fails when the usage priced with the file differs from what the gateway itself says the call cost. That is the diff against the gateway's own price map. A fraction of a cent.

5. `uv run tasks.py test`, then release a new image (`DEPLOYMENT.md`).

Who: whoever changes the model list; it is a reviewed change like any other. When: before a model is first used, when the provider announces a change, and when `model-check` fails after the gateway image is updated.

## When a price was wrong

Past rows are not rewritten by any tool. The ledger's balances were what limits were held against at the time, and stay. To know the corrected cost of a period, recompute it from the stored token counts:

```sql
SELECT model, price_version, sum(input_tokens) AS input, sum(output_tokens) AS output,
       sum(cache_read_tokens) AS cache_read, sum(cost) AS charged
FROM agent.model_invocation
WHERE status = 'OK' AND created_at >= '2026-12-01' GROUP BY 1, 2;
```

Rows with status `USAGE_MISSING` or `USAGE_UNKNOWN` have no token counts: they were charged the amount held, and cannot be re-priced.

## Limits of this

- Nothing compares the ledger with the provider's invoice. A wrong price that the gateway's map shares is found only there.
- Prices that differ by tier, by prompt size or by time of day are not modelled: one price per bucket per model.
- A price change needs a new image. Effective-dated price tables in the database come back if that becomes a burden (ADR-0013).

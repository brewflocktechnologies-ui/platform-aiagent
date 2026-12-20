"""Prices and arithmetic, nothing else: no database, no model. Money is Decimal, in US dollars."""

import hashlib
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

MILLION = Decimal(1_000_000)


class Unpriced(Exception):
    """A model with no price is not called: its cost could not be held or recorded."""


@dataclass(frozen=True)
class Usage:
    """Exclusive buckets: `input` does not include the cache tokens."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0


@dataclass(frozen=True)
class Prices:
    version: str
    models: dict[str, dict[str, Decimal]]

    def _of(self, model: str) -> dict[str, Decimal]:
        if model not in self.models:
            raise Unpriced(model)
        return self.models[model]

    def cost(self, model: str, usage: Usage) -> Decimal:
        p = self._of(model)
        tokens = (
            usage.input * p["input"]
            + usage.output * p["output"]
            + usage.cache_read * p["cache_read"]
            + usage.cache_write * p["cache_write"]
        )
        return (tokens / MILLION).quantize(Decimal("0.00000001"))

    def worst_case(self, model: str, prompt_chars: int, max_output_tokens: int) -> Decimal:
        """What one attempt can cost at most: the amount held before the call.
        ponytail: input tokens are bounded as one per two characters, which over-holds for prose and is
        safe for dense text. A provider's own token count replaces it when a real model is configured."""
        return self.cost(model, Usage(input=prompt_chars // 2 + 1, output=max_output_tokens))


def load_prices(path: str | Path) -> Prices:
    raw = yaml.safe_load(Path(path).read_text())
    models = {name: {k: Decimal(str(v)) for k, v in row.items()} for name, row in raw["models"].items()}
    return Prices(str(raw["version"]), models)


def normalise(usage: dict[str, Any] | None) -> Usage | None:
    """LangChain's usage_metadata into exclusive buckets. There, input_tokens is the total and the cache
    counts in input_token_details are parts of it. None when the provider reported no usage: that is an
    error to record, never zero (ADR-0013)."""
    if not usage or "input_tokens" not in usage or "output_tokens" not in usage:
        return None
    details = usage.get("input_token_details") or {}
    read, written = int(details.get("cache_read") or 0), int(details.get("cache_creation") or 0)
    return Usage(
        max(int(usage["input_tokens"]) - read - written, 0), int(usage["output_tokens"]), read, written
    )


# --- the ledger against what the tracer saw (ADR-0013, 14) ------------------------------------------


def trace_of(run_id: str) -> str:
    """The trace a run is recorded under: what the tracing library derives from the run's id as a seed."""
    return hashlib.sha256(run_id.encode()).digest()[:16].hex()


@dataclass(frozen=True)
class Difference:
    model: str
    what: str  # calls, input, output or cost
    ledger: Decimal
    traced: Decimal


@dataclass(frozen=True)
class Reconciled:
    runs: int  # in both
    differences: list[Difference]
    untraced: list[str]  # runs the ledger charged and the tracer never saw
    unledgered: int  # traces with model calls and no run in the ledger: deleted since, or not ours
    unledgered_cost: Decimal

    @property
    def agrees(self) -> bool:
        return not self.differences and not self.untraced


def reconcile(ledger: list[dict[str, Any]], traced: list[dict[str, Any]]) -> Reconciled:
    """Compares, model by model, the calls of the runs both sides know. `ledger`: one row per run and model
    (run_id, model, calls, input, output, cost), failed attempts included. `traced`: the tracer's model
    calls (traceId, model, totalCost, usageDetails). Cost may differ by less than a millionth of a dollar
    a call: the tracer keeps it as a float."""
    ours: dict[str, str] = {trace_of(str(row["run_id"])): str(row["run_id"]) for row in ledger}
    seen = {str(o["traceId"]) for o in traced}
    both = {trace for trace in ours if trace in seen}
    zero = {"calls": Decimal(0), "input": Decimal(0), "output": Decimal(0), "cost": Decimal(0)}
    left: dict[str, dict[str, Decimal]] = {}
    right: dict[str, dict[str, Decimal]] = {}
    for row in ledger:
        if trace_of(str(row["run_id"])) in both:
            sums = left.setdefault(str(row["model"]), dict(zero))
            for what in zero:
                sums[what] += Decimal(str(row[what]))
    stray = Decimal(0)
    for o in traced:
        cost = Decimal(str(o.get("totalCost") or 0))
        if str(o["traceId"]) not in both:
            stray += cost
            continue
        usage = o.get("usageDetails") or {}
        sums = right.setdefault(str(o.get("model")), dict(zero))
        sums["calls"] += 1
        sums["input"] += Decimal(str(usage.get("input", 0)))
        sums["output"] += Decimal(str(usage.get("output", 0)))
        sums["cost"] += cost
    differences = []
    for model in sorted(left.keys() | right.keys()):
        mine, theirs = left.get(model, zero), right.get(model, zero)
        for what in zero:
            slack = Decimal("0.000001") * max(mine["calls"], Decimal(1)) if what == "cost" else Decimal(0)
            if abs(mine[what] - theirs[what]) > slack:
                differences.append(Difference(model, what, mine[what], theirs[what]))
    return Reconciled(
        runs=len(both),
        differences=differences,
        untraced=sorted(run for trace, run in ours.items() if trace not in seen),
        unledgered=len(seen - ours.keys()),
        unledgered_cost=stray,
    )

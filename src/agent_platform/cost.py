"""Prices and arithmetic, nothing else: no database, no model. Money is Decimal, in US dollars."""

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

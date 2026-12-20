from decimal import Decimal
from typing import Any

import pytest

from agent_platform.cost import Unpriced, Usage, load_prices, normalise, reconcile, trace_of

PRICES = load_prices("agents/prices.yaml")


def test_cost_is_per_million_tokens_by_bucket() -> None:
    usage = Usage(input=1_000_000, output=100_000, cache_read=2_000_000, cache_write=400_000)
    assert PRICES.cost("mock", usage) == Decimal("1.00") + Decimal("0.50") + Decimal("0.20") + Decimal("0.50")
    assert PRICES.cost("mock", Usage()) == 0


def test_the_hold_is_never_less_than_what_the_mock_then_reports() -> None:
    text = "word " * 400
    assert PRICES.worst_case("mock", len(text), 50) >= PRICES.cost("mock", Usage(len(text) // 4 + 1, 50))


def test_a_model_without_a_price_is_refused() -> None:
    with pytest.raises(Unpriced):
        PRICES.worst_case("unknown-model", 10, 10)


def test_usage_becomes_exclusive_buckets() -> None:
    reported = {
        "input_tokens": 1000,
        "output_tokens": 50,
        "total_tokens": 1050,
        "input_token_details": {"cache_read": 600, "cache_creation": 100},
    }
    assert normalise(reported) == Usage(input=300, output=50, cache_read=600, cache_write=100)
    assert normalise({"input_tokens": 10, "output_tokens": 5}) == Usage(10, 5)


def test_missing_usage_is_not_zero() -> None:
    assert normalise(None) is None
    assert normalise({}) is None
    assert normalise({"output_tokens": 5}) is None


RUN_1, RUN_2, RUN_3 = (f"00000000-0000-4000-8000-00000000000{n}" for n in (1, 2, 3))


def seen(run: str, model: str, cost: float, tokens: tuple[int, int]) -> dict[str, Any]:
    usage = {"input": tokens[0], "output": tokens[1]}
    return {"traceId": trace_of(run), "model": model, "totalCost": cost, "usageDetails": usage}


def charged(run: str, model: str, calls: int, cost: str, tokens: tuple[int, int]) -> dict[str, Any]:
    return {
        "run_id": run,
        "model": model,
        "calls": calls,
        "input": tokens[0],
        "output": tokens[1],
        "cost": cost,
    }


def test_cost_17_the_ledger_and_the_tracer_agree_or_the_difference_is_named() -> None:
    from langfuse import Langfuse

    assert trace_of(RUN_1) == Langfuse.create_trace_id(seed=RUN_1)  # the library's own derivation
    ledger = [charged(RUN_1, "a", 2, "0.00030000", (300, 20)), charged(RUN_2, "b", 1, "0.00010000", (90, 9))]
    traced = [
        seen(RUN_1, "a", 0.0001, (100, 10)),
        seen(RUN_1, "a", 0.0002, (200, 10)),
        seen(RUN_2, "b", 0.0001, (90, 9)),
        seen(RUN_3, "a", 0.5, (1, 1)),  # a run deleted since: reported apart, not as a difference
    ]
    same = reconcile(ledger, traced)
    assert same.agrees and same.runs == 2
    assert (same.unledgered, same.unledgered_cost) == (1, Decimal("0.5"))

    # a call the tracer saw and the ledger did not charge, and tokens that differ
    more = reconcile(ledger, [*traced, seen(RUN_2, "b", 0.0001, (95, 9))])
    assert not more.agrees
    assert [(d.model, d.what, d.ledger, d.traced) for d in more.differences] == [
        ("b", "calls", 1, 2),
        ("b", "input", 90, 185),
        ("b", "output", 9, 18),
        ("b", "cost", Decimal("0.00010000"), Decimal("0.0002")),
    ]
    # a run that was charged and never traced
    lost = reconcile(ledger, traced[:2])
    assert not lost.agrees and lost.untraced == [RUN_2] and lost.differences == []
    assert reconcile([], []).agrees

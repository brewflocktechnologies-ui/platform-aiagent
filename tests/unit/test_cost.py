from decimal import Decimal

import pytest

from agent_platform.cost import Unpriced, Usage, load_prices, normalise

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

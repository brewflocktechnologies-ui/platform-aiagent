"""What a definition may be made of (ADR-0021, ADR-0024), checked without a database."""

from decimal import Decimal
from typing import Any

from agent_platform.cost import Prices
from agent_platform.runtime.validate import Offer, check
from agent_platform.spec import Guardrails, load_spec

SPEC = load_spec("agents/support.yaml")
PRICE = {"input": Decimal("1"), "output": Decimal("1")}
OFFER = Offer(
    tools={},
    profiles={
        "claude": ["sonnet", "haiku"],
        "gemini": ["flash"],
        "mixed": ["sonnet", "flash"],
        "mock": ["mock"],
    },
    prices=Prices("test", dict.fromkeys(("sonnet", "haiku", "flash", "mock"), PRICE)),
    max_run_cost=Decimal("10"),
    providers={"sonnet": "anthropic", "haiku": "anthropic", "flash": "gemini"},
)


def problems(**changed: Any) -> list[tuple[str, str]]:
    definition: dict[str, Any] = SPEC.stored() | {"tools": [], "routing": {}} | changed
    return [(p.field, p.problem) for p in check(definition, OFFER)[1]]


def test_everything_an_agent_asks_a_model_goes_to_one_provider() -> None:
    """Found by review: a tenant with its own Claude key had its sorting and summaries sent to Gemini on
    the platform's key, because the sorting profile was another provider's."""
    assert problems(profile="claude", triage_profile="claude") == []
    assert problems(profile="claude", triage_profile="mock") == []  # a model of no provider is nobody's
    assert problems(profile="claude", triage_profile="gemini") == [
        ("triage_profile", "uses a model of another provider (gemini) than profile")
    ]
    assert problems(profile="mixed", triage_profile="claude") == [
        ("profile", "its models are of more than one provider")
    ]


def test_an_earlier_turn_is_read_by_every_model_call_as_the_agent_wants_it_read() -> None:
    from agent_platform.runtime.graph import _guarded

    said = "my card is 4111 1111 1111 1111 and I am jo@example.com"
    plain = _guarded(said, Guardrails())
    assert "4111" not in plain and "jo@example.com" in plain
    assert "jo@example.com" not in _guarded(said, Guardrails(personal_data="redact"))

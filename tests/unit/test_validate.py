"""What a definition may be made of (ADR-0021, ADR-0024), checked without a database."""

from decimal import Decimal
from typing import Any

from agent_platform.cost import Prices
from agent_platform.models import mock
from agent_platform.runtime.validate import Offer, check
from agent_platform.spec import Guardrails, load_spec

SPEC = load_spec("agents/support.yaml")
PRICE = {"input": Decimal("1"), "output": Decimal("1")}
# As a provider that refuses sampling settings, and one whose answer shape was never tried
CLAUDE: dict[str, bool | int | None] = {
    "streaming": True,
    "tools": True,
    "response_format": True,
    "temperature": False,
    "top_p": False,
    "context_tokens": 20_000,
}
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
    capabilities={
        "sonnet": CLAUDE,
        "haiku": CLAUDE,
        "flash": dict.fromkeys(("streaming", "tools", "temperature"), True) | {"context_tokens": 20_000},
        "mock": dict(mock.CAPABILITIES),
    },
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


SHAPE = {"response_schema": {"type": "object", "properties": {"answer": {"type": "string"}}}}


def test_g02_17_a_definition_that_asks_what_a_model_of_its_profiles_cannot_do_is_refused() -> None:
    """A Claude profile with sampling passed publication, and the vendor would then refuse every run."""
    claude = {"profile": "claude", "triage_profile": "claude"}
    assert problems(**claude, tools=[], output=SHAPE) == []
    assert set(problems(**claude, sampling={"temperature": 0.2, "top_p": 0.9})) == {
        (field, f"its model {model} does not support {setting}")
        for field in ("profile", "triage_profile")
        for model in ("sonnet", "haiku")
        for setting in ("temperature", "top_p")
    }
    # Said of the profile that asks it, and of no other
    assert problems(profile="claude", triage_profile="mock", sampling={"temperature": 0.2}) == [
        ("profile", "its model sonnet does not support temperature"),
        ("profile", "its model haiku does not support temperature"),
    ]


def test_g03_15_what_was_never_tried_on_a_model_is_refused_as_what_it_cannot_do() -> None:
    gemini = {"profile": "gemini", "triage_profile": "gemini"}
    assert problems(**gemini, sampling={"temperature": 0.2}) == []
    assert problems(**gemini, output=SHAPE) == [
        (field, "its model flash is not known to support response_format")
        for field in ("profile", "triage_profile")
    ]
    wide = SPEC.limits.model_dump(mode="json") | {"max_context_tokens": 20_001}
    assert problems(**gemini, limits=wide) == [
        (field, "its model flash is given at most 20000 tokens (limits.max_context_tokens)")
        for field in ("profile", "triage_profile")
    ]


def test_g02_17_a_model_whose_capabilities_are_not_declared_publishes_nothing() -> None:
    """An offer made without capabilities knows the mock model only: nothing is assumed of a real one."""
    bare = Offer(tools={}, profiles=OFFER.profiles, prices=OFFER.prices, max_run_cost=OFFER.max_run_cost)
    definition = SPEC.stored() | {"tools": [], "routing": {}, "sampling": {"temperature": 0.2}}
    mocked = definition | {"profile": "mock", "triage_profile": "mock"}
    assert check(mocked | {"output": SHAPE}, bare)[1] == []
    said = [(p.field, p.problem) for p in check(mocked | {"profile": "gemini"}, bare)[1]]
    assert said == [
        ("profile", "its model flash is not known to support streaming"),
        ("profile", "its model flash is not known to support temperature"),
        ("profile", "the context size of its model flash is not known"),
    ]


def shaped(**inside: Any) -> list[tuple[str, str]]:
    shape = {"type": "object", "properties": {"reply": {"type": "string"} | inside}}
    return problems(profile="mock", triage_profile="mock", output={"response_schema": shape})


def test_an_answer_shape_may_not_hold_an_expression_or_point_outside_itself() -> None:
    """Found by review: the shape is checked against every answer on the loop that serves every tenant,
    so `^(a+)+$` in one tenant's shape would hold all of them up."""
    assert shaped() == []
    assert shaped(pattern="^(a+)+$") == [
        ("output.response_schema", "pattern and patternProperties are not accepted")
    ]
    outside = problems(
        profile="mock",
        triage_profile="mock",
        output={"response_schema": {"type": "object", "properties": {"a": {"$ref": "https://x.test/s"}}}},
    )
    assert outside == [("output.response_schema", "a $ref may only point inside the schema (#/...)")]
    inside = {
        "type": "object",
        "properties": {"a": {"$ref": "#/$defs/a"}},
        "$defs": {"a": {"type": "string"}},
    }
    assert problems(profile="mock", triage_profile="mock", output={"response_schema": inside}) == []

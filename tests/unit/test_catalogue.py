from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from langchain_openai import ChatOpenAI

from agent_platform.cost import Usage, load_prices
from agent_platform.models.catalogue import capabilities, chains, offered, own, providers
from agent_platform.models.mock import MockChatModel
from tests.conftest import make_settings


def test_without_a_gateway_the_mock_model_answers() -> None:
    ((name, model),) = chains(make_settings(), {"balanced"})["balanced"]
    assert name == "mock" and isinstance(model, MockChatModel)


def test_with_a_gateway_every_model_goes_through_it_and_has_a_price() -> None:
    settings = make_settings(model_gateway_url="http://gateway:4000", model_gateway_key="sk-test")
    prices = load_prices(settings.prices)
    for chain in chains(settings, {"balanced"}).values():
        assert chain
        for name, model in chain:
            assert isinstance(model, ChatOpenAI)
            assert str(model.openai_api_base) == "http://gateway:4000/v1"
            assert model.max_retries == 0 and model.stream_usage  # the router retries; usage is metered
            assert prices.cost(name, Usage(input=1_000_000)) > Decimal(
                0
            )  # a model with no price is not called


def test_a_gateway_without_its_key_is_refused_at_start() -> None:
    with pytest.raises(ValueError, match="MODEL_GATEWAY_KEY"):
        chains(make_settings(model_gateway_url="http://gateway:4000"), {"balanced"})


def test_every_model_of_every_profile_has_a_price_and_a_provider() -> None:
    settings = make_settings(model_gateway_url="http://gateway:4000", model_gateway_key="sk-test")
    prices, whose = load_prices(settings.prices), providers(settings)
    for name, chain in chains(settings, offered(settings)).items():
        for model, _ in chain:
            assert prices.cost(model, Usage(input=1_000_000, output=1_000_000)) > Decimal(0), (name, model)
            assert whose[model] in ("anthropic", "gemini"), model


def test_a_tenants_own_copy_of_a_model_is_asked_for_by_a_name_with_the_tenant_in_it() -> None:
    settings = make_settings(model_gateway_url="http://gateway:4000", model_gateway_key="sk-test")
    assert own(settings) is None  # off unless the installation says so
    keyed = own(settings.model_copy(update={"model_credentials": True}))
    assert keyed is not None and keyed.providers["claude-haiku-5-5"] == "anthropic"
    tenant = UUID("00000000-0000-4000-8000-00000000000a")
    copy = keyed.client(tenant, "claude-haiku-5-5")
    assert isinstance(copy, ChatOpenAI) and copy.model_name == f"tenant-{tenant}-claude-haiku-5-5"
    assert str(copy.openai_api_base) == "http://gateway:4000/v1"  # the same gateway, never a provider


def test_g02_17_every_model_of_every_profile_declares_what_it_is_known_to_do() -> None:
    settings = make_settings(model_gateway_url="http://gateway:4000", model_gateway_key="sk-test")
    known = capabilities(settings)
    for name, chain in chains(settings, offered(settings)).items():
        for model, _ in chain:
            assert set(known[model]) == {
                "streaming",
                "tools",
                "response_format",
                "temperature",
                "top_p",
                "context_tokens",
            }, (name, model)
    assert known["gemini-3.5-flash-lite"]["tools"] is True
    # `unknown` is not a yes, and neither is a number where a yes belongs
    assert known["gemini-3.5-flash-lite"]["temperature"] is None
    assert known["claude-sonnet-5-5"]["temperature"] is False  # the vendor refuses it
    # measured on 2026-12-23 (model-check); an unknown stays None, as Gemini's sampling above
    assert (
        known["claude-sonnet-5-5"]["tools"] is True and known["claude-sonnet-5-5"]["context_tokens"] == 12000
    )
    assert known["gemini-3.1-flash-lite"]["response_format"] is None
    assert known["mock"]["response_format"] is True


def test_g02_17_a_model_that_is_not_declared_or_cannot_stream_stops_the_start(tmp_path: Path) -> None:
    file = tmp_path / "models.yaml"
    settings = make_settings(
        model_gateway_url="http://gateway:4000", model_gateway_key="sk-test", models=str(file)
    )
    file.write_text("profiles: {balanced: [new-model]}\n")
    with pytest.raises(ValueError, match="new-model"):
        chains(settings, {"balanced"})
    file.write_text("profiles: {balanced: [new-model]}\ncapabilities: {new-model: {streaming: false}}\n")
    with pytest.raises(ValueError, match="new-model"):
        chains(settings, {"balanced"})
    file.write_text("profiles: {balanced: [new-model]}\ncapabilities: {new-model: {tools: 1}}\n")
    assert capabilities(settings)["new-model"]["tools"] is None  # and it starts: streaming is only unknown
    assert [name for name, _ in chains(settings, {"balanced"})["balanced"]] == ["new-model"]

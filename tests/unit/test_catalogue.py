from decimal import Decimal
from uuid import UUID

import pytest
from langchain_openai import ChatOpenAI

from agent_platform.cost import Usage, load_prices
from agent_platform.models.catalogue import chains, offered, own, providers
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

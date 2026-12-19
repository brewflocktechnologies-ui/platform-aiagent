from decimal import Decimal

import pytest
from langchain_openai import ChatOpenAI

from agent_platform.cost import Usage, load_prices
from agent_platform.models.catalogue import chains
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

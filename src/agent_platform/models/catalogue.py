"""Which models stand behind each profile (ADR-0012). With a gateway configured, the chains of
`agents/models.yaml`, each model a stock OpenAI-protocol client pointed at the gateway; without one, the
mock model for every profile."""

from pathlib import Path

import yaml
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import ChatOpenAI

from agent_platform.models.mock import MockChatModel
from agent_platform.settings import Settings

type Chains = dict[str, list[tuple[str, BaseChatModel]]]


def chains(settings: Settings, profiles: set[str]) -> Chains:
    if not settings.model_gateway_url:
        return {profile: [("mock", MockChatModel())] for profile in profiles}
    if settings.model_gateway_key is None:
        raise ValueError("MODEL_GATEWAY_URL is set without MODEL_GATEWAY_KEY")
    listed = yaml.safe_load(Path(settings.models).read_text())["profiles"]
    if missing := profiles - set(listed):
        raise ValueError(f"{settings.models} has no models for {sorted(missing)}")
    return {
        name: [
            (
                model,
                ChatOpenAI(
                    model=model,
                    base_url=f"{settings.model_gateway_url}/v1",
                    api_key=settings.model_gateway_key,
                    stream_usage=True,
                    max_retries=0,  # the router retries, so that every attempt is metered
                ),
            )
            for model in models
        ]
        for name, models in listed.items()
    }

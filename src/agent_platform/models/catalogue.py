"""Which models stand behind each profile (ADR-0012). With a gateway configured, the chains of
`agents/models.yaml`, each model a stock OpenAI-protocol client pointed at the gateway; without one, the
mock model for every profile."""

from pathlib import Path

import yaml
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import ChatOpenAI

from agent_platform.models import mock, vault
from agent_platform.models.mock import MockChatModel
from agent_platform.models.router import Own
from agent_platform.settings import Settings

type Chains = dict[str, list[tuple[str, BaseChatModel]]]
# What a model is known to do: True, False (the provider refuses it) or None (never tried), by capability;
# `context_tokens` is a number or None
type Capabilities = dict[str, bool | int | None]
CAPABILITIES = ("streaming", "tools", "response_format", "temperature", "top_p")
MOCK = "mock"


def offered(settings: Settings) -> set[str]:
    """Every profile of this release: what a tenant's own agent may choose among (ADR-0020)."""
    return set(yaml.safe_load(Path(settings.models).read_text())["profiles"])


def providers(settings: Settings) -> dict[str, str]:
    """Model -> the provider it is of, for the models a tenant's own key can answer (ADR-0024)."""
    listed = yaml.safe_load(Path(settings.models).read_text()).get("providers") or {}
    return {model: provider for provider, models in listed.items() for model in models}


def capabilities(settings: Settings) -> dict[str, Capabilities]:
    """Model -> what it is known to do (G02-17), for the mock model and every model the release declares.
    Whatever is not plainly `true` or `false` there is unknown, and a model that is not declared is
    unknown in everything: a definition that needs it is not published (runtime/validate.py)."""
    listed = yaml.safe_load(Path(settings.models).read_text()).get("capabilities") or {}
    found: dict[str, Capabilities] = {MOCK: dict(mock.CAPABILITIES)}
    for model, said in listed.items():
        said = said if isinstance(said, dict) else {}
        known: Capabilities = {
            name: v if isinstance(v := said.get(name), bool) else None for name in CAPABILITIES
        }
        size = said.get("context_tokens")
        known["context_tokens"] = size if isinstance(size, int) and not isinstance(size, bool) else None
        found[model] = known
    return found


def _client(settings: Settings, model: str) -> BaseChatModel:
    return ChatOpenAI(
        model=model,
        base_url=f"{settings.model_gateway_url}/v1",
        api_key=settings.model_gateway_key,
        stream_usage=True,
        max_retries=0,  # the router retries, so that every attempt is metered
    )


def own(settings: Settings) -> Own | None:
    """How the router reaches a tenant's own copy of a model, when tenants may give their keys."""
    if not (settings.model_credentials and settings.model_gateway_url and settings.model_gateway_key):
        return None
    return Own(providers(settings), lambda tenant_id, model: _client(settings, vault.name(tenant_id, model)))


def chains(settings: Settings, profiles: set[str]) -> Chains:
    if not settings.model_gateway_url:
        return {profile: [(MOCK, MockChatModel())] for profile in profiles}
    if settings.model_gateway_key is None:
        raise ValueError("MODEL_GATEWAY_URL is set without MODEL_GATEWAY_KEY")
    listed = yaml.safe_load(Path(settings.models).read_text())["profiles"]
    if missing := profiles - set(listed):
        raise ValueError(f"{settings.models} has no models for {sorted(missing)}")
    # Every call is streamed (models/router.py): a model that is not declared, or declared unable to
    # stream, stops the start instead of failing every run
    known = capabilities(settings)
    models = {model for chain in listed.values() for model in chain}
    if unfit := sorted(m for m in models if m not in known or known[m]["streaming"] is False):
        raise ValueError(f"{settings.models} declares no capabilities, or no streaming, for {unfit}")
    return {name: [(model, _client(settings, model)) for model in models] for name, models in listed.items()}

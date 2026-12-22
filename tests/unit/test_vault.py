"""A tenant's own provider key goes to the model gateway and nowhere else (ADR-0024)."""

import asyncio
import json
from typing import Any
from uuid import UUID

import httpx
import pytest

from agent_platform.models.vault import Vault, VaultUnavailable, name

T = UUID("00000000-0000-4000-8000-00000000000a")
MODELS = {
    "claude-sonnet-5-5": "anthropic",
    "claude-haiku-5-5": "anthropic",
    "gemini-3.5-flash-lite": "gemini",
}


def vault(seen: list[tuple[str, Any]], status: dict[str, int] | None = None, fail: bool = False) -> Vault:
    def handle(request: httpx.Request) -> httpx.Response:
        if fail:
            raise httpx.ConnectError("refused, with a key in the text: sk-secret")
        assert request.headers["Authorization"] == "Bearer the-gateway-key"
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response((status or {}).get(request.url.path, 200), json={})

    return Vault("http://gateway:4000", "the-gateway-key", MODELS, httpx.MockTransport(handle))


def test_a_first_key_is_registered_once_per_model_of_the_provider_under_the_tenants_names() -> None:
    seen: list[tuple[str, Any]] = []
    asyncio.run(vault(seen, {"/model/update": 400}).keep(T, "anthropic", "sk-ant-the-tenants-key"))
    added = [body for path, body in seen if path == "/model/new"]
    mine = [name(T, "claude-haiku-5-5"), name(T, "claude-sonnet-5-5")]
    assert [a["model_name"] for a in added] == [a["model_info"]["id"] for a in added] == mine
    assert added[0]["litellm_params"] == {
        "model": "anthropic/claude-haiku-5-5",
        "api_key": "sk-ant-the-tenants-key",
    }
    assert str(T) in mine[0] and "gemini" not in json.dumps(seen)


def test_a_key_is_replaced_in_place_so_that_no_model_is_ever_without_one() -> None:
    """Found by review: the old key used to be removed first, and a gateway that then failed left the
    tenant with none while our record said it had one."""
    seen: list[tuple[str, Any]] = []
    asyncio.run(vault(seen).keep(T, "anthropic", "sk-ant-a-newer-key"))
    assert [path for path, _ in seen] == ["/model/update", "/model/update"]  # nothing removed, nothing added
    assert {body["litellm_params"]["api_key"] for _, body in seen} == {"sk-ant-a-newer-key"}

    seen.clear()
    with pytest.raises(VaultUnavailable):
        asyncio.run(vault(seen, {"/model/update": 503}).keep(T, "anthropic", "sk-ant-a-newer-key"))
    assert [path for path, _ in seen] == ["/model/update"]  # stopped, and still nothing removed


def test_two_first_keys_at_once_both_end_with_one_model_each() -> None:
    seen: list[tuple[str, Any]] = []
    statuses = iter([400, 500, 200, 200])  # none yet; the other request made it meanwhile; replaced

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, None))
        return httpx.Response(next(statuses), json={})

    one = Vault("http://gateway:4000", "k", {"claude-haiku-5-5": "anthropic"}, httpx.MockTransport(handle))
    asyncio.run(one.keep(T, "anthropic", "sk-ant-the-tenants-key"))
    assert [path for path, _ in seen] == ["/model/update", "/model/new", "/model/update"]


def test_forgetting_a_key_the_gateway_does_not_have_is_not_an_error() -> None:
    seen: list[tuple[str, Any]] = []
    asyncio.run(vault(seen, {"/model/delete": 400}).forget(T, "gemini"))
    assert seen == [("/model/delete", {"id": name(T, "gemini-3.5-flash-lite")})]


def test_t21_a_gateway_that_fails_is_reported_without_the_key() -> None:
    with pytest.raises(VaultUnavailable) as refused:
        asyncio.run(vault([], {"/model/update": 503}).keep(T, "anthropic", "sk-ant-the-tenants-key"))
    assert str(refused.value) == "status 503"
    with pytest.raises(VaultUnavailable) as down:
        asyncio.run(vault([], fail=True).keep(T, "anthropic", "sk-ant-the-tenants-key"))
    assert str(down.value) == "ConnectError" and down.value.__cause__ is None  # nothing of the request


def test_what_the_gateway_holds_for_a_tenant_is_read_by_name_and_no_key_comes_back() -> None:
    other = UUID(int=9)
    listed = [
        {"model_name": name(T, "claude-haiku-5-5"), "litellm_params": {"api_key": "sk-never-read"}},
        {"model_name": name(other, "claude-sonnet-5-5")},
        {"model_name": "claude-sonnet-5-5"},
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        assert (request.method, request.url.path) == ("GET", "/model/info")
        return httpx.Response(200, json={"data": listed})

    one = Vault("http://gateway:4000", "k", MODELS, httpx.MockTransport(handle))
    assert asyncio.run(one.held(T)) == {"anthropic": ["claude-haiku-5-5"]}  # sonnet has no copy yet
    assert asyncio.run(one.held(UUID(int=3))) == {}
    assert one.offered == {
        "anthropic": ["claude-haiku-5-5", "claude-sonnet-5-5"],
        "gemini": ["gemini-3.5-flash-lite"],
    }

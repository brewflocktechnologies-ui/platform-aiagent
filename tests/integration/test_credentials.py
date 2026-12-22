"""A tenant's own provider key (ADR-0024): given and taken back by an administrator, kept by the gateway
and never by us, and used for that tenant's runs only. A dataset belongs to one knowledge base (ADR-0025)."""

import json
from collections.abc import Callable, Iterator
from typing import Any, ClassVar
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from agent_platform.models.mock import MockChatModel
from agent_platform.models.router import Own, Router
from agent_platform.models.vault import VaultUnavailable
from agent_platform.persistence import credentials
from agent_platform.persistence import knowledge as sources
from agent_platform.persistence.db import Pool, Principal, tenant_transaction
from agent_platform.runtime.agent import Agent
from agent_platform.runtime.lifecycle import Runs
from tests.integration.conftest import BOB, SPEC, A, B, admin, wipe
from tests.integration.test_knowledge import answer
from tests.integration.test_lifecycle import status

pytestmark = pytest.mark.integration
SECRET = "sk-ant-the-tenants-own-key-WXYZ"  # made up
NONE = f"DELETE FROM agent.model_credential WHERE tenant_id IN ('{A}', '{B}')"


class Kept:
    """The gateway, as far as the API knows it."""

    providers = frozenset({"anthropic", "gemini"})
    offered: ClassVar[dict[str, list[str]]] = {
        "anthropic": ["claude-haiku", "claude-sonnet"],
        "gemini": ["gemini-flash"],
    }

    async def held(self, tenant_id: UUID) -> dict[str, list[str]]:
        if self.down:
            raise VaultUnavailable("ConnectError")
        return {
            provider: self.offered[provider][: 1 if self.behind else None]
            for tenant, provider in sorted(self.keys)
            if tenant == tenant_id
        }

    def __init__(self) -> None:
        self.keys: dict[tuple[UUID, str], str] = {}
        self.down = False
        # What a release that added claude-sonnet after the key was given would find
        self.behind = False

    async def keep(self, tenant_id: UUID, provider: str, secret: str) -> None:
        if self.down:
            raise VaultUnavailable("status 500")
        self.keys[tenant_id, provider] = secret

    async def forget(self, tenant_id: UUID, provider: str) -> None:
        if self.down:
            raise VaultUnavailable("status 500")
        self.keys.pop((tenant_id, provider), None)


@pytest.fixture(autouse=True)
def clean(seeded: None) -> Iterator[None]:
    wipe()
    admin(NONE)
    yield
    wipe()
    admin(NONE)


@pytest.fixture
def gateway(api: TestClient) -> Iterator[Kept]:
    api.app.state.vault = kept = Kept()  # type: ignore[attr-defined]
    yield kept
    api.app.state.vault = None  # type: ignore[attr-defined]


def test_an_installation_that_takes_no_keys_says_so(call: Callable[..., Any]) -> None:
    assert call("GET", "/admin/model-credentials", "olga", A).json() == {
        "enabled": False,
        "providers": [],
        "credentials": [],
        "offered": {},
        "held": None,
    }
    refused = call("PUT", "/admin/model-credentials/anthropic", "olga", A, json={"key": SECRET})
    assert (refused.status_code, refused.json()["code"]) == (409, "MODEL_CREDENTIALS_OFF")


def test_t21_a_key_is_given_to_the_gateway_and_only_its_last_four_characters_stay(
    call: Callable[..., Any], gateway: Kept
) -> None:
    given = call("PUT", "/admin/model-credentials/anthropic", "olga", A, json={"key": f"  {SECRET}\n"})
    assert given.status_code == 200 and given.json()["key_hint"] == "WXYZ"
    assert gateway.keys == {(A, "anthropic"): SECRET}
    listed = call("GET", "/admin/model-credentials", "olga", A)
    assert listed.json()["enabled"] and listed.json()["providers"] == ["anthropic", "gemini"]
    assert [c["provider"] for c in listed.json()["credentials"]] == ["anthropic"]
    newest = call("GET", "/admin/audit", "olga", A).json()[0]
    assert newest["action"] == "model_credential.set" and newest["details"] == {"provider": "anthropic"}
    # Nowhere in what we answer or keep
    everything = given.text + listed.text + json.dumps(call("GET", "/admin/audit", "olga", A).json())
    rows = admin(f"SELECT row_to_json(c) FROM agent.model_credential c WHERE tenant_id = '{A}'")
    assert SECRET not in everything and SECRET not in rows and "WXYZ" in rows

    again = call("PUT", "/admin/model-credentials/anthropic", "olga", A, json={"key": "another-key-0000"})
    assert again.json()["key_hint"] == "0000" and gateway.keys == {(A, "anthropic"): "another-key-0000"}

    assert call("DELETE", "/admin/model-credentials/anthropic", "olga", A).status_code == 204
    assert (
        gateway.keys == {} and call("GET", "/admin/model-credentials", "olga", A).json()["credentials"] == []
    )
    assert call("GET", "/admin/audit", "olga", A).json()[0]["action"] == "model_credential.removed"
    assert (
        call("DELETE", "/admin/model-credentials/anthropic", "olga", A).status_code == 204
    )  # again: nothing


def test_what_is_refused(call: Callable[..., Any], gateway: Kept) -> None:
    unknown = call("PUT", "/admin/model-credentials/openai", "olga", A, json={"key": SECRET})
    assert (unknown.status_code, unknown.json()["code"]) == (404, "UNKNOWN_PROVIDER")
    assert (
        call("PUT", "/admin/model-credentials/anthropic", "olga", A, json={"key": "short"}).status_code == 400
    )
    assert (
        call("PUT", "/admin/model-credentials/anthropic", "alice", A, json={"key": SECRET}).status_code == 403
    )
    assert gateway.keys == {}


def test_a_gateway_that_does_not_answer_leaves_nothing_half_done(
    call: Callable[..., Any], gateway: Kept
) -> None:
    gateway.down = True
    failed = call("PUT", "/admin/model-credentials/anthropic", "olga", A, json={"key": SECRET})
    assert (failed.status_code, failed.json()["code"]) == (502, "KEY_NOT_KEPT") and SECRET not in failed.text
    assert call("GET", "/admin/model-credentials", "olga", A).json()["credentials"] == []
    # Taking a key back: the record goes first, so no run asks for a key the gateway may have lost
    gateway.down = False
    assert (
        call("PUT", "/admin/model-credentials/anthropic", "olga", A, json={"key": SECRET}).status_code == 200
    )
    gateway.down = True
    assert call("DELETE", "/admin/model-credentials/anthropic", "olga", A).status_code == 502
    assert call("GET", "/admin/model-credentials", "olga", A).json()["credentials"] == []
    gateway.down = False
    assert call("DELETE", "/admin/model-credentials/anthropic", "olga", A).status_code == 204
    assert gateway.keys == {}


class Counted(MockChatModel):
    calls: int = 0

    async def _astream(self, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        async for chunk in super()._astream(*args, **kwargs):
            yield chunk


def test_a_run_of_the_tenant_that_gave_a_key_is_answered_with_it_and_no_other_tenants_is(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        shared, copies = Counted(), {A: Counted(), B: Counted()}
        own = Own({"mock": "anthropic"}, lambda tenant, _model: copies[tenant])
        executor = Runs(
            pool, "live", agent(router=Router({p: [("mock", shared)] for p in SPEC.profiles}, own=own))
        )
        olga = Principal(A, UUID("10000000-0000-4000-8000-aaaaaaaa0005"), frozenset({"agent.admin"}))
        async with tenant_transaction(pool, A) as conn:
            await credentials.keep(conn, olga, "anthropic", "WXYZ")
        async with tenant_transaction(pool, B) as conn:
            assert await credentials.own(conn, B) == frozenset()  # that A has a key is A's to know

        run_a, _ = await answer(pool, executor, "hello")
        assert await status(pool, run_a) == "COMPLETED"
        assert copies[A].calls > 0 and shared.calls == 0 and copies[B].calls == 0
        used = copies[A].calls
        await answer(pool, executor, "hello", Principal(B, BOB, frozenset({"agent.use"})))
        assert shared.calls > 0 and copies[A].calls == used and copies[B].calls == 0

        async with tenant_transaction(pool, A) as conn:
            assert await credentials.forget(conn, olga, "anthropic")
        before = shared.calls
        await answer(pool, executor, "hello again")
        assert shared.calls > before and copies[A].calls == used  # taken back: from the next run on

    stack(work)


def test_a_dataset_belongs_to_the_knowledge_base_it_was_made_in(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, _agent: Callable[..., Agent]) -> None:
        async with tenant_transaction(pool, A) as conn:
            assert await sources.add(conn, A, "customer", "in-ragflow", "customer", "test")
            assert await sources.add(conn, A, "customer", "in-r2r", "customer", "test", "r2r")
            assert not await sources.add(conn, A, "customer", "second-in-r2r", "customer", "test", "r2r")
            assert await sources.datasets(conn, A, ("customer", "staff")) == {"in-ragflow": "customer"}
            assert await sources.datasets(conn, A, ("customer", "staff"), "r2r") == {"in-r2r": "customer"}

    stack(work)


def test_what_the_gateway_holds_is_shown_beside_what_we_recorded(
    call: Callable[..., Any], gateway: Kept
) -> None:
    """Found by review: a model added after the key was given, and a removal the gateway did not finish,
    showed nowhere."""
    call("PUT", "/admin/model-credentials/anthropic", "olga", A, json={"key": SECRET})
    seen = call("GET", "/admin/model-credentials", "olga", A).json()
    assert seen["held"] == {"anthropic": seen["offered"]["anthropic"]}  # every model of it has the key

    gateway.behind = True
    seen = call("GET", "/admin/model-credentials", "olga", A).json()
    assert seen["held"]["anthropic"] == ["claude-haiku"] != seen["offered"]["anthropic"]

    gateway.behind, gateway.down = False, True
    assert call("DELETE", "/admin/model-credentials/anthropic", "olga", A).status_code == 502
    assert call("GET", "/admin/model-credentials", "olga", A).json()["held"] is None  # not known, said so
    gateway.down = False
    left = call("GET", "/admin/model-credentials", "olga", A).json()
    # recorded no longer, held still: the removal is seen to be unfinished, and sending it again ends it
    assert left["credentials"] == [] and "anthropic" in left["held"]
    assert call("DELETE", "/admin/model-credentials/anthropic", "olga", A).status_code == 204
    assert call("GET", "/admin/model-credentials", "olga", A).json()["held"] == {}
    assert SECRET not in json.dumps(seen) + json.dumps(left)

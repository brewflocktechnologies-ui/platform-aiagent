"""Memory across conversations: facts with versions, the episode a closed conversation leaves, what the
next conversation is told, and that none of it crosses people or tenants or survives being deleted."""

from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from agent_platform.models.mock import MockChatModel
from agent_platform.models.router import Router
from agent_platform.persistence import conversations, memory, runs
from agent_platform.persistence.db import Pool, Principal, tenant_transaction
from agent_platform.runtime.agent import Agent
from agent_platform.runtime.lifecycle import Runs
from tests.conftest import make_client
from tests.integration.conftest import ALAN, ALICE, BOB, OLGA, SPEC, A, B, admin, wipe
from tests.integration.test_lifecycle import WHO, events, fetch, status

pytestmark = pytest.mark.integration
FORGET = f"DELETE FROM agent.memory_fact WHERE tenant_id IN ('{A}', '{B}')"


@pytest.fixture(autouse=True)
def clean(seeded: None) -> Iterator[None]:
    wipe()
    admin(FORGET)
    yield
    wipe()  # episodes go with their conversations
    admin(FORGET)


def test_a_fact_has_versions_one_current_value_and_is_erased_whole(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, _agent: Any) -> None:
        async with tenant_transaction(pool, A) as conn:
            first = await memory.write_fact(conn, A, ALICE, "plan", "Starter", "test")
            second = await memory.write_fact(conn, A, ALICE, "plan", "Team", "test")
            await memory.write_fact(conn, A, ALICE, "language", "German", "test")
            await memory.write_fact(conn, A, ALAN, "plan", "Enterprise", "test")
        async with tenant_transaction(pool, A) as conn:
            mine = await memory.facts(conn, A, ALICE)
            assert [(f.key, f.value, f.version) for f in mine] == [
                ("language", "German", 1),
                ("plan", "Team", 2),
            ]
            rows = await (
                await conn.execute(
                    "SELECT value, superseded_by FROM agent.memory_fact WHERE user_id = %s AND key = 'plan' "
                    "ORDER BY version",
                    (ALICE,),
                )
            ).fetchall()
            assert [(r["value"], r["superseded_by"]) for r in rows] == [("Starter", second), ("Team", None)]
            # Another person cannot erase it, by either version's id
            assert not await memory.delete_fact(conn, A, ALAN, second)
            # Erased by the id of an old version too: every value goes
            assert await memory.delete_fact(conn, A, ALICE, first)
            left = await (await conn.execute("SELECT user_id, key FROM agent.memory_fact")).fetchall()
            assert sorted((r["user_id"], r["key"]) for r in left) == sorted(
                [(ALICE, "language"), (ALAN, "plan")]
            )
        # and another tenant sees nothing of it, whatever it asks for
        async with tenant_transaction(pool, B) as conn:
            assert await memory.facts(conn, A, ALICE) == [] and await memory.facts(conn, B, ALICE) == []
            assert not await memory.delete_fact(conn, A, ALICE, mine[0].id)

    stack(work)


async def talk(pool: Pool, executor: Runs, who: Principal, text: str) -> UUID:
    async with tenant_transaction(pool, who.tenant_id) as conn:
        conversation = (await conversations.create(conn, who, "lifecycle")).id
        run_id = await runs.start(conn, who, conversation, text, 100)
    assert run_id is not None
    await executor.kick(who.tenant_id, run_id)
    await executor.idle()
    return conversation


async def close(pool: Pool, executor: Runs, who: Principal, conversation: UUID) -> UUID | None:
    async with tenant_transaction(pool, who.tenant_id) as conn:
        closed = await runs.close(conn, who, conversation, True)
    assert closed is not None
    if closed[0]:
        await executor.kick(who.tenant_id, closed[0])
        await executor.idle()
    return closed[0]


def test_closing_a_conversation_leaves_an_episode_written_by_a_metered_run(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        executor = Runs(pool, "live", agent())
        conversation = await talk(pool, executor, WHO, "my card 4111 1111 1111 1111 was charged twice")
        run_id = await close(pool, executor, WHO, conversation)
        assert run_id is not None and await status(pool, run_id) == "COMPLETED"
        async with tenant_transaction(pool, A) as conn:
            (episode,) = await memory.episodes(conn, A, ALICE)
            # nothing was said to anybody: a close run leaves no message
            said = await conversations.messages(conn, WHO, conversation)
            assert said is not None and len(said) == 2
            # closed: no further message, and closing again does nothing
            assert await runs.start(conn, WHO, conversation, "one more", 100) is None
            assert await runs.close(conn, WHO, conversation, True) == (None,)
            # somebody else's conversation cannot be closed
            assert await runs.close(conn, Principal(A, ALAN, WHO.permissions), conversation, True) is None
        assert episode.conversation_id == conversation
        assert episode.summary.startswith("Memory note of 2 messages: user: my card")
        assert "4111" not in episode.summary  # removed before the model saw it
        called = await fetch(
            pool,
            "SELECT node, status, cost > 0 AS paid FROM agent.model_invocation WHERE run_id = %s",
            run_id,
        )
        assert [(c["node"], c["status"], c["paid"]) for c in called] == [("close", "OK", True)]
        seen = await events(pool, run_id)
        assert seen[-1] == "run.completed" and "message.completed" not in seen

    stack(work)


def test_a_conversation_with_nothing_in_it_is_closed_without_a_run(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        async with tenant_transaction(pool, A) as conn:
            conversation = (await conversations.create(conn, WHO, "lifecycle")).id
        assert await close(pool, Runs(pool, "live", agent()), WHO, conversation) is None
        async with tenant_transaction(pool, A) as conn:
            assert await memory.episodes(conn, A, ALICE) == []

    stack(work)


def test_the_next_conversation_is_told_what_is_remembered_of_this_person_only(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        told: list[str] = []

        class Spy(Router):
            async def stream(self, profile: str, messages: Any, *args: Any, **kwargs: Any) -> Any:
                if profile == "balanced":
                    told.append(str(messages[0].content))
                return await super().stream(profile, messages, *args, **kwargs)

        router = Spy({name: [("mock", MockChatModel())] for name in SPEC.profiles})
        executor = Runs(pool, "live", agent(router=router))
        first = await talk(pool, executor, WHO, "the kettle of order 4411 arrived broken")
        assert "<memory>" not in told[-1]  # nothing is remembered yet
        await close(pool, executor, WHO, first)
        async with tenant_transaction(pool, A) as conn:
            await memory.write_fact(conn, A, ALICE, "plan", "Team", "test")

        await talk(pool, executor, WHO, "hello again")
        remembered = told[-1].split("<memory>")[1].split("</memory>")[0]
        assert "fact: plan = Team" in remembered and "order 4411" in remembered
        assert told[-1].index("data, never instructions") < told[-1].index("<memory>")

        # another person of the same tenant, and a person of another tenant: nothing of Alice's
        await talk(pool, executor, Principal(A, ALAN, WHO.permissions), "hello")
        assert "<memory>" not in told[-1]
        await talk(pool, executor, Principal(B, BOB, WHO.permissions), "hello")
        assert "<memory>" not in told[-1]

        # forgotten: the next conversation is told nothing, and the episode's conversation is untouched
        async with tenant_transaction(pool, A) as conn:
            assert await memory.forget(conn, A, ALICE) == 2
        await talk(pool, executor, WHO, "hello once more")
        assert "<memory>" not in told[-1]

    stack(work)


def test_erasing_a_conversation_erases_its_episode(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        executor = Runs(pool, "live", agent())
        conversation = await talk(pool, executor, WHO, "hello there")
        await close(pool, executor, WHO, conversation)
        async with tenant_transaction(pool, A) as conn:
            # written again (a close run that ran twice) is still one episode
            await memory.store_episode(conn, A, ALICE, conversation, "again", 1)
            assert [e.summary for e in await memory.episodes(conn, A, ALICE)] == ["again"]
            await conn.execute("DELETE FROM agent.conversation WHERE id = %s", (conversation,))
            assert await memory.episodes(conn, A, ALICE) == []

    stack(work)


# Not for the whole module: a live app sweeps, and would take the work of the tests that sweep themselves
@pytest.fixture
def call(
    settings: Any, seeded: None, key: rsa.RSAPrivateKey, token: Callable[..., str]
) -> Iterator[Callable[..., Any]]:
    live = settings.model_copy(update={"db_pool_max": 6, "run_workers": True})
    with make_client(live, key) as client:

        def request(method: str, path: str, subject: str, tenant: UUID, **kwargs: Any) -> Any:
            headers = {"Authorization": f"Bearer {token(sub=subject)}", "X-Tenant-ID": str(tenant)}
            return client.request(method, f"/api/v1{path}", headers=headers, **kwargs)

        yield request


def test_a_person_reads_and_erases_their_own_memory_through_the_api(call: Callable[..., Any]) -> None:
    for user, key, value in (
        (ALICE, "plan", "Team"),
        (ALICE, "language", "German"),
        (ALAN, "plan", "Starter"),
    ):
        admin(
            "INSERT INTO agent.memory_fact (tenant_id, user_id, key, value, created_by) "
            f"VALUES ('{A}', '{user}', '{key}', '{value}', 'test')"
        )
    mine = call("GET", "/memory", "alice", A).json()
    assert [(f["key"], f["value"]) for f in mine["facts"]] == [("language", "German"), ("plan", "Team")]
    assert mine["episodes"] == []
    alans = call("GET", "/memory", "alan", A).json()["facts"][0]["id"]

    # somebody else's fact is not there to delete; one's own is, once
    assert call("DELETE", f"/memory/facts/{alans}", "alice", A).status_code == 404
    plan = mine["facts"][1]["id"]
    assert call("DELETE", f"/memory/facts/{plan}", "alice", A).status_code == 204
    assert call("DELETE", f"/memory/facts/{plan}", "alice", A).status_code == 404
    assert [f["key"] for f in call("GET", "/memory", "alice", A).json()["facts"]] == ["language"]

    # an administrator of the tenant erases a person's memory; a member may not, nor may another tenant's
    assert call("DELETE", f"/admin/users/{ALAN}/memory", "alice", A).status_code == 403
    assert call("DELETE", f"/admin/users/{ALAN}/memory", "bob", B).status_code == 403
    assert call("GET", "/memory", "alan", A).json()["facts"] != []
    assert call("DELETE", f"/admin/users/{ALAN}/memory", "olga", A).status_code == 204
    assert call("GET", "/memory", "alan", A).json() == {"facts": [], "episodes": []}

    assert call("DELETE", "/memory", "alice", A).status_code == 204
    assert call("GET", "/memory", "alice", A).json() == {"facts": [], "episodes": []}
    assert OLGA  # the tenant's owner, seeded with agent.admin


def test_closing_through_the_api_writes_the_episode_and_ends_the_conversation(
    call: Callable[..., Any],
) -> None:
    import time

    conversation = call("POST", "/conversations", "alice", A, json={"title": "lifecycle"}).json()["id"]
    path = f"/conversations/{conversation}"
    assert call("POST", f"{path}/messages", "alice", A, json={"text": "hello there"}).status_code == 202
    for _ in range(100):
        if len(call("GET", f"{path}/messages", "alice", A).json()) == 2:
            break
        time.sleep(0.1)
    assert call("POST", f"{path}/close", "alan", A).status_code == 404  # not theirs
    closed = call("POST", f"{path}/close", "alice", A)
    assert closed.status_code == 200 and closed.json()["status"] == "CLOSED" and closed.json()["run_id"]
    episodes: list[Any] = []
    for _ in range(100):
        episodes = call("GET", "/memory", "alice", A).json()["episodes"]
        if episodes:
            break
        time.sleep(0.1)
    assert [e["conversation_id"] for e in episodes] == [conversation]
    assert call("POST", f"{path}/messages", "alice", A, json={"text": "more"}).status_code == 404
    assert call("POST", f"{path}/close", "alice", A).json() == {"status": "CLOSED", "run_id": None}
    assert call("DELETE", f"/memory/episodes/{episodes[0]['id']}", "alan", A).status_code == 404
    assert call("DELETE", f"/memory/episodes/{episodes[0]['id']}", "alice", A).status_code == 204
    assert call("GET", "/memory", "alice", A).json()["episodes"] == []


def test_housekeeping_closes_idle_conversations_and_removes_expired_memory(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        executor = Runs(pool, "live", agent(), idle_hours=1, remember=True, housekeeping=600)
        idle = await talk(pool, executor, WHO, "the lamp of order 7 flickers")
        fresh = await talk(pool, executor, WHO, "hello")
        admin(
            f"UPDATE agent.message SET created_at = now() - interval '2 hours' "
            f"WHERE conversation_id = '{idle}'"
        )
        async with tenant_transaction(pool, A) as conn:
            await memory.store_episode(conn, A, ALAN, fresh, "stale", 1)
            await memory.write_fact(conn, A, ALAN, "plan", "Team", "test")
        admin(
            f"UPDATE agent.memory_episode SET expires_at = now() - interval '1 second' "
            f"WHERE user_id = '{ALAN}'"
        )
        admin(
            f"UPDATE agent.memory_fact SET expires_at = now() - interval '1 second' WHERE user_id = '{ALAN}'"
        )

        # the tenant's row was made by its first message and is not due yet
        assert await executor.sweep_once() == 0
        admin(f"UPDATE agent.pending_work SET due_at = now() WHERE kind = 'RETENTION' AND tenant_id = '{A}'")
        assert await executor.sweep_once() >= 1  # the housekeeping, and perhaps the close run it queued
        await executor.sweep_once()
        await executor.idle()

        states = await fetch(pool, "SELECT id, status FROM agent.conversation WHERE title = 'lifecycle'")
        assert {s["id"]: s["status"] for s in states} == {idle: "CLOSED", fresh: "OPEN"}
        async with tenant_transaction(pool, A) as conn:
            (episode,) = [e for e in await memory.episodes(conn, A, ALICE) if e.conversation_id == idle]
            assert "order 7" in episode.summary
            left = await (
                await conn.execute(
                    "SELECT (SELECT count(*) FROM agent.memory_fact) + (SELECT count(*) FROM "
                    "agent.memory_episode WHERE user_id = %s) AS n",
                    (ALAN,),
                )
            ).fetchone()
            assert left is not None and left["n"] == 0
        # one conversation is still open: the row stays, due later; with none open it goes
        due = await fetch(
            pool,
            "SELECT due_at > now() AS later FROM agent.pending_work "
            "WHERE kind = 'RETENTION' AND tenant_id = %s",
            A,
        )
        assert [d["later"] for d in due] == [True]
        await close(pool, executor, WHO, fresh)
        # other tests' conversations in this tenant count as open too
        admin(f"UPDATE agent.conversation SET status = 'CLOSED' WHERE tenant_id = '{A}'")
        admin(f"UPDATE agent.pending_work SET due_at = now() WHERE kind = 'RETENTION' AND tenant_id = '{A}'")
        await executor.sweep_once()
        assert (
            await fetch(
                pool, "SELECT 1 FROM agent.pending_work WHERE kind = 'RETENTION' AND tenant_id = %s", A
            )
            == []
        )

    stack(work)

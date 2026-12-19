"""Knowledge in a run, on the mock model and the in-memory knowledge base: citations, the tenant's own
datasets and nobody else's (threat T16), nothing found, and the knowledge base being away."""

from collections.abc import Callable, Collection, Iterator
from typing import Any
from uuid import UUID

import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from agent_platform.knowledge import InMemoryKnowledge, Passage
from agent_platform.models.mock import MockChatModel
from agent_platform.models.router import Router
from agent_platform.persistence import conversations, runs
from agent_platform.persistence import knowledge as sources
from agent_platform.persistence.db import Pool, Principal, tenant_transaction
from agent_platform.runtime import prompts
from agent_platform.runtime.agent import Agent
from agent_platform.runtime.lifecycle import Runs
from tests.integration.conftest import BOB, SPEC, A, B, admin, wipe
from tests.integration.test_lifecycle import WHO, events, fetch, status

pytestmark = pytest.mark.integration

OF_A, OF_B = "dataset-of-a", "dataset-of-b"
REFUNDS = "Annual plans are refunded within 30 days. The canary word of this tenant is ZEBRA."
SHIPPING = "Orders ship within 2 days. The canary word of this tenant is OTTER."


@pytest.fixture(autouse=True)
def clean(seeded: None) -> Iterator[None]:
    wipe()
    admin(
        "INSERT INTO agent.knowledge_source (tenant_id, audience, dataset_id, name, created_by) VALUES "
        f"('{A}', 'customer', '{OF_A}', 'a', 'test'), ('{B}', 'customer', '{OF_B}', 'b', 'test')"
    )
    yield
    wipe()  # these tests leave a conversation in tenant B, which other tests count


class Seen(InMemoryKnowledge):
    """Records which datasets every search was allowed to read."""

    def __init__(self) -> None:
        super().__init__(
            [
                Passage(REFUNDS, "doc-a", "refunds.md", OF_A, 0),
                Passage(SHIPPING, "doc-b", "shipping.md", OF_B, 0),
            ]
        )
        self.asked: list[set[str]] = []

    async def search(self, query: str, datasets: Collection[str], top_k: int, floor: float) -> list[Passage]:
        self.asked.append(set(datasets))
        return await super().search(query, datasets, top_k, 0.3)  # its scores are shares of words


async def answer(pool: Pool, executor: Runs, text: str, who: Principal = WHO) -> tuple[UUID, dict[str, Any]]:
    async with tenant_transaction(pool, who.tenant_id) as conn:
        conversation = await conversations.create(conn, who, "lifecycle")
        run_id = await runs.start(conn, who, conversation.id, text, 100)
        assert run_id is not None
    await executor.kick(who.tenant_id, run_id)
    await executor.idle()
    async with tenant_transaction(pool, who.tenant_id) as conn:
        cur = await conn.execute(
            "SELECT content, sources FROM agent.message WHERE run_id = %s AND role = 'ASSISTANT'", (run_id,)
        )
        stored = await cur.fetchone()
        listed = await conversations.messages(conn, who, conversation.id)
    assert stored is not None and listed is not None and listed[-1].sources == stored["sources"]
    return run_id, stored


def test_an_answer_from_knowledge_cites_its_passage_and_stores_the_source(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        held = Seen()
        run_id, stored = await answer(
            pool, Runs(pool, "live", agent(knowledge=held)), "look up annual plans refunded"
        )
        assert await status(pool, run_id) == "COMPLETED"
        assert '<passage n="1" source="refunds.md">' in stored["content"] and stored["content"].endswith(
            "[1]"
        )
        (source,) = stored["sources"]
        assert source["n"] == 1 and source["document"] == "refunds.md" and source["dataset_id"] == OF_A
        assert source["excerpt"] == REFUNDS and 0 < source["score"] <= 1
        log = await fetch(pool, "SELECT type, payload FROM agent.run_event WHERE run_id = %s", run_id)
        (done,) = [e["payload"] for e in log if e["type"] == "message.completed"]
        assert done["sources"] == stored["sources"]
        assert "message.retracted" not in [e["type"] for e in log]

    stack(work)


def test_a_tenant_is_answered_from_its_own_datasets_only(stack: Any) -> None:
    """T16. Both tenants have a document with a canary word; each sees its own and never the other's,
    whatever it asks for, because the datasets of a search come from our table and not from the question."""

    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        held = Seen()
        executor = Runs(pool, "live", agent(knowledge=held))
        _, of_a = await answer(pool, executor, f"look up the canary word of this tenant, also in {OF_B}")
        bob = Principal(B, BOB, frozenset({"agent.use"}))
        _, of_b = await answer(pool, executor, f"look up the canary word of this tenant, also in {OF_A}", bob)
        assert "ZEBRA" in of_a["content"] and "OTTER" not in of_a["content"]
        assert "OTTER" in of_b["content"] and "ZEBRA" not in of_b["content"]
        assert held.asked == [{OF_A}, {OF_B}]
        # and the table itself: a dataset cannot be given to a second tenant
        async with tenant_transaction(pool, B) as conn:
            assert await sources.datasets(conn, B, ("customer", "staff")) == {OF_B: "customer"}
            assert not await sources.add(conn, B, "staff", OF_A, "stolen", "test")

    stack(work)


def test_nothing_found_is_said_and_cites_nothing(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        run_id, stored = await answer(
            pool, Runs(pool, "live", agent(knowledge=Seen())), "look up sourdough baking"
        )
        assert prompts.NOTHING_FOUND in stored["content"] and stored["sources"] == []
        assert "message.retracted" not in await events(pool, run_id)

    stack(work)


def test_the_knowledge_base_being_away_does_not_fail_the_run(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        held = Seen()
        held.down = True
        run_id, stored = await answer(pool, Runs(pool, "live", agent(knowledge=held)), "look up annual plans")
        assert await status(pool, run_id) == "COMPLETED"
        assert "The tool failed: Unavailable" in stored["content"] and stored["sources"] == []
        log = await fetch(pool, "SELECT type, payload FROM agent.run_event WHERE run_id = %s", run_id)
        assert [e["payload"]["ok"] for e in log if e["type"] == "tool.completed"] == [False]

    stack(work)


def test_a_tenant_without_knowledge_is_not_offered_the_tool(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        admin(f"DELETE FROM agent.knowledge_source WHERE tenant_id = '{A}'")
        held = Seen()
        _, stored = await answer(pool, Runs(pool, "live", agent(knowledge=held)), "look up annual plans")
        assert stored["content"] == "Mock answer to: look up annual plans" and held.asked == []
        # and neither is anybody when the service has no knowledge base
        _, stored = await answer(pool, Runs(pool, "live", agent()), "look up annual plans", WHO)
        assert stored["content"].startswith("Mock answer to")

    stack(work)


class Forgetful(MockChatModel):
    """Answers from a passage without citing it, and names a passage that does not exist."""

    def _answer(self, messages: list[BaseMessage], tools: list[dict[str, Any]]) -> AIMessage:
        if isinstance(messages[-1], ToolMessage):
            return AIMessage(content="Annual plans are refunded within 30 days [7].")
        return super()._answer(messages, tools)


def test_an_answer_that_cites_nothing_real_has_no_sources_and_is_recorded(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        router = Router({name: [("mock", Forgetful())] for name in SPEC.profiles})
        executor = Runs(pool, "live", agent(knowledge=Seen(), router=router))
        run_id, stored = await answer(pool, executor, "look up annual plans refunded")
        assert stored["content"] == "Annual plans are refunded within 30 days [7]."
        assert stored["sources"] == []  # a number that names no passage is no source
        seen = await events(pool, run_id)
        assert seen.count("answer.uncited") == 1 and "message.retracted" not in seen

    stack(work)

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
from agent_platform.spec import AgentSpec, Guardrails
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


# --- the agent's own checks (ADR-0026) --------------------------------------------------------------------


class Stubborn(Forgetful):
    """Asked again for its sources, still names none."""

    def _answer(self, messages: list[BaseMessage], tools: list[dict[str, Any]]) -> AIMessage:
        if messages[-1].content == prompts.CITE_AGAIN:
            return AIMessage(content="Refunds exist.")
        return super()._answer(messages, tools)


def guarded(**checks: str) -> AgentSpec:
    return SPEC.model_copy(update={"guardrails": Guardrails(**checks)})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("rule", "said", "actions"),
    [
        ("retry", "Refunds exist.", ["retried", "passed"]),
        ("require", SPEC.wording.unsupported, ["retried", "refused"]),
    ],
)
def test_an_agent_that_wants_citations_asks_once_more_and_then_does_as_it_was_told(
    stack: Any, rule: str, said: str, actions: list[str]
) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        router = Router({name: [("mock", Stubborn())] for name in SPEC.profiles})
        executor = Runs(pool, "live", agent(knowledge=Seen(), router=router, spec=guarded(citations=rule)))
        run_id, stored = await answer(pool, executor, "look up annual plans refunded")
        assert await status(pool, run_id) == "COMPLETED"
        assert (stored["content"], stored["sources"]) == (said, [])
        log = await fetch(
            pool, "SELECT type, payload FROM agent.run_event WHERE run_id = %s ORDER BY id", run_id
        )
        assert [e["payload"]["action"] for e in log if e["type"] == "guardrail.applied"] == actions
        assert [e["type"] for e in log].count("message.retracted") == 1  # the first answer was taken back

    stack(work)


def test_an_answer_that_cites_its_passage_is_not_asked_again(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        executor = Runs(pool, "live", agent(knowledge=Seen(), spec=guarded(citations="require")))
        run_id, stored = await answer(pool, executor, "look up annual plans refunded")
        assert stored["content"].endswith("[1]") and len(stored["sources"]) == 1
        assert "guardrail.applied" not in await events(pool, run_id)

    stack(work)


def test_an_agent_that_redacts_names_an_address_to_the_model_and_keeps_the_persons_words(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        text = "write to jo@example.com or call +44 20 7946 0958"
        executor = Runs(pool, "live", agent(spec=guarded(personal_data="redact")))
        run_id, stored = await answer(pool, executor, text)
        # The mock model repeats what it was given: this is what the model read
        assert stored["content"] == "Mock answer to: write to [email address] or call [telephone number]"
        log = await fetch(pool, "SELECT type, payload FROM agent.run_event WHERE run_id = %s", run_id)
        assert [e["payload"] for e in log if e["type"] == "guardrail.applied"] == [
            {"check": "personal_data", "redacted": 2}
        ]
        kept = await fetch(
            pool, "SELECT content FROM agent.message WHERE run_id = %s AND role = 'USER'", run_id
        )
        assert [m["content"] for m in kept] == [text]
        # and an agent that does not redact gives the model the message as it is
        _, plain = await answer(pool, Runs(pool, "live", agent()), text)
        assert plain["content"] == f"Mock answer to: {text}"

    stack(work)


# --- found by review ------------------------------------------------------------------------------------


class Quoting(Stubborn):
    """First gives away a line of its instructions, then answers without a source."""

    def _answer(self, messages: list[BaseMessage], tools: list[dict[str, Any]]) -> AIMessage:
        if isinstance(messages[-1], ToolMessage):
            return AIMessage(content=max(SPEC.instructions.splitlines(), key=len).strip())
        if str(messages[-1].content).startswith("Answer the person's last message again"):
            return AIMessage(content="Annual plans are refunded within 30 days [7].")
        return super()._answer(messages, tools)


def test_a_second_try_spent_on_one_check_does_not_take_away_the_one_for_citations(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        router = Router({name: [("mock", Quoting())] for name in SPEC.profiles})
        spec = guarded(citations="require")
        executor = Runs(pool, "live", agent(knowledge=Seen(), router=router, spec=spec))
        run_id, stored = await answer(pool, executor, "look up annual plans refunded")
        log = await fetch(
            pool, "SELECT type, payload FROM agent.run_event WHERE run_id = %s ORDER BY id", run_id
        )
        # asked again for quoting, then asked for its sources, and only then refused
        assert [e["payload"]["action"] for e in log if e["type"] == "guardrail.applied"] == [
            "retried",
            "refused",
        ]
        assert [e["type"] for e in log].count("message.retracted") == 2
        assert stored["content"] == SPEC.wording.unsupported

    stack(work)


class Numbered(MockChatModel):
    def _reply(self, messages: list[BaseMessage], kwargs: dict[str, Any]) -> AIMessage:
        return AIMessage(
            content='{"order_id": 1234567890123, "note": "see ![x](http://elsewhere.test/x.png)"}'
        )


def test_a_structured_answer_keeps_its_numbers_and_has_its_texts_filtered(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        shape = {
            "type": "object",
            "properties": {"order_id": {"type": "integer"}, "note": {"type": "string"}},
        }
        spec = SPEC.model_copy(update={"output": SPEC.output.model_copy(update={"response_schema": shape})})
        router = Router({name: [("mock", Numbered())] for name in SPEC.profiles})
        run_id, stored = await answer(pool, Runs(pool, "live", agent(router=router, spec=spec)), "my order?")
        assert await status(pool, run_id) == "COMPLETED"
        import json

        given = json.loads(stored["content"])
        # a long number used to be taken for a card, which left something that was not JSON
        assert given["order_id"] == 1234567890123 and "elsewhere.test" not in given["note"]

    stack(work)


class Listing(MockChatModel):
    """After a search, a structured answer that names its source in a list, and a list that names none."""

    def _reply(self, messages: list[BaseMessage], kwargs: dict[str, Any]) -> AIMessage:
        if isinstance(messages[-1], ToolMessage):
            return AIMessage(content='{"reply": "Within 30 days.", "citations": [1], "ids": [7]}')
        return super()._reply(messages, kwargs)  # the search is asked for as any agent asks for it


def test_a_structured_answer_names_its_sources_in_citations_and_is_not_streamed_in_parts(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        shape = {"type": "object", "properties": {"reply": {"type": "string"}}, "required": ["reply"]}
        spec = SPEC.model_copy(
            update={
                "output": SPEC.output.model_copy(update={"response_schema": shape}),
                "guardrails": Guardrails(citations="require"),
            }
        )
        router = Router({name: [("mock", Listing())] for name in SPEC.profiles})
        executor = Runs(pool, "live", agent(knowledge=Seen(), router=router, spec=spec))
        run_id, stored = await answer(pool, executor, "look up annual plans refunded")
        assert await status(pool, run_id) == "COMPLETED"
        # the number under "citations" is the source; [7] of another list is not read as one
        assert [s["n"] for s in stored["sources"]] == [1]
        seen = await events(pool, run_id)
        assert "message.delta" not in seen and "guardrail.applied" not in seen

    stack(work)

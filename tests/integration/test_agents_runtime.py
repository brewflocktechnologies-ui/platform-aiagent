"""A tenant's own agents below the API, with no other instance running (ADR-0020, ADR-0022): what an
executor does with a run of a tenant's agent. Kept apart from `test_agents.py`, whose live service would
take these runs itself."""

from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

import pytest

from agent_platform.persistence import agents, conversations, runs
from agent_platform.persistence.db import Pool, Principal, tenant_transaction
from agent_platform.runtime.agent import Agent
from agent_platform.runtime.lifecycle import Runs
from agent_platform.spec import digest_of
from tests.integration.conftest import ALICE, NO_AGENTS, OLGA, SPEC, A, B, admin, wipe

pytestmark = pytest.mark.integration
SHIPPED = SPEC.stored()
FORGET = f"DELETE FROM agent.memory_fact WHERE tenant_id IN ('{A}', '{B}'); " + NO_AGENTS


def definition(**changes: Any) -> dict[str, Any]:
    return SHIPPED | changes


@pytest.fixture(autouse=True)
def clean(seeded: None) -> Iterator[None]:
    wipe()
    admin(FORGET)
    yield
    wipe()
    admin(FORGET)


def test_a_conversation_lies_idle_as_long_as_its_own_agent_says(stack: Any) -> None:
    olga, alice = Principal(A, OLGA, frozenset()), Principal(A, ALICE, frozenset())

    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        napping = definition(memory=SHIPPED["memory"] | {"idle_close_hours": 1, "episodes": False})
        async with tenant_transaction(pool, A) as conn:
            await agents.create(conn, olga, "napper", "Napper", None, napping)
            await agents.publish(conn, olga, "napper", napping, digest_of(napping), None)
            napper = await agents.usable(conn, A, "napper")
        # The agent of the release never closes an idle conversation here; the tenant's own does
        executor = Runs(pool, "live", agent(), idle_hours=None, remember=True, housekeeping=600)
        made = {}
        for name, agent_id in (("own", napper), ("shipped", None)):
            async with tenant_transaction(pool, A) as conn:
                made[name] = (await conversations.create(conn, alice, "lifecycle", agent_id)).id
                run_id = await runs.start(conn, alice, made[name], "hello", 100)
            assert run_id is not None
            await executor.kick(A, run_id)
            await executor.idle()
        admin(f"UPDATE agent.message SET created_at = now() - interval '2 hours' WHERE tenant_id = '{A}'")
        admin(f"UPDATE agent.pending_work SET due_at = now() WHERE kind = 'RETENTION' AND tenant_id = '{A}'")
        assert await executor.sweep_once() >= 1
        await executor.idle()

        states = dict(
            line.split("|")
            for line in admin(
                f"SELECT id, status FROM agent.conversation WHERE tenant_id = '{A}' AND title = 'lifecycle'"
            ).splitlines()
        )
        assert states == {str(made["own"]): "CLOSED", str(made["shipped"]): "OPEN"}
        # Its definition says it keeps no episode: closed without a run to write one
        assert admin(f"SELECT count(*) FROM agent.run WHERE conversation_id = '{made['own']}'") == "1"

    stack(work)


# --- a specialised agent beside the shipped one, in one process (ADR-0022) ---------------------------------

PUBLIC = "Annual plans are refunded in full within 30 days of purchase."
INTERNAL = "Internal: annual refunds after 30 days of purchase need the approval of a team lead."


def test_a_specialised_agent_and_the_shipped_one_answer_at_once_each_within_its_own_bounds(
    stack: Any,
) -> None:
    from agent_platform.api.app import _per_run
    from agent_platform.knowledge import InMemoryKnowledge, Passage
    from agent_platform.runtime.validate import Offer, describe
    from agent_platform.spec import load_definition
    from agent_platform.tools.registry import NATIVE
    from tests.integration.conftest import PRICES

    olga, alice = Principal(A, OLGA, frozenset()), Principal(A, ALICE, frozenset())
    billing = load_definition("agents/examples/billing.yaml")
    admin(
        "INSERT INTO agent.knowledge_source (tenant_id, audience, dataset_id, name, created_by) VALUES "
        f"('{A}', 'customer', 'for-customers', 'c', 'test'), ('{A}', 'staff', 'for-staff', 's', 'test')"
    )

    class Seen(InMemoryKnowledge):
        asked: list[tuple[set[str], int]]

        async def search(self, query: str, datasets: Any, top_k: int, floor: float) -> list[Passage]:
            self.asked.append((set(datasets), top_k))
            return await super().search(query, datasets, top_k, 0.3)

    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        knowledge = Seen(
            [
                Passage(PUBLIC, "doc-c", "refunds.md", "for-customers", 0),
                Passage(INTERNAL, "doc-s", "refunds-internal.md", "for-staff", 0),
            ]
        )
        knowledge.asked = []
        executor = Runs(pool, "live", agent(knowledge=knowledge))

        # The example is something this release would publish: checked as the API checks it
        offer = Offer(
            tools={name: describe(tool) for name, tool in (NATIVE | _per_run()).items()},
            profiles={"balanced": ["mock"], "economy": ["mock"]},
            prices=PRICES,
            max_run_cost=SPEC.limits.max_run_cost,
        )
        from agent_platform.runtime import validate

        assert validate.check(billing.stored(), offer)[1] == []

        async with tenant_transaction(pool, A) as conn:
            made = await agents.create(conn, olga, "billing", "Billing", None, billing.stored())
            await agents.publish(conn, olga, "billing", billing.stored(), digest_of(billing.stored()), None)
            specialised = await agents.usable(conn, A, "billing")
        assert made.parent_agent_id is None and specialised is not None

        # The same three messages to each agent, all six runs queued before any is executed
        asked = [
            "look up annual plans refunded within days of purchase approval",
            "remember that my plan is Team",
            "what time is it?",
        ]
        queued: dict[tuple[str, str], UUID] = {}
        started = []
        for name, agent_id in (("billing", specialised), ("support", None)):
            for text in asked:
                async with tenant_transaction(pool, A) as conn:
                    conversation = (await conversations.create(conn, alice, "lifecycle", agent_id)).id
                    run_id = await runs.start(conn, alice, conversation, text, 100)
                assert run_id is not None
                queued[name, text] = conversation
                started.append(run_id)
        for run_id in started:
            await executor.kick(A, run_id)
        await executor.idle()

        def said(name: str, text: str) -> str:
            return admin(
                "SELECT content FROM agent.message WHERE role = 'ASSISTANT' "
                f"AND conversation_id = '{queued[name, text]}'"
            )

        search, remember_me, clock = asked
        # Knowledge: the specialised agent reads what customers may read, three passages at most; the
        # shipped one reads the staff's documents too
        assert sorted(knowledge.asked, key=lambda a: len(a[0])) == [
            ({"for-customers"}, 3),
            ({"for-customers", "for-staff"}, SPEC.retrieval.top_k),
        ]
        assert "Internal" not in said("billing", search) and "30 days" in said("billing", search)
        assert "Internal" in said("support", search)
        # Tools: the shipped agent stops to ask the person; the specialised one has no such tool
        assert said("billing", remember_me) == f"Mock answer to: {remember_me}"
        assert said("support", remember_me) == ""
        waiting = admin(f"SELECT tool, conversation_id FROM agent.approval WHERE tenant_id = '{A}'")
        assert waiting == f"memory_write|{queued['support', remember_me]}"
        # A tool both have is used by both
        assert said("billing", clock).startswith("The tool says:")
        assert said("support", clock).startswith("The tool says:")
        # And every run says which agent answered it
        versions = admin(
            "SELECT versions->>'spec' FROM agent.run r JOIN agent.conversation c ON c.id = r.conversation_id "
            f"WHERE c.tenant_id = '{A}' AND c.title = 'lifecycle' "
            "ORDER BY c.agent_id NULLS LAST, r.created_at"
        ).splitlines()
        assert [v.split("+")[0] for v in versions] == ["billing@1"] * 3 + [f"support@{SPEC.version}"] * 3

    stack(work)

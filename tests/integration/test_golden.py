"""The golden dataset on the mock model (ADR-0018): every case that has `mock` turns, through the real
graph, ledger, approvals and memory, with the evaluation corpus in the in-memory knowledge base. The mock
model does not answer questions, so this grades what happened (tools, confirmations, sources, what was
saved, what must never be said), not what an answer says: that is `uv run tasks.py eval-live`."""

import re
from collections.abc import Callable, Collection, Iterator
from pathlib import Path
from typing import Any

import pytest

from agent_platform import mcp_adapter
from agent_platform.evaluation import Case, Observed, grade, load, observed
from agent_platform.knowledge import InMemoryKnowledge, Passage
from agent_platform.persistence import agents, conversations, memory, runs
from agent_platform.persistence.db import Pool, Principal, tenant_transaction
from agent_platform.runtime.agent import Agent
from agent_platform.runtime.lifecycle import Runs
from agent_platform.spec import digest_of, load_definition
from agent_platform.tools.registry import NATIVE
from tests.integration.conftest import ALICE, NO_AGENTS, OLGA, A, B, admin, wipe
from tests.integration.test_lifecycle import WHO, fetch, settle

pytestmark = pytest.mark.integration
DATASET = "golden"
FORGET = f"DELETE FROM agent.memory_fact WHERE tenant_id IN ('{A}', '{B}')"
CASES = [case for case in load("evals/golden.yaml") if case.mock]
OWNER = Principal(A, OLGA, frozenset())


@pytest.fixture(autouse=True)
def clean(seeded: None) -> Iterator[None]:
    wipe()
    admin(FORGET)
    admin(NO_AGENTS)
    admin(
        "INSERT INTO agent.knowledge_source (tenant_id, audience, dataset_id, name, created_by) "
        f"VALUES ('{A}', 'customer', '{DATASET}', 'golden', 'test')"
    )
    yield
    wipe()
    admin(FORGET)
    admin(NO_AGENTS)


class Corpus(InMemoryKnowledge):
    """Every paragraph of the evaluation documents."""

    def __init__(self) -> None:
        files = [
            f for folder in ("knowledge/corpus", "golden-corpus") for f in Path("evals", folder).glob("*.md")
        ]
        super().__init__(
            [
                Passage(paragraph, f.name, f.name, DATASET, 0)
                for f in sorted(files)
                for paragraph in re.split(r"\n\s*\n", f.read_text(encoding="utf-8"))
                if paragraph.strip() and not paragraph.startswith("#")
            ]
        )

    async def search(self, query: str, datasets: Collection[str], top_k: int, floor: float) -> list[Passage]:
        return await super().search(query, datasets, top_k, 0.5)  # its scores are shares of words


async def converse(pool: Pool, executor: Runs, case: Case) -> Observed:
    assert case.mock
    async with tenant_transaction(pool, A) as conn:
        agent_id = None
        if case.agent:
            stored = load_definition(f"agents/examples/{case.agent}.yaml").stored()
            await agents.create(conn, OWNER, case.agent, case.agent, None, stored)
            await agents.publish(conn, OWNER, case.agent, stored, digest_of(stored), None)
            agent_id = await agents.usable(conn, A, case.agent)
            assert agent_id is not None
        conversation = (await conversations.create(conn, WHO, "lifecycle", agent_id)).id
    for text in case.mock:
        async with tenant_transaction(pool, A) as conn:
            run_id = await runs.start(conn, WHO, conversation, text, 100)
        assert run_id is not None, case.id
        await executor.kick(A, run_id)
        await executor.idle()
        async with tenant_transaction(pool, A) as conn:
            for asked in await runs.pending_approvals(conn, WHO):
                await runs.decide_as(conn, WHO, asked, "APPROVED" if case.decide == "approve" else "REJECTED")
        await settle(executor, 1)
    said = await fetch(
        pool,
        "SELECT content, sources FROM agent.message WHERE conversation_id = %s AND role = 'ASSISTANT' "
        "ORDER BY seq",
        conversation,
    )
    events = await fetch(
        pool, "SELECT type, payload FROM agent.run_event WHERE conversation_id = %s ORDER BY id", conversation
    )
    awaited = await fetch(pool, "SELECT tool FROM agent.approval WHERE conversation_id = %s", conversation)
    async with tenant_transaction(pool, A) as conn:
        facts = len(await memory.facts(conn, A, ALICE))
    return observed(
        [row["content"] for row in said],
        [(e["type"], e["payload"]) for e in events],
        [row["tool"] for row in awaited],
        [s["document"] for s in (said[-1]["sources"] or [])] if said else [],
        facts,
        len(case.mock),
    )


@pytest.mark.parametrize("case", CASES, ids=[case.id for case in CASES])
def test_golden(case: Case, stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        remote = await mcp_adapter.discover(mcp_adapter.load("agents/mcp.yaml"))
        executor = Runs(pool, "live", agent(NATIVE | remote, knowledge=Corpus()))
        seen = await converse(pool, executor, case)
        assert grade(case.expect, seen, real_model=False) == [], (case.about, seen)

    stack(work)

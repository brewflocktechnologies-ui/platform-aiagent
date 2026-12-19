"""One executing segment of a run: the graph, on the run's own checkpoint thread, until it ends or pauses."""

from decimal import Decimal
from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.types import Command

from agent_platform.cost import Prices
from agent_platform.models.router import Router
from agent_platform.observability import tracing
from agent_platform.persistence import conversations, runs
from agent_platform.persistence.checkpoints import checkpointer
from agent_platform.persistence.db import Pool
from agent_platform.runtime import prompts
from agent_platform.runtime.graph import Cancelled, Deps, State, build
from agent_platform.runtime.lifecycle import Outcome, Segment
from agent_platform.spec import AgentSpec
from agent_platform.tools.registry import Tool


class Agent:
    def __init__(
        self,
        pool: Pool,
        checkpoints: Pool,
        spec: AgentSpec,
        router: Router,
        tools: dict[str, Tool],
        prices: Prices,
        budgets: dict[str, Decimal],
    ) -> None:
        self._pool, self._checkpoints, self._spec, self._router, self._tools = (
            pool,
            checkpoints,
            spec,
            router,
            tools,
        )
        self._prices, self._budgets = prices, budgets

    async def __call__(self, segment: Segment) -> Outcome:
        mine = segment.claim
        with tracing.run(
            mine.run_id,
            user_id=mine.user_id,
            conversation_id=mine.conversation_id,
            version=self._spec.pinned,
            tenant_id=mine.tenant_id,
            attempt=mine.epoch,
        ):
            return await self._segment(segment)

    async def _segment(self, segment: Segment) -> Outcome:
        mine = segment.claim
        deps = Deps(self._spec, self._router, self._tools, segment, self._pool, self._prices, self._budgets)
        async with checkpointer(self._checkpoints, mine.tenant_id, mine) as saver:
            graph = build(deps).compile(checkpointer=saver)
            config: Any = {"configurable": {"thread_id": str(mine.run_id)}}
            snapshot = await graph.aget_state(config)
            given: State | Command[Any] | None
            if not snapshot.values:
                given = await self._first_input(segment)
            elif any(task.interrupts for task in snapshot.tasks):
                given = Command(resume=True)  # the decisions are read from the approval rows
            else:
                given = None  # an executor died mid-run: go on from the last checkpoint
            try:
                # "sync": a step's checkpoint is stored before the next step starts
                state = (
                    snapshot.values
                    if given is None and not snapshot.next
                    else await graph.ainvoke(given, config, durability="sync")
                )
            except Cancelled:
                return Outcome("cancelled")
        if state.get("__interrupt__"):
            return Outcome("paused")
        if state.get("outcome") == "failed":
            return Outcome("failed", reason=state.get("reason"))
        return Outcome("completed", text=state.get("answer", ""), reason=state.get("reason"))

    async def _first_input(self, segment: Segment) -> State:
        mine = segment.claim
        async with segment.write() as conn:
            await runs.pin(
                conn,
                mine,
                {"spec": self._spec.pinned, "prices": self._prices.version, "prompts": prompts.VERSION},
            )
            # The person's new message is the last row: it was stored when the run was created
            past = await conversations.history(
                conn, mine.tenant_id, mine.conversation_id, self._spec.limits.history_messages + 1
            )
        messages: list[AnyMessage] = [
            HumanMessage(content=text, id=str(uuid4()))
            if role == "USER"
            else AIMessage(content=text, id=str(uuid4()))
            for role, text in past
        ]
        return {"messages": messages}

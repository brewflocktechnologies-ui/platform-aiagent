"""One executing segment of a run: the graph, on the run's own checkpoint thread, until it ends or pauses."""

import asyncio
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.types import Command
from pydantic import BaseModel

from agent_platform.cost import Prices, Unpriced
from agent_platform.knowledge import Knowledge
from agent_platform.models.metering import Meter
from agent_platform.models.router import ModelUnavailable, Router
from agent_platform.observability import tracing
from agent_platform.persistence import conversations, credentials, memory, runs
from agent_platform.persistence import knowledge as sources
from agent_platform.persistence.checkpoints import checkpointer
from agent_platform.persistence.db import Pool, tenant_transaction
from agent_platform.persistence.ledger import BudgetExceeded
from agent_platform.persistence.runs import Claim
from agent_platform.runtime import prompts, remember, retrieval
from agent_platform.runtime.graph import (
    TIME_LIMIT,
    Cancelled,
    Deps,
    State,
    _guarded,
    build,
    recursion_limit,
)
from agent_platform.runtime.lifecycle import Outcome, Segment
from agent_platform.runtime.specs import Specs
from agent_platform.safety import SECRETS, without_rules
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
        knowledge: Knowledge | None = None,
    ) -> None:
        """`spec` is the agent the release ships with: it answers every run that names no version of a
        tenant's own agent (ADR-0020)."""
        self._pool, self._checkpoints, self._router, self._tools = pool, checkpoints, router, tools
        self._specs = Specs(pool, spec)
        self._prices, self._budgets, self._knowledge = prices, budgets, knowledge

    def arguments(self, tool: str) -> type[BaseModel] | None:
        """The shape of a tool's arguments, for whoever edits a call before approving it."""
        made_per_run: dict[str, type[BaseModel]] = {
            retrieval.NAME: retrieval.Query,
            remember.NAME: remember.Fact,
        }
        known = self._tools.get(tool)
        return known.arguments if known else made_per_run.get(tool)

    async def __call__(self, segment: Segment) -> Outcome:
        mine = segment.claim
        # The version the run was queued with: the same on every attempt and after every approval
        spec = await self._specs.of(mine.tenant_id, mine.agent_version_id)
        with tracing.run(
            mine.run_id,
            user_id=mine.user_id,
            conversation_id=mine.conversation_id,
            version=spec.pinned,
            tenant_id=mine.tenant_id,
            attempt=mine.epoch,
            agent=spec.name,
        ):
            return await (
                self._close(segment, spec) if mine.kind == "CLOSE" else self._segment(segment, spec)
            )

    async def _close(self, segment: Segment, spec: AgentSpec) -> Outcome:
        """The run of a closed conversation: one metered call of the cheapest model writes its episode.
        It runs again from its start after a crash, and then replaces what the first attempt stored."""
        mine = segment.claim
        async with segment.write() as conn:
            await runs.pin(
                conn, mine, {"spec": spec.pinned, "prices": self._prices.version, "prompts": prompts.VERSION}
            )
            turns = await conversations.history(conn, mine.tenant_id, mine.conversation_id, 40)
        clean = [(role, _guarded(text, spec.guardrails)[:1500]) for role, text in turns]
        limits = self._budgets | {"RUN": spec.limits.max_run_cost}
        meter = Meter(segment.write, mine, "close", 0, self._prices, limits)

        async def unseen(_text: str) -> bool:
            return False  # shown to nobody: a break mid-way can be tried again

        try:
            # ponytail: the limit of one attempt. A close run starts again after a crash and keeps no
            # count of its own; it is one model call, recovered a bounded number of times
            async with asyncio.timeout(spec.limits.max_run_seconds):
                note, _ = await self._router.stream(
                    spec.triage_profile,
                    prompts.episode(clean),
                    [],
                    300,
                    unseen,
                    meter,
                    keys=await self._keys(mine),
                )
        except TimeoutError:
            return Outcome("failed", reason=TIME_LIMIT)
        except BudgetExceeded as refused:
            return Outcome("failed", reason=f"budget: {refused.scope.lower()}")
        except ModelUnavailable, Unpriced:
            return Outcome("failed", reason="model unavailable")
        summary = without_rules(SECRETS.sub("[removed]", " ".join(note.text.split())))[:1200]
        if summary:
            async with segment.write() as conn:
                await memory.store_episode(
                    conn,
                    mine.tenant_id,
                    mine.user_id,
                    mine.conversation_id,
                    summary,
                    spec.memory.episode_days,
                )
        return Outcome("completed", message=False)

    async def _keys(self, mine: Claim) -> tuple[UUID, frozenset[str]] | None:
        """Read for every segment: a key given or taken back counts from the next one."""
        if not self._router.keyed:
            return None
        async with tenant_transaction(self._pool, mine.tenant_id) as conn:
            return mine.tenant_id, await credentials.own(conn, mine.tenant_id)

    async def _segment(self, segment: Segment, spec: AgentSpec) -> Outcome:
        mine = segment.claim
        tools = self._tools
        if self._knowledge is not None and retrieval.NAME in spec.tools:
            async with tenant_transaction(self._pool, mine.tenant_id) as conn:
                # Whose documents this agent reads is in its definition (ADR-0022).
                # ponytail: every caller today is one of the tenant's own people. A customer-facing caller
                # (the chat widget) must be held to ("customer",) whatever the agent says, when it exists
                datasets = await sources.datasets(
                    conn, mine.tenant_id, spec.retrieval.audiences, self._knowledge.provider
                )
            if datasets:  # a tenant without knowledge is not offered the tool
                tool = retrieval.search_tool(self._knowledge, set(datasets), spec.retrieval)
                tools = tools | {tool.name: tool}
        if remember.NAME in spec.tools:
            tools = tools | {remember.NAME: remember.write_tool(mine.tenant_id, mine.user_id)}
        keys = await self._keys(mine)
        deps = Deps(spec, self._router, tools, segment, self._pool, self._prices, self._budgets, keys)
        async with checkpointer(self._checkpoints, mine.tenant_id, mine) as saver:
            graph = build(deps).compile(checkpointer=saver)
            config: Any = {
                "configurable": {"thread_id": str(mine.run_id)},
                "recursion_limit": recursion_limit(spec.limits),
            }
            snapshot = await graph.aget_state(config)
            # What the run's steps have taken so far is in its checkpoint, whoever executed them: this
            # segment gets the rest. Time spent waiting for a decision is in no step, so it is not counted.
            # ponytail: a step an executor died in is counted from its start again; at most a step's own
            # time, as often as a run is recovered
            left = spec.limits.max_run_seconds - snapshot.values.get("spent_ms", 0) / 1000
            given: State | Command[Any] | None
            if not snapshot.values:
                given = await self._first_input(segment, spec)
            elif any(task.interrupts for task in snapshot.tasks):
                given = Command(resume=True)  # the decisions are read from the approval rows
            else:
                given = None  # an executor died mid-run: go on from the last checkpoint
            try:
                async with asyncio.timeout(max(left, 0)) as clock:
                    # "sync": a step's checkpoint is stored before the next step starts
                    state = (
                        snapshot.values
                        if given is None and not snapshot.next
                        else await graph.ainvoke(given, config, durability="sync")
                    )
            except Cancelled:
                return Outcome("cancelled")
            except TimeoutError:
                if not clock.expired():  # a timeout of something inside, not the run's
                    raise
                # Cut where it was: a change a tool was making is rolled back with its transaction, and a
                # model call in flight is charged in full by the reaper, as after a crash
                return Outcome("failed", reason=TIME_LIMIT)
        if state.get("__interrupt__"):
            return Outcome("paused")
        if state.get("outcome") == "failed":
            return Outcome("failed", reason=state.get("reason"))
        return Outcome(
            "completed",
            text=state.get("answer", ""),
            reason=state.get("reason"),
            sources=state.get("sources", []),
        )

    async def _first_input(self, segment: Segment, spec: AgentSpec) -> State:
        mine = segment.claim
        async with segment.write() as conn:
            await runs.pin(
                conn,
                mine,
                {"spec": spec.pinned, "prices": self._prices.version, "prompts": prompts.VERSION},
            )
            # The person's new message is the last row: it was stored when the run was created
            past = await conversations.history(
                conn, mine.tenant_id, mine.conversation_id, spec.limits.history_messages + 1
            )
        messages: list[AnyMessage] = [
            HumanMessage(content=text, id=str(uuid4()))
            if role == "USER"
            else AIMessage(content=text, id=str(uuid4()))
            for role, text in past
        ]
        return {"messages": messages}

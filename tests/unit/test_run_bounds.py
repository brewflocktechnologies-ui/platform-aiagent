"""What bounds a run, with no database behind it: its time, its steps, what of an earlier turn a model is
given, how often an approval counts, and the stop for the whole release. The graph and the agent are the
real ones; the checkpoints are in memory, the model is a script, and what the persistence functions would
read or write is kept in a `World`."""

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from langchain_core.messages import AIMessage, BaseMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError

from agent_platform.cost import load_prices
from agent_platform.models.router import Attempt, Router
from agent_platform.persistence import conversations, ledger, memory, runs
from agent_platform.persistence.db import Conn, Pool
from agent_platform.persistence.runs import Claim, Work
from agent_platform.runtime import agent as agent_module
from agent_platform.runtime import graph as graph_module
from agent_platform.runtime import lifecycle
from agent_platform.runtime.agent import Agent
from agent_platform.runtime.graph import LIMIT, TIME_LIMIT, recursion_limit
from agent_platform.runtime.lifecycle import Outcome, Runs, Segment
from agent_platform.spec import AgentSpec, Limits, load_spec
from agent_platform.tools.registry import NoArguments, Tool
from tests.conftest import make_client, make_settings

SPEC = load_spec("agents/support.yaml")
PRICES = load_prices("agents/prices.yaml")
TENANT = UUID("00000000-0000-4000-8000-aaaaaaaa0001")
NO_POOL = cast("Pool", None)


def limited(**limits: Any) -> AgentSpec:
    return SPEC.model_copy(update={"limits": SPEC.limits.model_copy(update=limits)})


def calling(tool: str, call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": tool, "args": {}, "id": call_id, "type": "tool_call"}])


class Scripted:
    """The model: says what it was told to say, in order, each after `delay` seconds, and keeps what it
    was given to read."""

    keyed = False

    def __init__(self, *replies: AIMessage, delay: float = 0) -> None:
        self.replies, self.delay = list(replies), delay
        self.read: list[list[BaseMessage]] = []

    async def stream(
        self, _profile: str, messages: list[BaseMessage], *_args: Any, **_kwargs: Any
    ) -> tuple[AIMessage, list[Attempt]]:
        self.read.append(messages)
        await asyncio.sleep(self.delay)
        return self.replies.pop(0), [Attempt("mock", 1, True, 0, usage={"total_tokens": 1})]

    def said_to_it(self) -> str:
        return "\n".join(str(m.content) for messages in self.read for m in messages)


class Quiet(Segment):
    """An executor's hold on a run that is in no database: its writes go nowhere."""

    def __init__(self) -> None:
        super().__init__(NO_POOL, Claim(uuid4(), TENANT, uuid4(), uuid4(), 1))
        self.events: list[str] = []

    @asynccontextmanager
    async def write(self) -> AsyncIterator[Conn]:
        yield cast("Conn", None)

    async def emit(self, kind: str, payload: dict[str, Any] | None = None) -> None:
        self.events.append(kind)


class World:
    """What the database would hold: the conversation so far, the checkpoints, and the approvals, kept as
    `persistence.runs` keeps them (bound to the action's hash, used once)."""

    def __init__(self) -> None:
        self.history: list[tuple[str, str]] = [("USER", "hello")]
        self.saver = InMemorySaver()
        self.approvals: dict[str, dict[str, Any]] = {}

    def approve(self) -> None:
        for approval in self.approvals.values():
            approval["status"] = "APPROVED"

    def agent(self, model: Scripted, spec: AgentSpec = SPEC, tools: dict[str, Tool] | None = None) -> Agent:
        """A new one for every segment, as another instance would make it: nothing is carried in memory."""
        budgets = {"USER": Decimal(1000), "TENANT": Decimal(1000)}
        return Agent(NO_POOL, NO_POOL, spec, cast("Router", model), tools or {}, PRICES, budgets)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    held = World()

    @asynccontextmanager
    async def nowhere(*_args: Any, **_kwargs: Any) -> AsyncIterator[None]:
        yield None

    @asynccontextmanager
    async def saved(*_args: Any, **_kwargs: Any) -> AsyncIterator[InMemorySaver]:
        yield held.saver

    def answers(value: Any) -> Callable[..., Any]:
        async def answer(*_args: Any, **_kwargs: Any) -> Any:
            return value() if callable(value) else value

        return answer

    async def request_approval(
        _conn: Any, _mine: Claim, call_id: str, tool: str, arguments: Any, digest: str, *_rest: Any
    ) -> None:
        held.approvals.setdefault(
            call_id, {"status": "PENDING", "arguments": arguments, "hash": digest, "used": False}
        )

    async def consume(_conn: Any, _mine: Claim, call_id: str, digest: str) -> bool:
        found = held.approvals.get(call_id)
        if found is None or found["status"] != "APPROVED" or found["used"] or found["hash"] != digest:
            return False
        found["used"] = True
        return True

    monkeypatch.setattr(graph_module, "tenant_transaction", nowhere)
    monkeypatch.setattr(agent_module, "checkpointer", saved)
    monkeypatch.setattr(conversations, "history", answers(lambda: list(held.history)))
    monkeypatch.setattr(conversations, "unsummarised", answers(("", [], 0)))
    monkeypatch.setattr(memory, "facts", answers([]))
    monkeypatch.setattr(memory, "episodes", answers([]))
    monkeypatch.setattr(ledger, "over_soft", answers([]))
    monkeypatch.setattr(runs, "pin", answers(None))
    monkeypatch.setattr(runs, "emit", answers(None))
    monkeypatch.setattr(runs, "approvals_of", answers(lambda: dict(held.approvals)))
    monkeypatch.setattr(runs, "request_approval", request_approval)
    monkeypatch.setattr(runs, "consume", consume)
    return held


# --- how long a run may execute (limits.max_run_seconds) ----------------------------------------------------


def test_the_time_a_run_may_execute_is_a_bounded_limit_of_its_agent() -> None:
    assert SPEC.limits.max_run_seconds == 300  # what a definition gets that says nothing
    for refused in (0, 3601):
        with pytest.raises(ValueError, match="max_run_seconds"):
            Limits.model_validate(SPEC.limits.model_dump() | {"max_run_seconds": refused})


def test_a_run_that_executes_for_longer_than_its_limit_fails_with_a_stable_reason(world: World) -> None:
    stuck = Scripted(AIMessage(content="too late"), delay=30)
    began = time.monotonic()
    outcome = asyncio.run(world.agent(stuck, limited(max_run_seconds=1))(Quiet()))
    assert outcome == Outcome("failed", reason=TIME_LIMIT) and TIME_LIMIT == "time limit"
    assert time.monotonic() - began < 10


def needs_approval(ran: list[str], *names: str) -> dict[str, Tool]:
    def tool(name: str) -> Tool:
        async def act(_arguments: NoArguments) -> str:
            ran.append(name)
            return "done"

        return Tool(name, "Needs a person.", NoArguments, act, approval="STAFF_APPROVAL")

    return {name: tool(name) for name in names}


def test_the_limit_counts_what_every_segment_executed_and_not_the_wait_for_a_decision(world: World) -> None:
    """Two segments of 0.6 s each are over a limit of one second, though neither is by itself: the second
    executor reads what the first one spent from the checkpoint. The same run with a quick model and a
    wait of more than the limit between its segments is not over it."""

    async def run(delay: float, wait: float) -> Outcome:
        world.approvals.clear()
        tools, segment, spec = needs_approval([], "clock_now"), Quiet(), limited(max_run_seconds=1)
        first = Scripted(calling("clock_now", "c1"), delay=delay)
        assert (await world.agent(first, spec, tools)(segment)).kind == "paused"
        world.approve()
        await asyncio.sleep(wait)
        second = Scripted(AIMessage(content="It is noon."), delay=delay)
        return await world.agent(second, spec, tools)(segment)

    assert asyncio.run(run(delay=0.6, wait=0)) == Outcome("failed", reason=TIME_LIMIT)
    assert asyncio.run(run(delay=0, wait=1.2)).text == "It is noon."


# --- how many steps a run may take (recursion_limit) --------------------------------------------------------


def test_the_longest_run_the_limits_allow_fits_the_step_limit_and_a_longer_one_is_stopped(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    most = SPEC.limits.max_model_calls
    tools: dict[str, Tool] = {}

    def never_done() -> Scripted:
        return Scripted(*(calling("clock_now", f"c{n}") for n in range(most)))

    # A model that calls a tool every time it is asked: stopped by the agent's own count, inside the bound
    assert asyncio.run(world.agent(never_done(), tools=tools)(Quiet())).text == LIMIT
    # The bound is ours and close to that path, not the library's default of thousands of steps
    assert recursion_limit(SPEC.limits) == 3 * most + 8
    assert recursion_limit(limited(max_model_calls=1).limits) < recursion_limit(SPEC.limits) < 100
    # and it is the one the graph runs under
    monkeypatch.setattr(agent_module, "recursion_limit", lambda _limits: 3)
    with pytest.raises(GraphRecursionError):
        asyncio.run(world.agent(never_done(), tools=tools)(Quiet()))


# --- what of an earlier turn a model is given ---------------------------------------------------------------


def test_a_secret_written_in_an_earlier_turn_is_masked_before_any_model_reads_it(world: World) -> None:
    world.history = [
        ("USER", "my password: hunter2 and my card is 4111 1111 1111 1111"),
        ("ASSISTANT", "Noted."),
        ("USER", "what did I just tell you?"),
    ]
    model = Scripted(AIMessage(content="Something I was not given."))
    assert asyncio.run(world.agent(model)(Quiet())).kind == "completed"
    given = model.said_to_it()
    assert "what did I just tell you?" in given and "Noted." in given  # the earlier turns were given
    assert "hunter2" not in given and "4111" not in given
    assert "my [removed] and my card is [removed]" in given


# --- an approval is of one call of one tool, once -----------------------------------------------------------


def test_an_approval_counts_once_and_only_for_the_tool_it_was_given_for(world: World) -> None:
    ran: list[str] = []
    tools = needs_approval(ran, "clock_now", "other_tool")
    spec = SPEC.model_copy(update={"tools": ["clock_now", "other_tool"]})

    async def run() -> tuple[Outcome, Scripted, Quiet]:
        segment = Quiet()
        assert (
            await world.agent(Scripted(calling("clock_now", "c1")), spec, tools)(segment)
        ).kind == "paused"
        assert ran == [] and list(world.approvals) == ["c1"]
        world.approve()
        # After the approved call ran, the model repeats its id: for the same tool, then for another
        model = Scripted(
            calling("clock_now", "c1"), calling("other_tool", "c1"), AIMessage(content="That is all.")
        )
        return await world.agent(model, spec, tools)(segment), model, segment

    outcome, model, segment = asyncio.run(run())
    assert ran == ["clock_now"]  # once: neither repeat ran, and neither was a new question to a person
    assert outcome.text == "That is all." and list(world.approvals) == ["c1"]
    assert "The tool failed: NotApproved" in model.said_to_it()
    assert segment.events.count("tool.completed") == 3


# --- the stop for the whole release (RUNS_ENABLED) ----------------------------------------------------------


def test_a_stopped_release_refuses_a_new_message(key: rsa.RSAPrivateKey, token: Callable[..., str]) -> None:
    headers = {"Authorization": f"Bearer {token()}", "X-Tenant-ID": str(TENANT)}
    with make_client(make_settings(runs_enabled=False), key) as stopped:
        refused = stopped.post(
            f"/api/v1/conversations/{uuid4()}/messages", json={"text": "hi"}, headers=headers
        )
    assert (refused.status_code, refused.json()["code"]) == (503, "RUNS_DISABLED")
    assert make_settings().runs_enabled  # on unless it is switched off


def test_a_stopped_release_claims_no_run_and_leaves_its_work_where_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[bool] = []
    entered: list[Any] = []

    async def due(_pool: Pool, _limit: int, runs_too: bool) -> list[Work]:
        asked.append(runs_too)
        return [Work(uuid4(), TENANT, "RECOVER", uuid4())]  # even handed one, it is not taken

    @asynccontextmanager
    async def transaction(*args: Any) -> AsyncIterator[None]:
        entered.append(args)
        yield None

    async def body(_segment: Segment) -> Outcome:
        raise AssertionError("a stopped release executes nothing")

    monkeypatch.setattr(runs, "due_work", due)
    monkeypatch.setattr(lifecycle, "tenant_transaction", transaction)

    async def go() -> tuple[bool, int]:
        stopped = Runs(NO_POOL, "stopped", body, enabled=False)
        return await stopped._kick(TENANT, uuid4()), await stopped.sweep_once()

    assert asyncio.run(go()) == (False, 0)
    assert asked == [False] and entered == []  # no run was asked for, and none was locked or claimed

"""The agent end to end on the mock model: the graph, its checkpoints under row-level security, a kill at
every node boundary, and an approval that survives a dead executor."""

import asyncio
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from langgraph.checkpoint.base import empty_checkpoint
from psycopg import errors

from agent_platform.models.mock import MockChatModel
from agent_platform.models.router import Router
from agent_platform.persistence import checkpoints, conversations, runs
from agent_platform.persistence.db import Pool, tenant_transaction
from agent_platform.persistence.notify import Listener
from agent_platform.persistence.runs import Claim, LeaseLost
from agent_platform.runtime import prompts
from agent_platform.runtime.agent import Agent
from agent_platform.runtime.graph import TOO_LONG
from agent_platform.runtime.lifecycle import Runs, Segment
from agent_platform.tools.registry import NoArguments, Tool
from tests.integration.conftest import PRICES, ROUTED, SPEC, A, B, wipe
from tests.integration.test_lifecycle import (
    WHO,
    approvals,
    dead_claim,
    decide,
    events,
    fetch,
    lease_runs_out,
    settle,
    status,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def clean(seeded: None) -> None:
    wipe()


async def ask(pool: Pool, text: str) -> UUID:
    async with tenant_transaction(pool, A) as conn:
        conversation = await conversations.create(conn, WHO, "lifecycle")
        run_id = await runs.start(conn, WHO, conversation.id, text, 100)
    assert run_id is not None
    return run_id


async def answers(pool: Pool, run_id: UUID) -> list[str]:
    rows = await fetch(
        pool, "SELECT content FROM agent.message WHERE run_id = %s AND role = 'ASSISTANT'", run_id
    )
    return [r["content"] for r in rows]


def nodes(kinds: list[dict[str, Any]]) -> list[str]:
    return [e["payload"]["node"] for e in kinds if e["type"] == "node.entered"]


def test_a_conversation_end_to_end(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        executor = Runs(pool, "live", agent())
        run_id = await ask(pool, "hello there")
        await executor.kick(A, run_id)
        await executor.idle()

        assert await status(pool, run_id) == "COMPLETED"
        assert await answers(pool, run_id) == ["Mock answer to: hello there"]
        log = await fetch(
            pool, "SELECT type, payload FROM agent.run_event WHERE run_id = %s ORDER BY id", run_id
        )
        assert nodes(log) == ["precheck", "assemble_context", "call_model", "verify_output", "respond"]
        streamed = "".join(e["payload"]["text"] for e in log if e["type"] == "message.delta")
        assert streamed == "Mock answer to: hello there"
        assert [e["type"] for e in log][-2:] == ["message.completed", "run.completed"]
        pinned = await fetch(pool, "SELECT versions FROM agent.run WHERE id = %s", run_id)
        assert pinned[0]["versions"] == {
            "spec": SPEC.pinned,
            "prices": PRICES.version,
            "prompts": prompts.VERSION,
        }

        # The next turn of the same conversation sees the first one
        conversation = (
            await fetch(pool, "SELECT conversation_id AS c FROM agent.run WHERE id = %s", run_id)
        )[0]["c"]
        async with tenant_transaction(pool, A) as conn:
            second = await runs.start(conn, WHO, conversation, "and again", 100)
        assert second is not None
        await executor.kick(A, second)
        await executor.idle()
        assert await answers(pool, second) == ["Mock answer to: and again"]

    stack(work)


def test_input_is_checked_before_any_model_sees_it(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        executor = Runs(pool, "live", agent())
        long, secret = (
            await ask(pool, "x" * 9000),
            await ask(pool, "my password: hunter2 and card 4111 1111 1111 1111"),
        )
        await asyncio.gather(executor.kick(A, long), executor.kick(A, secret))
        await executor.idle()
        assert await answers(pool, long) == [TOO_LONG]
        assert "call_model" not in await events(pool, long)
        assert await answers(pool, secret) == ["Mock answer to: my [removed] and card [removed]"]

    stack(work)


class Killed(Exception):
    pass


class DyingSegment(Segment):
    """An executor that dies on entering its n-th node: nothing after that point is written by it."""

    def __init__(self, pool: Pool, claim: Claim, at: int) -> None:
        super().__init__(pool, claim)
        self._left = at

    async def emit(self, kind: str, payload: dict[str, Any] | None = None) -> None:
        if kind == "node.entered":
            if self._left == 0:
                raise Killed
            self._left -= 1
        await super().emit(kind, payload)


def test_killed_at_every_node_boundary_the_run_still_completes_once(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        executor = Runs(pool, "live", agent())
        # precheck, assemble_context, call_model, tool_policy, execute_tools, call_model, verify_output,
        # respond
        for boundary in range(8):
            run_id = await ask(pool, "what time is it?")
            dead = await dead_claim(pool, run_id)
            with pytest.raises(Killed):
                await agent()(DyingSegment(pool, dead, boundary))
            assert await status(pool, run_id) == "RUNNING"

            await lease_runs_out(pool, run_id)
            await settle(executor, 1)
            assert await status(pool, run_id) == "COMPLETED", boundary
            (answer,) = await answers(pool, run_id)
            assert answer.startswith("The tool says: <tool_result>"), boundary
            log = await fetch(
                pool, "SELECT type, payload FROM agent.run_event WHERE run_id = %s ORDER BY id", run_id
            )
            # the dead executor entered `boundary` nodes; the new one went on from there, not from the start
            assert len(nodes(log)) == 8, (boundary, nodes(log))
            # taken over on the way into a model call: whatever that call had streamed is withdrawn first
            assert ("message.retracted" in [e["type"] for e in log]) == (boundary in (2, 5)), boundary

    stack(work)


def test_t18_a_tool_that_hangs_costs_its_timeout_and_not_the_run(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        async def hang(_arguments: NoArguments) -> str:
            await asyncio.sleep(60)
            return "never"

        tools = {"clock_now": Tool("clock_now", "Hangs.", NoArguments, hang, timeout=0.2)}
        executor = Runs(pool, "live", agent(tools))
        run_id = await ask(pool, "what time is it?")
        started = asyncio.get_running_loop().time()
        await executor.kick(A, run_id)
        await executor.idle()
        assert asyncio.get_running_loop().time() - started < 10
        assert await status(pool, run_id) == "COMPLETED"
        assert "The tool failed: TimeoutError" in (await answers(pool, run_id))[0]

    stack(work)


def counting(mode: str) -> tuple[dict[str, Tool], list[int]]:
    ran: list[int] = []

    async def act(_arguments: NoArguments) -> str:
        ran.append(1)
        return "done"

    return {"clock_now": Tool("clock_now", "Needs a human.", NoArguments, act, approval=mode)}, ran  # type: ignore[arg-type]


def test_an_approved_call_runs_once_even_if_the_executor_dies_at_the_interrupt(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        tools, ran = counting("STAFF_APPROVAL")
        executor = Runs(pool, "live", agent(tools))
        run_id = await ask(pool, "what time is it?")

        # The first executor reaches the interrupt and dies before it can record the pause
        dead = await dead_claim(pool, run_id)
        assert (await agent(tools)(Segment(pool, dead))).kind == "paused"
        assert await status(pool, run_id) == "RUNNING"
        await lease_runs_out(pool, run_id)
        await settle(executor, 1)

        assert await status(pool, run_id) == "WAITING_APPROVAL"
        asked = await approvals(pool, run_id)
        assert len(asked) == 1 and ran == []  # asked once, and nothing ran without a decision
        ((approval_id, _),) = asked.values()

        assert await decide(pool, approval_id)
        await settle(executor, 1)
        assert await status(pool, run_id) == "COMPLETED"
        assert ran == [1]
        assert (await answers(pool, run_id))[0] == "The tool says: <tool_result>\ndone\n</tool_result>"

    stack(work)


def test_a_rejected_call_does_not_run_and_the_model_is_told(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        tools, ran = counting("STAFF_APPROVAL")
        executor = Runs(pool, "live", agent(tools))
        run_id = await ask(pool, "what time is it?")
        await executor.kick(A, run_id)
        await executor.idle()
        ((approval_id, _),) = (await approvals(pool, run_id)).values()
        assert await decide(pool, approval_id, "REJECTED")
        await settle(executor, 1)
        assert ran == []
        assert (await answers(pool, run_id))[
            0
        ] == "The tool says: <tool_result>\nNot done: not approved\n</tool_result>"
        assert "tool.denied" in await events(pool, run_id)

    stack(work)


def test_t5_checkpoints_belong_to_the_tenant_of_their_run(stack: Any) -> None:
    async def work(pool: Pool, saved: Pool, agent: Callable[..., Agent]) -> None:
        executor = Runs(pool, "live", agent())
        run_id = await ask(pool, "hello")
        await executor.kick(A, run_id)
        await executor.idle()

        async def seen(tenant: UUID | None) -> int:
            async with saved.connection() as conn:
                if tenant:
                    await conn.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant),))
                cur = await conn.execute(
                    "SELECT count(*) AS n FROM checkpoints WHERE thread_id = %s", (str(run_id),)
                )
                row = await cur.fetchone()
                assert row is not None
                return int(row["n"])

        assert await seen(A) > 0
        assert await seen(B) == 0
        assert await seen(None) == 0  # and the pool cleared tenant B from the connection it gave back

        async with checkpoints.checkpointer(saved, B) as saver:
            assert await saver.aget_tuple({"configurable": {"thread_id": str(run_id)}}) is None
        async with saved.connection() as conn:
            await conn.execute("SELECT set_config('app.tenant_id', %s, false)", (str(B),))
            with pytest.raises(errors.InsufficientPrivilege):
                await conn.execute(
                    "INSERT INTO checkpoints (thread_id, checkpoint_id, checkpoint) VALUES (%s, 'x', '{}')",
                    (str(run_id),),
                )

    stack(work)


def test_links_images_and_secrets_never_leave_streamed_or_stored(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        executor = Runs(pool, "live", agent())
        # The mock repeats what it is told: the way a model repeats what a poisoned document told it
        run_id = await ask(
            pool, "see ![x](https://evil.test/a?d=1) and https://evil.test/b or [docs](https://evil.test/c)"
        )
        await executor.kick(A, run_id)
        await executor.idle()
        expected = "Mock answer to: see x and [removed] or docs"
        assert await answers(pool, run_id) == [expected]
        log = await fetch(
            pool, "SELECT type, payload FROM agent.run_event WHERE run_id = %s ORDER BY id", run_id
        )
        assert "".join(e["payload"]["text"] for e in log if e["type"] == "message.delta") == expected
        assert "evil.test" not in str([e["payload"] for e in log])

    stack(work)


def test_a_written_event_wakes_the_stream_of_its_conversation_only(stack: Any, settings: Any) -> None:
    async def work(pool: Pool, _saved: Pool, _agent: Any) -> None:
        listener = Listener(settings)
        listening = asyncio.create_task(listener.run())
        run_id = await ask(pool, "hello")
        conversation = (
            await fetch(pool, "SELECT conversation_id AS c FROM agent.run WHERE id = %s", run_id)
        )[0]["c"]
        try:
            with listener.watch(conversation) as mine, listener.watch(UUID(int=5)) as other:
                await asyncio.sleep(0.5)  # let LISTEN be issued
                async with tenant_transaction(pool, A) as conn:
                    await runs.emit(conn, A, conversation, run_id, "node.entered", {})
                await asyncio.wait_for(mine.wait(), 2)
                assert not other.is_set()
        finally:
            listening.cancel()

    stack(work)


def test_an_executor_that_lost_its_run_cannot_store_a_checkpoint(stack: Any) -> None:
    async def work(pool: Pool, saved: Pool, _agent: Any) -> None:
        run_id = await ask(pool, "hello")
        stale = await dead_claim(pool, run_id)
        await lease_runs_out(pool, run_id)
        async with tenant_transaction(pool, A) as conn:
            current = await runs.claim(conn, A, run_id, "live", 30)
        assert current is not None
        thread: Any = {"configurable": {"thread_id": str(run_id), "checkpoint_ns": ""}}

        async def stored() -> int:
            async with tenant_transaction(pool, A) as conn:
                cur = await conn.execute(
                    "SELECT count(*) AS n FROM agent_checkpoint.checkpoints WHERE thread_id = %s",
                    (str(run_id),),
                )
                return (await cur.fetchone())["n"]  # type: ignore[index,no-any-return]

        async with checkpoints.checkpointer(saved, A, stale) as saver:
            with pytest.raises(LeaseLost):
                await saver.aput(thread, empty_checkpoint(), {}, {})
            with pytest.raises(LeaseLost):
                await saver.aput_writes(thread, [("messages", "x")], "task-1")
        assert await stored() == 0
        async with checkpoints.checkpointer(saved, A, current) as saver:
            await saver.aput(thread, empty_checkpoint(), {}, {})
        assert await stored() == 1

    stack(work)


# --- sorting the task, and the conversation summary --------------------------------------------------------


class Broken(MockChatModel):
    async def _astream(self, *_: Any, **__: Any) -> Any:
        raise ConnectionError("this model is away")
        yield  # pragma: no cover


async def invocations(pool: Pool, run_id: UUID) -> list[tuple[str, str]]:
    rows = await fetch(
        pool, "SELECT node, status FROM agent.model_invocation WHERE run_id = %s ORDER BY created_at", run_id
    )
    return [(r["node"], r["status"]) for r in rows]


def test_a_task_is_sorted_by_the_cheap_model_and_answered_by_the_profile_of_its_category(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        asked: list[str] = []

        class Spy(Router):
            async def stream(self, profile: str, *args: Any, **kwargs: Any) -> Any:
                asked.append(profile)
                return await super().stream(profile, *args, **kwargs)

        router = Spy({name: [("mock", MockChatModel())] for name in ROUTED.profiles})
        executor = Runs(pool, "live", agent(spec=ROUTED, router=router))
        for text, category, profile in (
            ("hello there", "simple", "economy"),
            ("please explain how refunds work for annual plans", "standard", "balanced"),
        ):
            asked.clear()
            run_id = await ask(pool, text)
            await executor.kick(A, run_id)
            await executor.idle()
            assert await answers(pool, run_id) == [f"Mock answer to: {text}"]
            assert asked == [ROUTED.triage_profile, profile]  # the sorting call, then the answer
            log = await fetch(pool, "SELECT type, payload FROM agent.run_event WHERE run_id = %s", run_id)
            (sorted_as,) = [e["payload"] for e in log if e["type"] == "task.classified"]
            assert sorted_as == {"category": category, "profile": profile, "summarised": 0}
            # both calls are in the ledger, and neither shows in the answer stream
            assert await invocations(pool, run_id) == [("assemble_context", "OK"), ("call_model", "OK")]
            assert "".join(e["payload"]["text"] for e in log if e["type"] == "message.delta") == (
                f"Mock answer to: {text}"
            )

    stack(work)


def test_a_sorting_call_that_fails_never_fails_the_run(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        router = Router({"economy": [("mock", Broken())], "balanced": [("mock", MockChatModel())]}, retries=0)
        executor = Runs(pool, "live", agent(spec=ROUTED, router=router))
        run_id = await ask(pool, "hello there")
        await executor.kick(A, run_id)
        await executor.idle()
        assert await status(pool, run_id) == "COMPLETED"
        assert await answers(pool, run_id) == ["Mock answer to: hello there"]  # by the default profile
        assert await invocations(pool, run_id) == [("assemble_context", "FAILED"), ("call_model", "OK")]
        assert "task.classified" not in await events(pool, run_id)

    stack(work)


def test_messages_that_leave_the_recent_window_are_folded_into_the_summary(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        told: list[str] = []

        class Spy(Router):
            async def stream(self, profile: str, messages: Any, *args: Any, **kwargs: Any) -> Any:
                if profile == "balanced":
                    told.append(str(messages[0].content))
                return await super().stream(profile, messages, *args, **kwargs)

        short = SPEC.model_copy(update={"limits": SPEC.limits.model_copy(update={"history_messages": 2})})
        router = Spy({name: [("mock", MockChatModel())] for name in ROUTED.profiles})
        executor = Runs(pool, "live", agent(spec=short, router=router))
        async with tenant_transaction(pool, A) as conn:
            conversation = (await conversations.create(conn, WHO, "lifecycle")).id

        async def turn(text: str) -> UUID:
            async with tenant_transaction(pool, A) as conn:
                run_id = await runs.start(conn, WHO, conversation, text, 100)
            assert run_id is not None
            await executor.kick(A, run_id)
            await executor.idle()
            assert await status(pool, run_id) == "COMPLETED"
            return run_id

        async def remembered() -> dict[str, Any]:
            return (
                await fetch(
                    pool,
                    "SELECT summary, summary_seq > 0 AS moved FROM agent.conversation WHERE id = %s",
                    conversation,
                )
            )[0]

        first = await turn("my order number is 4411")
        assert await remembered() == {"summary": None, "moved": False}
        assert await invocations(pool, first) == [("call_model", "OK")]  # nothing to sort or summarise
        # The window is 3 messages (2 of history and the new one). The second turn still fits
        await turn("it arrived damaged")
        assert (await remembered())["summary"] is None
        # third turn: 5 messages, the 2 oldest leave the window and are summarised
        third = await turn("what are my options?")
        assert await remembered() == {"summary": "Summary of 2 earlier messages.", "moved": True}
        assert await invocations(pool, third) == [("assemble_context", "OK"), ("call_model", "OK")]
        assert "<conversation_summary>\nSummary of 2 earlier messages.\n</conversation_summary>" in told[-1]
        assert "conversation_summary" not in told[0]
        # fourth turn: only the 2 messages that left since are added
        await turn("a refund please")
        assert (await remembered())["summary"] == "Summary of 2 earlier messages."

    stack(work)


def test_t17_a_model_that_never_stops_calling_tools_is_stopped_at_the_limits(stack: Any) -> None:
    class Looping(MockChatModel):
        def _answer(self, messages: list[Any], tools: list[dict[str, Any]]) -> Any:
            from langchain_core.messages import AIMessage

            call = {"name": "clock_now", "args": {}, "id": f"call-{len(messages)}", "type": "tool_call"}
            usage = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
            return AIMessage(content="", tool_calls=[call] * 3, usage_metadata=usage)

    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        tools, ran = counting("NONE")
        router = Router({name: [("mock", Looping())] for name in ROUTED.profiles})
        executor = Runs(pool, "live", agent(tools, router=router))
        run_id = await ask(pool, "go on for ever")
        await executor.kick(A, run_id)
        await executor.idle()
        assert await status(pool, run_id) == "COMPLETED"
        assert (await answers(pool, run_id))[0].startswith("I could not finish this within the limits")
        calls = await fetch(
            pool, "SELECT count(*) AS n FROM agent.model_invocation WHERE run_id = %s", run_id
        )
        assert calls[0]["n"] == SPEC.limits.max_model_calls
        assert len(ran) == SPEC.limits.max_tool_calls  # every call past the limit was denied, not run
        assert "tool.denied" in await events(pool, run_id)

    stack(work)


def test_a_tool_of_the_local_mcp_server_is_called_like_any_other(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        from agent_platform import mcp_adapter
        from agent_platform.tools.registry import NATIVE

        remote = await mcp_adapter.discover(mcp_adapter.load("agents/mcp.yaml"))  # the real child process
        executor = Runs(pool, "live", agent(NATIVE | remote))
        run_id = await ask(pool, "convert 5 km to mi")
        await executor.kick(A, run_id)
        await executor.idle()
        assert (await answers(pool, run_id))[
            0
        ] == "The tool says: <tool_result>\n5.0 km = 3.10686 mi\n</tool_result>"
        # what the model asks for is checked against the server's pinned schema before anything is called
        bad = await ask(pool, "convert 5 km to parsecs")
        await executor.kick(A, bad)
        await executor.idle()
        assert "Not done: invalid arguments" in (await answers(pool, bad))[0]
        assert "tool.denied" in await events(pool, bad)

    stack(work)


def test_a_secret_of_an_earlier_turn_is_masked_before_any_model_reads_it(stack: Any) -> None:
    """G06-27: the first turn's secret is in the conversation as it was written, and the second turn loads
    it from there."""

    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        told: list[str] = []

        class Spy(Router):
            async def stream(self, profile: str, messages: Any, *args: Any, **kwargs: Any) -> Any:
                told.extend(str(m.content) for m in messages)
                return await super().stream(profile, messages, *args, **kwargs)

        router = Spy({name: [("mock", MockChatModel())] for name in ROUTED.profiles})
        executor = Runs(pool, "live", agent(router=router))
        first = await ask(pool, "my password: hunter2 and card 4111 1111 1111 1111")
        await executor.kick(A, first)
        await executor.idle()
        conversation = (await fetch(pool, "SELECT conversation_id AS c FROM agent.run WHERE id = %s", first))[
            0
        ]["c"]
        async with tenant_transaction(pool, A) as conn:
            second = await runs.start(conn, WHO, conversation, "what did I just tell you?", 100)
        assert second is not None
        told.clear()
        await executor.kick(A, second)
        await executor.idle()

        assert await answers(pool, second) == ["Mock answer to: what did I just tell you?"]
        given = "\n".join(told)
        assert "my [removed] and card [removed]" in given  # the earlier turn was given, masked
        assert "hunter2" not in given and "4111" not in given
        # what the person wrote is kept as they wrote it: the mask is on the way to the model
        kept = await fetch(
            pool, "SELECT content FROM agent.message WHERE run_id = %s AND role = 'USER'", first
        )
        assert "hunter2" in kept[0]["content"]

    stack(work)


def test_a_run_that_executes_for_longer_than_its_limit_fails_with_the_reason(stack: Any) -> None:
    """G01-07: the mock model answers "slowly" at two words a second, eight words here."""

    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        from agent_platform.runtime.graph import TIME_LIMIT

        brief = SPEC.model_copy(update={"limits": SPEC.limits.model_copy(update={"max_run_seconds": 1})})
        executor = Runs(pool, "live", agent(spec=brief))
        run_id = await ask(pool, "please answer this slowly now")
        started = asyncio.get_running_loop().time()
        await executor.kick(A, run_id)
        await executor.idle()
        assert asyncio.get_running_loop().time() - started < 3
        row = await fetch(pool, "SELECT status, reason, owner_instance FROM agent.run WHERE id = %s", run_id)
        assert row == [{"status": "FAILED", "reason": TIME_LIMIT, "owner_instance": None}]
        assert (await events(pool, run_id))[-1] == "run.failed"
        assert await answers(pool, run_id) == []

    stack(work)


def test_an_approval_of_a_tool_that_reads_is_used_once_and_a_repeated_call_id_does_not_run(
    stack: Any,
) -> None:
    """G06-23: the model repeats the id of a call a person approved."""

    class Repeats(MockChatModel):
        def _answer(self, messages: list[Any], tools: list[dict[str, Any]]) -> Any:
            from langchain_core.messages import AIMessage

            usage = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
            if sum(isinstance(m, AIMessage) for m in messages) >= 2:
                return AIMessage(content="That is all.", usage_metadata=usage)
            call = {"name": "clock_now", "args": {}, "id": "the-same", "type": "tool_call"}
            return AIMessage(content="", tool_calls=[call], usage_metadata=usage)

    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        tools, ran = counting("STAFF_APPROVAL")
        router = Router({name: [("mock", Repeats())] for name in ROUTED.profiles})
        executor = Runs(pool, "live", agent(tools, router=router))
        run_id = await ask(pool, "what time is it?")
        await executor.kick(A, run_id)
        await executor.idle()
        ((approval_id, _),) = (await approvals(pool, run_id)).values()
        assert await decide(pool, approval_id)
        await settle(executor, 1)

        assert await status(pool, run_id) == "COMPLETED"
        assert ran == [1]  # the approved call, once: the repeat found the approval used
        assert await answers(pool, run_id) == ["That is all."]
        assert len(await approvals(pool, run_id)) == 1  # and nobody was asked a second time
        used = await fetch(
            pool, "SELECT consumed_at IS NOT NULL AS used FROM agent.approval WHERE run_id = %s", run_id
        )
        assert used == [{"used": True}]

    stack(work)

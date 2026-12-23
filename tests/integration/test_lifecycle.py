"""The run lifecycle of ADR-0006 against the real schema: one executor per run, recovery after a killed
executor, and pause, decide, expire and cancel racing each other. The agent itself is a stub body here; a
killed process is a claim that nobody renews, which is all the database ever sees of one."""

import asyncio
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from psycopg import OperationalError

from agent_platform.observability import metrics
from agent_platform.persistence import conversations, ledger, runs
from agent_platform.persistence.db import Pool, Principal, tenant_transaction
from agent_platform.persistence.ledger import EPOCH, Limit
from agent_platform.persistence.runs import Claim, ConversationBusy, LeaseLost, TooManyRuns
from agent_platform.runtime.lifecycle import Body, Outcome, Runs, Segment
from tests.integration.conftest import ALICE, A, run, wipe

pytestmark = pytest.mark.integration

WHO = Principal(A, ALICE, frozenset({"agent.use"}))
DONE = Outcome("completed", text="answer")


@pytest.fixture(autouse=True)
def clean(seeded: None) -> None:
    wipe()


@pytest.fixture
def db(settings: Any) -> Callable[[Callable[[Pool], Awaitable[Any]]], Any]:
    return lambda work: run(settings.model_copy(update={"db_pool_max": 6}), work)


async def new_run(pool: Pool, cap: int = 100) -> UUID:
    async with tenant_transaction(pool, A) as conn:
        conversation = await conversations.create(conn, WHO, "lifecycle")
        run_id = await runs.start(conn, WHO, conversation.id, "hello", cap)
    assert run_id is not None
    return run_id


async def fetch(pool: Pool, query: str, *params: Any) -> list[dict[str, Any]]:
    async with tenant_transaction(pool, A) as conn:
        return await (await conn.execute(query, params)).fetchall()


async def status(pool: Pool, run_id: UUID) -> str:
    return str((await fetch(pool, "SELECT status FROM agent.run WHERE id = %s", run_id))[0]["status"])


async def events(pool: Pool, run_id: UUID) -> list[str]:
    rows = await fetch(pool, "SELECT type FROM agent.run_event WHERE run_id = %s ORDER BY id", run_id)
    return [r["type"] for r in rows]


async def work_rows(pool: Pool, run_id: UUID) -> int:
    return len(await fetch(pool, "SELECT 1 FROM agent.pending_work WHERE ref_id = %s", run_id))


async def approvals(pool: Pool, run_id: UUID) -> dict[str, tuple[UUID, str]]:
    rows = await fetch(pool, "SELECT tool_call_id, id, status FROM agent.approval WHERE run_id = %s", run_id)
    return {r["tool_call_id"]: (r["id"], r["status"]) for r in rows}


async def decide(pool: Pool, approval_id: UUID, decision: runs.Decision = "APPROVED") -> bool:
    async with tenant_transaction(pool, A) as conn:
        return await runs.decide(conn, A, approval_id, decision, ALICE)


async def cancel(pool: Pool, run_id: UUID) -> str | None:
    async with tenant_transaction(pool, A) as conn:
        return await runs.cancel(conn, A, run_id, ALICE)


async def dead_claim(pool: Pool, run_id: UUID) -> Claim:
    """An executor that claimed the run and then died: it holds the lease and will never renew it."""
    async with tenant_transaction(pool, A) as conn:
        mine = await runs.claim(conn, A, run_id, "dead", 30)
    assert mine is not None
    return mine


async def lease_runs_out(pool: Pool, run_id: UUID) -> None:
    async with tenant_transaction(pool, A) as conn:
        await conn.execute(
            "UPDATE agent.run SET lease_expires_at = now() - interval '1 second' WHERE id = %s", (run_id,)
        )
        await conn.execute("UPDATE agent.pending_work SET due_at = now() WHERE ref_id = %s", (run_id,))


def asking(calls: list[str], go_on: asyncio.Event | None = None, ttl: float = 60) -> Body:
    """A body that asks for approval of each call and pauses the first time, then answers."""
    seen: set[UUID] = set()

    async def body(segment: Segment) -> Outcome:
        if segment.claim.run_id in seen:
            return DONE
        seen.add(segment.claim.run_id)
        async with segment.write() as conn:
            for call in calls:
                await runs.request_approval(
                    conn, segment.claim, call, "ticket.create", {}, "h", "STAFF_APPROVAL", ttl
                )
        if go_on is not None:
            await go_on.wait()
        return Outcome("paused")

    return body


def gated(gate: asyncio.Event, outcome: Outcome = DONE) -> Body:
    async def body(segment: Segment) -> Outcome:
        await gate.wait()
        await segment.emit("node.entered", {"node": "respond"})
        return Outcome("cancelled") if segment.cancel_requested else outcome

    return body


async def settle(executor: Runs, sweeps: int = 3) -> None:
    for _ in range(sweeps):
        await executor.sweep_once()
        await executor.idle()


def test_two_executors_one_run(db: Any) -> None:
    async def work(pool: Pool) -> None:
        gate = asyncio.Event()
        one, two = (Runs(pool, name, gated(gate)) for name in ("one", "two"))
        run_id = await new_run(pool)

        took = await asyncio.gather(one.kick(A, run_id), two.kick(A, run_id))
        assert sorted(took) == [False, True]
        assert await two.sweep_once() >= 0 and await one.sweep_once() >= 0  # leased: nobody takes it again
        assert len(one._tasks) + len(two._tasks) == 1

        gate.set()
        await asyncio.gather(one.idle(), two.idle())
        assert await status(pool, run_id) == "COMPLETED"
        assert await events(pool, run_id) == [
            "run.started",
            "node.entered",
            "message.completed",
            "run.completed",
        ]
        assert len(await fetch(pool, "SELECT 1 FROM agent.message WHERE run_id = %s", run_id)) == 2
        assert await work_rows(pool, run_id) == 0

    db(work)


def test_messages_arriving_together_do_not_pass_the_limit_of_runs_an_instance_executes(db: Any) -> None:
    async def work(pool: Pool) -> None:
        gate = asyncio.Event()
        executor = Runs(pool, "live", gated(gate), max_active=2)
        waiting = [await new_run(pool) for _ in range(5)]

        took = await asyncio.gather(*(executor.kick(A, run_id) for run_id in waiting))
        assert sum(took) == 2 and len(executor._tasks) == 2
        await executor.sweep_once()  # full: the sweep takes none either
        assert len(executor._tasks) == 2

        gate.set()
        for _ in range(5):  # the others are taken as room appears, and none is lost
            await executor.idle()
            await executor.sweep_once()
        await executor.idle()
        assert [await status(pool, run_id) for run_id in waiting] == ["COMPLETED"] * 5

    db(work)


def test_a_waiting_run_is_taken_when_a_run_ends_and_before_a_message_that_came_later(db: Any) -> None:
    async def work(pool: Pool) -> None:
        gate = asyncio.Event()
        executor = Runs(pool, "live", gated(gate), max_active=1, sweep_every=60)
        executor.start_sweeping()
        first, second = await new_run(pool), await new_run(pool)
        assert await executor.kick(A, first) and not await executor.kick(A, second)

        gate.set()  # the first ends; no sweep is due for a minute, and the second must not wait for it
        async with asyncio.timeout(10):
            while await status(pool, first) != "COMPLETED":  # noqa: ASYNC110  the state is in the database
                await asyncio.sleep(0.02)
            # a message arriving now, with the slot free or about to be: it does not pass the second
            third = await new_run(pool)
            await executor.kick(A, third)
            while {await status(pool, second), await status(pool, third)} != {"COMPLETED"}:  # noqa: ASYNC110  the state is in the database
                await asyncio.sleep(0.02)
        started = await fetch(
            pool,
            "SELECT run_id FROM agent.run_event WHERE type = 'run.started' AND run_id = ANY(%s) "
            "ORDER BY created_at",
            [second, third],
        )
        assert [row["run_id"] for row in started] == [second, third]
        await executor.shutdown()

    db(work)


def test_the_sweep_leaves_a_run_somebody_is_working_on_and_does_not_wait_for_it(db: Any) -> None:
    async def work(pool: Pool) -> None:
        executor = Runs(pool, "live", gated(asyncio.Event()))
        run_id = await new_run(pool)  # queued, its work row due
        async with tenant_transaction(pool, A) as conn:
            # what a pause, a decision or a claim holds while it writes the run's work row
            await conn.execute("SELECT 1 FROM agent.run WHERE id = %s FOR UPDATE", (run_id,))
            async with asyncio.timeout(5):  # locking the row first and then waiting for the run deadlocks
                assert await executor.sweep_once() == 0
        assert await work_rows(pool, run_id) == 1 and await status(pool, run_id) == "QUEUED"
        assert await executor.sweep_once() == 1  # free again: taken
        await executor.shutdown()

    db(work)


def test_the_sweep_does_not_wait_for_the_run_of_a_hold_it_would_reap(db: Any) -> None:
    """The other half of the same rule: an executor settling a hold holds the run and then deletes the
    hold's reap row, so a sweep must not hold that row while it writes the run."""

    async def work(pool: Pool) -> None:
        # No room for runs: the sweep leaves the run's own recovery row alone and this is about the hold
        executor = Runs(pool, "live", gated(asyncio.Event()), max_active=0)
        run_id = await new_run(pool)
        async with tenant_transaction(pool, A) as conn:
            held, _ = await ledger.reserve(
                conn, A, run_id, 1, Decimal("0.01"), [Limit("RUN", run_id, EPOCH, Decimal(1))], 0
            )
        async with tenant_transaction(pool, A) as conn:
            await conn.execute("SELECT 1 FROM agent.run WHERE id = %s FOR UPDATE", (run_id,))
            async with asyncio.timeout(5):  # reaping it here would wait for this lock for ever
                assert await executor.sweep_once() == 0
        assert await fetch(pool, "SELECT 1 FROM agent.reservation WHERE id = %s AND status = 'HELD'", held)
        await executor.sweep_once()  # free again: charged in full and flagged
        assert await fetch(pool, "SELECT 1 FROM agent.reservation WHERE id = %s AND status = 'REAPED'", held)
        await executor.shutdown()

    db(work)


def test_a_killed_executor_is_replaced_and_what_it_still_writes_is_refused(db: Any) -> None:
    async def work(pool: Pool) -> None:
        gate = asyncio.Event()
        live = Runs(pool, "live", gated(gate))
        run_id = await new_run(pool)
        dead = await dead_claim(pool, run_id)

        # While the dead executor's lease lasts, nobody can take the run
        assert not await live.kick(A, run_id)
        await lease_runs_out(pool, run_id)
        await live.sweep_once()
        assert len(live._tasks) == 1

        # The dead executor comes back to life (a long pause, a partition) while the new one is executing
        stale = Segment(pool, dead)
        with pytest.raises(LeaseLost):
            await stale.emit("message.delta", {"text": "from the stale executor"})
        with pytest.raises(LeaseLost):
            async with tenant_transaction(pool, A) as conn:
                await runs.heartbeat(conn, dead, 30)
        with pytest.raises(LeaseLost):
            await live._conclude(stale, Outcome("completed", text="stale answer"), 0)

        gate.set()
        await live.idle()
        assert await status(pool, run_id) == "COMPLETED"
        assert await events(pool, run_id) == [
            "run.started",
            "node.entered",
            "message.completed",
            "run.completed",
        ]
        answers = await fetch(
            pool, "SELECT content FROM agent.message WHERE run_id = %s AND role = 'ASSISTANT'", run_id
        )
        assert [a["content"] for a in answers] == ["answer"]
        # and after the run has ended the stale executor is still refused
        with pytest.raises(LeaseLost):
            await stale.emit("message.delta", {})

    db(work)


def test_an_executor_that_loses_its_lease_stops(db: Any) -> None:
    async def work(pool: Pool) -> None:
        slow = Runs(pool, "slow", gated(asyncio.Event()), heartbeat=0.05)
        run_id = await new_run(pool)
        assert await slow.kick(A, run_id)

        await lease_runs_out(pool, run_id)
        thief = await dead_claim(pool, run_id)
        await asyncio.wait_for(slow.idle(), 5)  # its next heartbeat finds the epoch changed

        owner = await fetch(pool, "SELECT status, owner_instance, epoch FROM agent.run WHERE id = %s", run_id)
        assert owner == [{"status": "RUNNING", "owner_instance": "dead", "epoch": thief.epoch}]
        assert await events(pool, run_id) == ["run.started"]

    db(work)


def test_a_run_that_keeps_killing_its_executor_is_failed(db: Any) -> None:
    async def work(pool: Pool) -> None:
        executor = Runs(pool, "live", gated(asyncio.Event()), max_recoveries=2)
        run_id = await new_run(pool)
        for _ in range(2):
            await dead_claim(pool, run_id)
            await lease_runs_out(pool, run_id)
        await settle(executor, 1)
        failed = await fetch(
            pool, "SELECT status, reason, owner_instance FROM agent.run WHERE id = %s", run_id
        )
        assert failed == [
            {"status": "FAILED", "reason": "abandoned after repeated attempts", "owner_instance": None}
        ]
        assert await events(pool, run_id) == ["run.failed"]
        assert await work_rows(pool, run_id) == 0

    db(work)


def test_a_failing_body_fails_the_run_without_detail(db: Any) -> None:
    async def work(pool: Pool) -> None:
        async def body(_segment: Segment) -> Outcome:
            raise RuntimeError("secret detail")

        executor = Runs(pool, "live", body)
        run_id = await new_run(pool)
        await executor.kick(A, run_id)
        await executor.idle()
        row = await fetch(pool, "SELECT status, reason FROM agent.run WHERE id = %s", run_id)
        assert row == [{"status": "FAILED", "reason": "internal error"}]
        assert await events(pool, run_id) == ["run.started", "run.failed"]

    db(work)


def test_shutdown_gives_the_lease_back(db: Any) -> None:
    async def work(pool: Pool) -> None:
        gate = asyncio.Event()
        going, next_one = Runs(pool, "going", gated(gate)), Runs(pool, "next", gated(gate))
        run_id = await new_run(pool)
        await going.kick(A, run_id)
        await asyncio.sleep(0.1)
        await going.shutdown()

        row = await fetch(pool, "SELECT status, owner_instance FROM agent.run WHERE id = %s", run_id)
        assert row == [{"status": "RUNNING", "owner_instance": None}]
        gate.set()
        await settle(next_one, 1)
        assert await status(pool, run_id) == "COMPLETED"

    db(work)


def test_a_conversation_has_one_run_at_a_time_and_a_tenant_has_a_cap(db: Any) -> None:
    async def work(pool: Pool) -> None:
        run_id = await new_run(pool)
        conversation = (
            await fetch(pool, "SELECT conversation_id AS c FROM agent.run WHERE id = %s", run_id)
        )[0]["c"]
        with pytest.raises(ConversationBusy):
            async with tenant_transaction(pool, A) as conn:
                await runs.start(conn, WHO, conversation, "again", 100)
        with pytest.raises(TooManyRuns):
            await new_run(pool, cap=1)
        # someone else's conversation is not found
        other = Principal(A, UUID(int=7), WHO.permissions)
        async with tenant_transaction(pool, A) as conn:
            assert await runs.start(conn, other, conversation, "x", 100) is None

    db(work)


def test_decided_after_the_pause(db: Any) -> None:
    async def work(pool: Pool) -> None:
        executor = Runs(pool, "live", asking(["call-1", "call-2"]))
        run_id = await new_run(pool)
        await executor.kick(A, run_id)
        await executor.idle()

        # Waiting: no lease, no recovery row, and nothing can claim it
        assert await status(pool, run_id) == "WAITING_APPROVAL"
        assert (
            len(
                await fetch(
                    pool, "SELECT 1 FROM agent.pending_work WHERE ref_id = %s AND kind = 'RECOVER'", run_id
                )
            )
            == 0
        )
        assert not await executor.kick(A, run_id)

        ids = await approvals(pool, run_id)
        assert await decide(pool, ids["call-1"][0])
        # one of two decided: the run does not resume (two approvals in one batch)
        assert await status(pool, run_id) == "WAITING_APPROVAL"
        assert not await decide(pool, ids["call-1"][0], "REJECTED")  # a second decision changes nothing
        assert await decide(pool, ids["call-2"][0], "REJECTED")
        assert await status(pool, run_id) == "RESUMING"
        assert {k: v[1] for k, v in (await approvals(pool, run_id)).items()} == {
            "call-1": "APPROVED",
            "call-2": "REJECTED",
        }

        await settle(executor, 1)
        assert await status(pool, run_id) == "COMPLETED"
        assert (await events(pool, run_id)).count("run.started") == 2

    db(work)


def test_decided_before_the_pause(db: Any) -> None:
    async def work(pool: Pool) -> None:
        go_on = asyncio.Event()
        executor = Runs(pool, "live", asking(["call-1"], go_on))
        run_id = await new_run(pool)
        await executor.kick(A, run_id)
        while not await approvals(pool, run_id):  # noqa: ASYNC110
            await asyncio.sleep(0.01)

        # The reviewer is faster than the executor: the run is still RUNNING when the decision lands
        assert await decide(pool, (await approvals(pool, run_id))["call-1"][0])
        assert await status(pool, run_id) == "RUNNING"

        go_on.set()
        await executor.idle()
        assert await status(pool, run_id) == "RESUMING"  # not WAITING_APPROVAL, where nothing would wake it
        await settle(executor, 1)
        assert await status(pool, run_id) == "COMPLETED"

    db(work)


def test_decision_racing_the_pause_never_strands_the_run(db: Any) -> None:
    async def work(pool: Pool) -> None:
        for _ in range(20):
            go_on = asyncio.Event()
            executor = Runs(pool, "live", asking(["call-1"], go_on))
            run_id = await new_run(pool)
            await executor.kick(A, run_id)
            while not await approvals(pool, run_id):  # noqa: ASYNC110
                await asyncio.sleep(0.005)
            approval_id = (await approvals(pool, run_id))["call-1"][0]

            async def pause() -> None:
                go_on.set()  # noqa: B023
                await executor.idle()  # noqa: B023

            won, _ = await asyncio.gather(decide(pool, approval_id), pause())
            assert won
            assert await status(pool, run_id) == "RESUMING"
            await settle(executor, 1)
            assert await status(pool, run_id) == "COMPLETED"

    db(work)


def test_cancelling_a_waiting_run_ends_it_and_later_decisions_change_nothing(db: Any) -> None:
    async def work(pool: Pool) -> None:
        executor = Runs(pool, "live", asking(["call-1"]))
        run_id = await new_run(pool)
        await executor.kick(A, run_id)
        await executor.idle()
        approval_id = (await approvals(pool, run_id))["call-1"][0]

        # cancel and decide race: both lock the run, so exactly one of them takes effect
        # Whichever is first, nobody is executing the run, so the cancel ends it there and then
        cancelled, _decided = await asyncio.gather(cancel(pool, run_id), decide(pool, approval_id))
        assert (cancelled, await status(pool, run_id)) == ("CANCELLED", "CANCELLED")
        assert (await events(pool, run_id))[-1] == "run.cancelled"
        assert not await decide(pool, approval_id)
        assert not await executor.kick(A, run_id)
        assert await cancel(pool, run_id) == "CANCELLED"  # again: nothing changes
        assert (await events(pool, run_id)).count("run.cancelled") == 1
        # another person cannot cancel it or learn that it exists
        async with tenant_transaction(pool, A) as conn:
            assert await runs.cancel(conn, A, run_id, UUID(int=7)) is None

    db(work)


def test_cancelling_an_executing_run_stops_it_at_the_next_step(db: Any) -> None:
    async def work(pool: Pool) -> None:
        gate = asyncio.Event()
        executor = Runs(pool, "live", gated(gate))
        run_id = await new_run(pool)
        await executor.kick(A, run_id)
        assert await cancel(pool, run_id) == "RUNNING"
        gate.set()
        await executor.idle()
        assert await status(pool, run_id) == "CANCELLED"
        # the request is seen before the first step or after it, depending on who was faster
        assert await events(pool, run_id) in (
            ["run.started", "run.cancelled"],
            ["run.started", "node.entered", "run.cancelled"],
        )
        assert await work_rows(pool, run_id) == 0

    db(work)


def test_an_expired_approval_cannot_be_approved_and_expiry_resumes_the_run(db: Any) -> None:
    async def work(pool: Pool) -> None:
        executor = Runs(pool, "live", asking(["call-1"], ttl=0))
        run_id = await new_run(pool)
        await executor.kick(A, run_id)
        await executor.idle()
        approval_id = (await approvals(pool, run_id))["call-1"][0]

        assert not await decide(pool, approval_id)  # too late
        assert await status(pool, run_id) == "WAITING_APPROVAL"
        await settle(executor, 2)  # the expiry row, then the recovery row it created
        assert (await approvals(pool, run_id))["call-1"][1] == "EXPIRED"
        assert await status(pool, run_id) == "COMPLETED"
        assert len(await fetch(pool, "SELECT 1 FROM agent.pending_work WHERE ref_id = %s", approval_id)) == 0

    db(work)


# --- found by the independent review of 2026-12-19 --------------------------------------------------------


def test_many_approval_cycles_and_shutdowns_are_not_counted_as_crashes(db: Any) -> None:
    async def work(pool: Pool) -> None:
        rounds: dict[UUID, int] = {}

        async def body(segment: Segment) -> Outcome:
            n = rounds[segment.claim.run_id] = rounds.get(segment.claim.run_id, 0) + 1
            if n > 5:
                return DONE
            async with segment.write() as conn:
                await runs.request_approval(
                    conn, segment.claim, f"call-{n}", "t", {}, "h", "STAFF_APPROVAL", 60
                )
            return Outcome("paused")

        executor = Runs(pool, "live", body, max_recoveries=1)
        run_id = await new_run(pool)
        await executor.kick(A, run_id)
        for n in range(1, 6):
            await executor.idle()
            assert await status(pool, run_id) == "WAITING_APPROVAL", n
            assert await decide(pool, (await approvals(pool, run_id))[f"call-{n}"][0])
            await executor.sweep_once()
        await executor.idle()
        row = await fetch(pool, "SELECT status, epoch, counters FROM agent.run WHERE id = %s", run_id)
        assert row == [{"status": "COMPLETED", "epoch": 6, "counters": {}}]

    db(work)


def test_a_cancel_that_arrives_while_the_run_is_reaching_its_approval_is_not_lost(db: Any) -> None:
    async def work(pool: Pool) -> None:
        go_on = asyncio.Event()
        executor = Runs(pool, "live", asking(["call-1"], go_on))
        run_id = await new_run(pool)
        await executor.kick(A, run_id)
        while not await approvals(pool, run_id):  # noqa: ASYNC110
            await asyncio.sleep(0.01)
        assert await cancel(pool, run_id) == "RUNNING"
        go_on.set()
        await executor.idle()
        assert await status(pool, run_id) == "CANCELLED"  # not WAITING_APPROVAL for a day
        assert (await approvals(pool, run_id))["call-1"][1] == "CANCELLED"
        assert (await events(pool, run_id))[-1] == "run.cancelled"

    db(work)


def test_cancelling_a_run_nobody_has_taken_yet_ends_it_at_once(db: Any) -> None:
    async def work(pool: Pool) -> None:
        executor = Runs(pool, "live", gated(asyncio.Event()))
        run_id = await new_run(pool)  # queued; no instance has taken it
        assert await cancel(pool, run_id) == "CANCELLED"
        assert await status(pool, run_id) == "CANCELLED"
        assert not await executor.kick(A, run_id)
        assert await work_rows(pool, run_id) == 0
        assert await events(pool, run_id) == ["run.cancelled"]

    db(work)


def test_a_database_failure_leaves_the_run_to_be_recovered_instead_of_failing_it(db: Any) -> None:
    async def work(pool: Pool) -> None:
        seen: set[UUID] = set()

        async def body(segment: Segment) -> Outcome:
            if segment.claim.run_id not in seen:
                seen.add(segment.claim.run_id)
                raise OperationalError("the connection is gone")
            return DONE

        executor = Runs(pool, "live", body)
        run_id = await new_run(pool)
        await executor.kick(A, run_id)
        await executor.idle()
        assert await status(pool, run_id) == "RUNNING"  # nothing concluded
        await lease_runs_out(pool, run_id)
        await settle(executor, 1)
        row = await fetch(pool, "SELECT status, counters FROM agent.run WHERE id = %s", run_id)
        assert row == [{"status": "COMPLETED", "counters": {"recoveries": 1}}]

    db(work)


def test_an_instance_that_is_full_still_does_the_other_kinds_of_work(db: Any) -> None:
    async def work(pool: Pool) -> None:
        for _ in range(3):
            await new_run(pool)  # three RECOVER rows, due now
        assert len(await runs.due_work(pool, 20, True)) == 3
        assert await runs.due_work(pool, 2, False) == []

    db(work)


def test_one_piece_of_work_that_fails_does_not_stop_the_ones_behind_it(
    db: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any) -> None:
        raise RuntimeError("this row cannot be done")

    monkeypatch.setattr("agent_platform.persistence.ledger.reap", broken)

    async def work(pool: Pool) -> None:
        async with tenant_transaction(pool, A) as conn:
            await conn.execute(
                "INSERT INTO agent.pending_work (tenant_id, kind, ref_id, due_at) "
                "VALUES (%s, 'RESERVATION_REAP', gen_random_uuid(), now() - interval '1 hour')",
                (A,),
            )
        executor = Runs(pool, "live", gated(asyncio.Event(), DONE))
        run_id = await new_run(pool)  # its RECOVER row is due after the broken one
        assert await executor.sweep_once() == 1
        assert await status(pool, run_id) == "RUNNING"
        await executor.shutdown()

    db(work)


def test_an_executor_that_cannot_renew_its_lease_for_a_whole_lease_stops_itself(
    db: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def away(*_: Any) -> bool:
        raise OperationalError("the database is away")

    monkeypatch.setattr(runs, "heartbeat", away)

    async def work(pool: Pool) -> None:
        executor = Runs(pool, "live", gated(asyncio.Event()), lease=0.3, heartbeat=0.1)
        run_id = await new_run(pool)
        await executor.kick(A, run_id)
        await asyncio.wait_for(executor.idle(), 3)  # the body never ends by itself
        assert await status(pool, run_id) == "RUNNING"  # left for whoever recovers it

    db(work)


def test_a_run_longer_than_its_lease_keeps_it_while_its_executor_lives(db: Any) -> None:
    async def work(pool: Pool) -> None:
        async def body(_segment: Segment) -> Outcome:
            await asyncio.sleep(2)
            return DONE

        executor = Runs(pool, "live", body, lease=0.6, heartbeat=0.2)
        other = Runs(pool, "other", body, lease=0.6, heartbeat=0.2)
        run_id = await new_run(pool)
        await executor.kick(A, run_id)
        for _ in range(15):
            await other.sweep_once()  # finds the run's row due again and again, and never an expired lease
            await asyncio.sleep(0.1)
        await executor.idle()
        row = await fetch(pool, "SELECT status, epoch, counters FROM agent.run WHERE id = %s", run_id)
        assert row == [{"status": "COMPLETED", "epoch": 1, "counters": {}}]

    db(work)


def test_a_kick_that_cannot_reach_the_database_does_not_fail_the_request(
    db: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run and its work row are already committed when the route kicks: a database away there costs
    a few seconds of waiting for the sweep, and must not turn a created run into a 500."""

    async def work(pool: Pool) -> None:
        async def body(_segment: Segment) -> Outcome:
            return DONE

        executor = Runs(pool, "live", body)
        run_id = await new_run(pool)

        async def away(*_: Any, **__: Any) -> None:
            raise OperationalError("the connection is gone")

        monkeypatch.setattr("agent_platform.persistence.runs.claim", away)
        assert await executor.kick(A, run_id) is False  # no exception reaches the caller
        monkeypatch.undo()

        assert await status(pool, run_id) == "QUEUED"  # still there, still due
        await settle(executor, 1)  # the sweep takes it
        assert await status(pool, run_id) == "COMPLETED"

    db(work)


def test_a_cancel_arriving_while_the_run_pauses_is_counted_as_a_run_that_ended(db: Any) -> None:
    """The outcome is read inside the write, where the guard has just refreshed it. Read before, a cancel
    landing in that window ended the run without counting it."""

    async def work(pool: Pool) -> None:
        go_on = asyncio.Event()
        executor = Runs(pool, "live", asking(["call-1"], go_on))
        run_id = await new_run(pool)
        before = metrics.render()
        await executor.kick(A, run_id)
        while not await approvals(pool, run_id):  # noqa: ASYNC110
            await asyncio.sleep(0.01)
        assert await cancel(pool, run_id) == "RUNNING"  # it is still reaching its approval
        go_on.set()
        await executor.idle()
        assert await status(pool, run_id) == "CANCELLED"
        assert _cancelled(metrics.render()) == _cancelled(before) + 1

    db(work)


def _cancelled(text: bytes) -> float:
    for line in text.decode().splitlines():
        if line.startswith('agent_runs_total{agent="shipped",outcome="cancelled"}'):
            return float(line.rsplit(" ", 1)[1])
    return 0.0


def test_a_stopped_release_claims_no_run_and_the_run_goes_on_when_it_is_switched_on(db: Any) -> None:
    """RUNS_ENABLED=false (part of G01-10): the run stays queued with its work row, for whoever is on."""

    async def work(pool: Pool) -> None:
        async def never(_segment: Segment) -> Outcome:
            raise AssertionError("a stopped release executes nothing")

        stopped = Runs(pool, "stopped", never, enabled=False)
        run_id = await new_run(pool)
        assert await stopped.kick(A, run_id) is False
        await settle(stopped)
        assert await status(pool, run_id) == "QUEUED"
        assert await work_rows(pool, run_id) == 1 and await events(pool, run_id) == []

        async def done(_segment: Segment) -> Outcome:
            return DONE

        await settle(Runs(pool, "on-again", done), 1)
        assert await status(pool, run_id) == "COMPLETED"

    db(work)

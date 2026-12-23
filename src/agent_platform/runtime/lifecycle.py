"""Runs execute in this process as asyncio tasks, each under a lease (ADR-0006). Nothing here is needed by a
second instance: what is held in memory is only the tasks this instance is executing right now.

`Runs` knows the lifecycle and nothing about the agent. The agent is the `body` it is given: a coroutine
that does the work of one executing segment and says how it ended.
"""

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from agent_platform.observability import metrics
from agent_platform.observability.logging import log
from agent_platform.persistence import idempotency, ledger, memory, runs
from agent_platform.persistence.db import Conn, Pool, Unavailable, tenant_transaction
from agent_platform.persistence.runs import Claim, LeaseLost


@dataclass(frozen=True)
class Outcome:
    """How one executing segment ended. `paused` means the body stopped at an approval interrupt."""

    kind: Literal["completed", "failed", "cancelled", "paused"]
    text: str = ""
    reason: str | None = None
    sources: list[Any] = field(default_factory=list)
    # False for a run that answers nobody (a close run): it ends without a message
    message: bool = True


class Segment:
    """What the body may do with the run it was given."""

    def __init__(self, pool: Pool, claim: Claim) -> None:
        self.claim = claim
        self.cancel_requested = False
        # True until the first step of this segment: see Claim.interrupted
        self.replaying = claim.interrupted
        self._pool = pool

    @asynccontextmanager
    async def write(self) -> AsyncIterator[Conn]:
        """A transaction that holds the run's lock and has proved the claim. Raises LeaseLost otherwise."""
        async with tenant_transaction(self._pool, self.claim.tenant_id) as conn:
            self.cancel_requested = await runs.guard(conn, self.claim)
            yield conn

    async def emit(self, kind: str, payload: dict[str, Any] | None = None) -> None:
        c = self.claim
        async with self.write() as conn:
            await runs.emit(conn, c.tenant_id, c.conversation_id, c.run_id, kind, payload or {})


type Body = Callable[[Segment], Awaitable[Outcome]]


class Runs:
    def __init__(
        self,
        pool: Pool,
        instance: str,
        body: Body,
        *,
        lease: float = 30,
        heartbeat: float = 10,
        max_recoveries: int = 3,
        max_active: int = 8,
        sweep_every: float = 1,
        idle_hours: float | None = None,
        remember: bool = False,
        housekeeping: float = 3600,
        enabled: bool = True,
    ) -> None:
        # False (settings.runs_enabled): this instance claims no run. Runs stay queued, or as their last
        # executor left them, with their work rows; the other kinds of work are still done
        self._enabled = enabled
        self._idle_hours, self._remember, self._housekeeping = idle_hours, remember, housekeeping
        self._pool, self._instance, self._body = pool, instance, body
        self._lease, self._heartbeat, self._max_recoveries = lease, heartbeat, max_recoveries
        self._max_active, self._sweep_every = max_active, sweep_every
        self._tasks: dict[UUID, asyncio.Task[None]] = {}
        # Runs being claimed right now. Counted with the executing ones: between the check for room and
        # the claim there is a wait, and messages arriving together would otherwise all find room
        self._taking = 0
        # Runs are waiting for room here. While they are, a new message does not take a freed slot ahead of
        # them: the sweep takes due runs oldest first, and is woken the moment a run ends.
        # ponytail: known per instance. A run queued because another instance was full can still be
        # passed here until a sweep sees it; a count of due rows in the database if that ever matters
        self._waiting = False
        self._wake = asyncio.Event()
        self._sweeper: asyncio.Task[None] | None = None

    # --- finding and taking work ---------------------------------------------------------------------

    async def kick(self, tenant_id: UUID, run_id: UUID) -> bool:
        """Try to execute a run now instead of waiting for the sweep. Safe to call from anywhere: the claim
        decides who executes. It never raises: the work is already recorded and due, so a database away
        here costs a few seconds of waiting, and must not turn a created run into a failed request."""
        try:
            return await self._kick(tenant_id, run_id)
        except Exception as error:
            log.warning("kick_failed", run=str(run_id), error=type(error).__name__)
            return False

    async def _kick(self, tenant_id: UUID, run_id: UUID) -> bool:
        if not self._enabled:
            return False
        if self._waiting or self._full():
            self._waiting = True
            self._wake.set()
            return False  # its RECOVER row is due; the sweep of some instance takes it, oldest first
        self._taking += 1
        try:
            async with tenant_transaction(self._pool, tenant_id) as conn:
                mine = await runs.claim(conn, tenant_id, run_id, self._instance, self._lease)
            if mine is not None:
                self._spawn(mine)
        finally:
            self._taking -= 1
        return mine is not None

    def _full(self) -> bool:
        return len(self._tasks) + self._taking >= self._max_active

    async def sweep_once(self) -> int:
        """Claim due work and do it. Several instances may sweep at once."""
        done = 0
        due = await runs.due_work(self._pool, 20, self._enabled and not self._full())
        for work in due:
            try:
                done += await self._do(work)
            except Exception:
                # One row that cannot be done must not stop the rows behind it
                metrics.WORK_FAILED.labels(kind=work.kind).inc()
                log.exception("work_failed", kind=work.kind, work_id=str(work.id))
        if len(due) < 20 and not self._full():
            self._waiting = False  # everything due was looked at and there is still room
        return done

    async def _do(self, work: runs.Work) -> int:
        if work.kind != "RECOVER":
            return await self._other(work)
        if self._full() or not self._enabled:
            return 0
        self._taking += 1
        try:
            async with tenant_transaction(self._pool, work.tenant_id) as conn:
                if not await runs.lock_run_behind(conn, work):
                    return 0
                if not await runs.lock_work(conn, work):
                    return 0
                mine = await runs.recover(conn, work, self._instance, self._lease)
            if mine is not None:
                self._spawn(mine)
        finally:
            self._taking -= 1
        return 1

    async def _other(self, work: runs.Work) -> int:
        async with tenant_transaction(self._pool, work.tenant_id) as conn:
            # The run the work belongs to first, then the row: reaping a hold and expiring an approval both
            # write the run, and an executor holding the run writes these rows (runs.lock_run_behind)
            if not await runs.lock_run_behind(conn, work):
                return 0
            if not await runs.lock_work(conn, work):
                return 0
            if work.kind == "APPROVAL_EXPIRY":
                await runs.expire(conn, work)
            elif work.kind == "RESERVATION_REAP":
                await ledger.reap(conn, work.tenant_id, work.ref_id)
            elif work.kind == "RETENTION":
                gone = await memory.expire(conn, work.tenant_id)
                await idempotency.expire(conn, work.tenant_id)
                queued = await runs.housekeep(
                    conn, work, self._idle_hours, self._remember, self._housekeeping
                )
                if gone or queued:
                    # The close runs have their own RECOVER rows: this sweep or the next takes them
                    log.info("housekeeping", expired=gone, closed=len(queued))
            else:
                return 0  # kinds of later phases
        return 1

    def start_sweeping(self) -> None:
        async def loop() -> None:
            while True:
                try:
                    await self.sweep_once()
                except Exception:
                    log.exception("sweep_failed")
                try:  # the next sweep: after the usual pause, or at once when a run ended or one waits
                    async with asyncio.timeout(self._sweep_every):
                        await self._wake.wait()
                except TimeoutError:
                    pass
                self._wake.clear()

        self._sweeper = asyncio.create_task(loop())

    async def shutdown(self) -> None:
        """Stop sweeping, stop executing, and give every lease back so another instance takes over at once."""
        tasks = [t for t in (self._sweeper, *self._tasks.values()) if t is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def idle(self) -> None:
        """Wait until this instance is executing nothing. For tests and for shutdown."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks.values()), return_exceptions=True)

    # --- executing -----------------------------------------------------------------------------------

    def _spawn(self, mine: Claim) -> None:
        task = asyncio.create_task(self._execute(mine))
        self._tasks[mine.run_id] = task
        metrics.EXECUTING.set(len(self._tasks))

        def ended(_task: asyncio.Task[None]) -> None:
            self._tasks.pop(mine.run_id, None)
            metrics.EXECUTING.set(len(self._tasks))
            self._wake.set()

        task.add_done_callback(ended)

    async def _execute(self, mine: Claim) -> None:
        segment = Segment(self._pool, mine)
        started = time.monotonic()
        executor = asyncio.current_task()
        assert executor is not None  # noqa: S101
        lost = False

        async def beat() -> None:
            nonlocal lost
            renewed = time.monotonic()
            while True:
                await asyncio.sleep(self._heartbeat)
                try:
                    async with tenant_transaction(self._pool, mine.tenant_id) as conn:
                        segment.cancel_requested = await runs.heartbeat(conn, mine, self._lease)
                    renewed = time.monotonic()
                    continue
                except LeaseLost:
                    pass
                except Exception:
                    log.exception("heartbeat_failed", run_id=str(mine.run_id))
                    # The database may be away for a moment. Once the lease has run out unrenewed, someone
                    # else may hold the run: stop, as if told so
                    if time.monotonic() - renewed < self._lease:
                        continue
                lost = True
                executor.cancel()
                return

        def spent() -> int:
            return int((time.monotonic() - started) * 1000)

        heart = asyncio.create_task(beat())
        try:
            if mine.recoveries >= self._max_recoveries:
                outcome = Outcome("failed", reason="abandoned after repeated attempts")
            else:
                await segment.emit("run.started", {"attempt": mine.epoch})
                outcome = Outcome("cancelled") if segment.cancel_requested else await self._body(segment)
            await self._conclude(segment, outcome, spent())
        except LeaseLost:
            log.warning("run_lease_lost", run_id=str(mine.run_id), epoch=mine.epoch)
        except asyncio.CancelledError:
            if lost:
                log.warning("run_lease_lost", run_id=str(mine.run_id), epoch=mine.epoch)
            else:  # shutdown
                with contextlib.suppress(Exception):
                    async with tenant_transaction(self._pool, mine.tenant_id) as conn:
                        await runs.release(conn, mine, spent())
                raise
        except Unavailable:
            # Not the run's fault. Nothing is concluded: the lease runs out and the run is recovered from
            # its checkpoint, a bounded number of times
            log.exception("run_interrupted", run_id=str(mine.run_id))
        except Exception:
            log.exception("run_failed", run_id=str(mine.run_id))
            with contextlib.suppress(LeaseLost):
                await self._conclude(segment, Outcome("failed", reason="internal error"), spent())
        finally:
            heart.cancel()

    async def _conclude(self, segment: Segment, outcome: Outcome, spent_ms: int) -> None:
        """The last transaction of a segment: the answer, the final events and the status change together."""
        mine = segment.claim

        async def emit(conn: Conn, kind: str, payload: dict[str, Any]) -> None:
            await runs.emit(conn, mine.tenant_id, mine.conversation_id, mine.run_id, kind, payload)

        # A run that pauses has not ended, and is concluded again when it resumes: only what ends is
        # counted. One asked to stop while it was pausing ends here, cancelled. `cancel_requested` is
        # read inside the write, where the guard has just refreshed it: read before, a cancel arriving
        # in between ended the run without being counted
        ended = outcome.kind if outcome.kind != "paused" else None
        async with segment.write() as conn:
            if outcome.kind == "paused" and segment.cancel_requested:
                ended = "cancelled"
                # Asked to stop while it was reaching the approval: it must not sit waiting for a day
                await runs.end_cancelled(conn, mine.tenant_id, mine.conversation_id, mine.run_id, spent_ms)
            elif outcome.kind == "paused":
                await runs.pause(conn, mine, spent_ms)
            elif outcome.kind == "completed" and not outcome.message:
                await emit(conn, "run.completed", {})
                await runs.finish(conn, mine, "COMPLETED", None, spent_ms)
            elif outcome.kind == "completed":
                message_id = await runs.answer(conn, mine, outcome.text, outcome.sources)
                await emit(
                    conn,
                    "message.completed",
                    {"message_id": str(message_id), "text": outcome.text, "sources": outcome.sources},
                )
                # The reason of a run that a limit stopped: it answered, with the sentence for that limit
                await emit(conn, "run.completed", {"reason": outcome.reason} if outcome.reason else {})
                await runs.finish(conn, mine, "COMPLETED", outcome.reason, spent_ms)
            elif outcome.kind == "cancelled":
                await emit(conn, "run.cancelled", {})
                await runs.finish(conn, mine, "CANCELLED", "cancelled", spent_ms)
            else:
                await emit(conn, "run.failed", {"reason": outcome.reason})
                await runs.finish(conn, mine, "FAILED", outcome.reason, spent_ms)
        if ended:  # after the write: what is counted is what was recorded
            metrics.RUNS.labels(outcome=ended, agent="own" if mine.agent_version_id else "shipped").inc()
            metrics.RUN_SECONDS.labels(outcome=ended).observe(spent_ms / 1000)

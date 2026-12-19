"""The run lifecycle as SQL (ADR-0006): start, claim, heartbeat, guarded writes, pause, decide, cancel,
finish, and the work index that lets background tasks find work before they know the tenant.

Rules every function here keeps:
- one executor per run: a claim raises `epoch`; an executor's write first locks the run and checks the epoch
  is still its own (`guard`), so a stale executor writes nothing;
- pause, decide and cancel all lock the run row, so they cannot pass each other;
- a work row is written in the transaction that creates the work and deleted in the one that completes it.

Every function takes a connection that is already inside the tenant (`db.tenant_transaction` or
`db.member_transaction`), except `due_work`, which reads the index with no tenant set.
"""

from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb

from agent_platform.persistence.db import Conn, Pool, Principal
from agent_platform.persistence.notify import CHANNEL

type Decision = Literal["APPROVED", "REJECTED", "EXPIRED"]
type Final = Literal["COMPLETED", "FAILED", "CANCELLED"]


class LeaseLost(Exception):
    """Another executor has the run, or the run is no longer running. Stop without writing."""


class ConversationBusy(Exception):
    """The conversation already has a run that has not ended."""


class TooManyRuns(Exception):
    """The tenant is at its cap of runs that have not ended."""


@dataclass(frozen=True)
class Claim:
    """An executor's hold on a run. `epoch` is what every write of that executor is checked against."""

    run_id: UUID
    tenant_id: UUID
    conversation_id: UUID
    user_id: UUID
    epoch: int
    # How often the run was taken from an executor that died holding it
    recoveries: int = 0
    # True when the run was already executing when it was claimed: whatever its last step had streamed
    # is streamed again
    interrupted: bool = False
    # TURN answers a message; CLOSE writes the episode of a conversation that was closed
    kind: str = "TURN"


@dataclass(frozen=True)
class Work:
    id: UUID
    tenant_id: UUID
    kind: str
    ref_id: UUID


async def _one(conn: Conn, query: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    return await (await conn.execute(query, params)).fetchone()


async def _set_work(conn: Conn, tenant_id: UUID, kind: str, ref_id: UUID, due_in: float = 0) -> None:
    await conn.execute(
        "INSERT INTO agent.pending_work (tenant_id, kind, ref_id, due_at) "
        "VALUES (%s, %s, %s, now() + make_interval(secs => %s)) "
        "ON CONFLICT (kind, ref_id) DO UPDATE SET due_at = EXCLUDED.due_at",
        (tenant_id, kind, ref_id, due_in),
    )


async def _drop_work(conn: Conn, tenant_id: UUID, kind: str, ref_id: UUID) -> None:
    await conn.execute(
        "DELETE FROM agent.pending_work WHERE tenant_id = %s AND kind = %s AND ref_id = %s",
        (tenant_id, kind, ref_id),
    )


# --- starting ---------------------------------------------------------------------------------------------


async def start(conn: Conn, who: Principal, conversation_id: UUID, text: str, tenant_cap: int) -> UUID | None:
    """The user's message and its run, queued. None when the conversation is not the caller's own open one."""
    # The lock makes two posts to one conversation take turns; the unique index is the backstop
    owned = await _one(
        conn,
        "SELECT 1 FROM agent.conversation WHERE tenant_id = %s AND id = %s AND user_id = %s "
        "AND status = 'OPEN' FOR UPDATE",
        (who.tenant_id, conversation_id, who.user_id),
    )
    if owned is None:
        return None
    counts = await _one(
        conn,
        "SELECT count(*) FILTER (WHERE conversation_id = %s) AS here, "
        "count(*) FILTER (WHERE status <> 'WAITING_APPROVAL') AS executing FROM agent.run "
        "WHERE tenant_id = %s AND status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'RESUMING')",
        (conversation_id, who.tenant_id),
    )
    assert counts is not None  # noqa: S101  an aggregate always answers a row
    if counts["here"]:
        raise ConversationBusy
    if counts["executing"] >= tenant_cap:
        raise TooManyRuns
    run = await _one(
        conn,
        "INSERT INTO agent.run (tenant_id, conversation_id, user_id) VALUES (%s, %s, %s) RETURNING id",
        (who.tenant_id, conversation_id, who.user_id),
    )
    assert run is not None  # noqa: S101
    await conn.execute(
        "INSERT INTO agent.message (tenant_id, conversation_id, run_id, role, content) "
        "VALUES (%s, %s, %s, 'USER', %s)",
        (who.tenant_id, conversation_id, run["id"], text),
    )
    await _set_work(conn, who.tenant_id, "RECOVER", run["id"])
    return run["id"]  # type: ignore[no-any-return]


async def close(
    conn: Conn, who: Principal, conversation_id: UUID, remember: bool
) -> tuple[UUID | None] | None:
    """Closes the caller's own conversation: no further message is taken. With `remember`, and something
    to remember, queues the run that writes its episode. None: not theirs. (None,): closed, nothing queued."""
    owned = await _one(
        conn,
        "SELECT status FROM agent.conversation WHERE tenant_id = %s AND id = %s AND user_id = %s FOR UPDATE",
        (who.tenant_id, conversation_id, who.user_id),
    )
    if owned is None:
        return None
    if owned["status"] == "CLOSED":
        return (None,)
    counts = await _one(
        conn,
        "SELECT (SELECT count(*) FROM agent.run WHERE tenant_id = %s AND conversation_id = %s AND status IN "
        "('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'RESUMING')) AS active, (SELECT count(*) FROM "
        "agent.message WHERE tenant_id = %s AND conversation_id = %s) AS messages",
        (who.tenant_id, conversation_id, who.tenant_id, conversation_id),
    )
    assert counts is not None  # noqa: S101
    if counts["active"]:
        raise ConversationBusy
    await conn.execute(
        "UPDATE agent.conversation SET status = 'CLOSED', updated_at = now(), updated_by = %s "
        "WHERE tenant_id = %s AND id = %s",
        (str(who.user_id), who.tenant_id, conversation_id),
    )
    if not remember or counts["messages"] < 2:
        return (None,)
    run = await _one(
        conn,
        "INSERT INTO agent.run (tenant_id, conversation_id, user_id, kind) VALUES (%s, %s, %s, 'CLOSE') "
        "RETURNING id",
        (who.tenant_id, conversation_id, who.user_id),
    )
    assert run is not None  # noqa: S101
    await _set_work(conn, who.tenant_id, "RECOVER", run["id"])
    return (run["id"],)


# --- one executor per run ---------------------------------------------------------------------------------


async def claim(conn: Conn, tenant_id: UUID, run_id: UUID, instance: str, lease: float) -> Claim | None:
    """Take the run if nobody holds it. A waiting or ended run can never be claimed.

    Taking a run whose executor still held it (its lease ran out) is a recovery and is counted: that count,
    not the epoch, bounds retries. A resume after an approval or after a shutdown is not a recovery."""
    row = await _one(
        conn,
        "UPDATE agent.run r SET epoch = r.epoch + 1, owner_instance = %s, status = 'RUNNING', "
        "updated_at = now(), lease_expires_at = now() + make_interval(secs => %s), "
        "counters = CASE WHEN r.owner_instance IS NULL THEN r.counters ELSE jsonb_set(r.counters, "
        "'{recoveries}', to_jsonb(COALESCE((r.counters->>'recoveries')::int, 0) + 1)) END "
        "FROM (SELECT id, status AS was FROM agent.run WHERE tenant_id = %s AND id = %s FOR UPDATE) old "
        "WHERE r.id = old.id AND r.status IN ('QUEUED', 'RUNNING', 'RESUMING') "
        "AND (r.owner_instance IS NULL OR r.lease_expires_at < now()) "
        "RETURNING r.conversation_id, r.user_id, r.epoch, r.counters, r.kind, old.was",
        (instance, lease, tenant_id, run_id),
    )
    if row is None:
        return None
    await _set_work(conn, tenant_id, "RECOVER", run_id, lease)
    return Claim(
        run_id,
        tenant_id,
        row["conversation_id"],
        row["user_id"],
        row["epoch"],
        recoveries=int(row["counters"].get("recoveries", 0)),
        interrupted=row["was"] == "RUNNING",
        kind=row["kind"],
    )


async def guard(conn: Conn, mine: Claim) -> bool:
    """Lock the run for this transaction and prove the claim still holds. Answers whether a cancel was
    requested. Every write of an executor comes after this, in the same transaction."""
    row = await _one(
        conn,
        "SELECT cancel_requested FROM agent.run WHERE tenant_id = %s AND id = %s AND epoch = %s "
        "AND status = 'RUNNING' FOR UPDATE",
        (mine.tenant_id, mine.run_id, mine.epoch),
    )
    if row is None:
        raise LeaseLost
    return bool(row["cancel_requested"])


async def heartbeat(conn: Conn, mine: Claim, lease: float) -> bool:
    """Renew the lease and push the recovery row with it. Answers whether a cancel was requested."""
    row = await _one(
        conn,
        "UPDATE agent.run SET lease_expires_at = now() + make_interval(secs => %s) "
        "WHERE tenant_id = %s AND id = %s AND epoch = %s AND status = 'RUNNING' RETURNING cancel_requested",
        (lease, mine.tenant_id, mine.run_id, mine.epoch),
    )
    if row is None:
        raise LeaseLost
    await _set_work(conn, mine.tenant_id, "RECOVER", mine.run_id, lease)
    return bool(row["cancel_requested"])


async def release(conn: Conn, mine: Claim, executing_ms: int) -> None:
    """Give the run back on shutdown, so another instance picks it up at once."""
    await guard(conn, mine)
    await conn.execute(
        "UPDATE agent.run SET owner_instance = NULL, lease_expires_at = NULL, "
        "executing_ms = executing_ms + %s, updated_at = now() WHERE tenant_id = %s AND id = %s",
        (executing_ms, mine.tenant_id, mine.run_id),
    )
    await _set_work(conn, mine.tenant_id, "RECOVER", mine.run_id)


# --- what an executor writes (after guard) ----------------------------------------------------------------


async def emit(
    conn: Conn, tenant_id: UUID, conversation_id: UUID, run_id: UUID, kind: str, payload: Any
) -> None:
    await conn.execute(
        "INSERT INTO agent.run_event (tenant_id, conversation_id, run_id, type, payload) "
        "VALUES (%s, %s, %s, %s, %s)",
        (tenant_id, conversation_id, run_id, kind, Jsonb(payload)),
    )
    # Delivered when this transaction commits; carries an identifier only
    await conn.execute("SELECT pg_notify(%s, %s)", (CHANNEL, str(conversation_id)))


async def answer(conn: Conn, mine: Claim, text: str, sources: list[Any]) -> UUID:
    """The run's one assistant message. A replayed final step finds it already there."""
    row = await _one(
        conn,
        "INSERT INTO agent.message (tenant_id, conversation_id, run_id, role, content, sources) "
        "VALUES (%s, %s, %s, 'ASSISTANT', %s, %s) ON CONFLICT (run_id, role) DO UPDATE SET content = "
        "EXCLUDED.content, sources = EXCLUDED.sources RETURNING id",
        (mine.tenant_id, mine.conversation_id, mine.run_id, text, Jsonb(sources)),
    )
    assert row is not None  # noqa: S101
    return row["id"]  # type: ignore[no-any-return]


async def finish(conn: Conn, mine: Claim, status: Final, reason: str | None, executing_ms: int) -> None:
    await conn.execute(
        "UPDATE agent.run SET status = %s, reason = %s, owner_instance = NULL, lease_expires_at = NULL, "
        "executing_ms = executing_ms + %s, finished_at = now(), updated_at = now() "
        "WHERE tenant_id = %s AND id = %s",
        (status, reason, executing_ms, mine.tenant_id, mine.run_id),
    )
    await _drop_work(conn, mine.tenant_id, "RECOVER", mine.run_id)


async def request_approval(
    conn: Conn, mine: Claim, call_id: str, tool: str, arguments: Any, action_hash: str, mode: str, ttl: float
) -> None:
    """One approval per tool call; a replayed policy step inserts nothing."""
    row = await _one(
        conn,
        "INSERT INTO agent.approval (tenant_id, conversation_id, run_id, tool_call_id, tool, arguments, "
        "action_hash, mode, requester_id, expires_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now() + make_interval(secs => %s)) "
        "ON CONFLICT (run_id, tool_call_id) WHERE status <> 'SUPERSEDED' DO NOTHING RETURNING id",
        (
            mine.tenant_id,
            mine.conversation_id,
            mine.run_id,
            call_id,
            tool,
            Jsonb(arguments),
            action_hash,
            mode,
            mine.user_id,
            ttl,
        ),
    )
    if row is not None:
        await _set_work(conn, mine.tenant_id, "APPROVAL_EXPIRY", row["id"], ttl)


async def pause(conn: Conn, mine: Claim, executing_ms: int) -> str:
    """After the interrupt is checkpointed. The run waits if an approval is still pending; if every one was
    decided while the executor was still running, it goes straight to RESUMING and is picked up again."""
    pending = await _pending(conn, mine.tenant_id, mine.run_id)
    status = "WAITING_APPROVAL" if pending else "RESUMING"
    await conn.execute(
        "UPDATE agent.run SET status = %s, owner_instance = NULL, lease_expires_at = NULL, "
        "executing_ms = executing_ms + %s, updated_at = now() WHERE tenant_id = %s AND id = %s",
        (status, executing_ms, mine.tenant_id, mine.run_id),
    )
    if pending:
        await _drop_work(conn, mine.tenant_id, "RECOVER", mine.run_id)
    else:
        await _set_work(conn, mine.tenant_id, "RECOVER", mine.run_id)
    return status


async def _pending(conn: Conn, tenant_id: UUID, run_id: UUID) -> int:
    row = await _one(
        conn,
        "SELECT count(*) AS n FROM agent.approval WHERE tenant_id = %s AND run_id = %s "
        "AND status = 'PENDING'",
        (tenant_id, run_id),
    )
    assert row is not None  # noqa: S101
    return int(row["n"])


# --- deciding and cancelling: not the executor, so they act on the run as they find it under its lock ------


async def decide(
    conn: Conn, tenant_id: UUID, approval_id: UUID, decision: Decision, reviewer: UUID | None
) -> bool:
    """Compare-and-set on PENDING. True only for the request that wins; a double click, a decision after
    expiry or after a cancel changes nothing. The run resumes only when none of its approvals is pending.
    Who may decide is the caller's check (ADR-0011), not this function's."""
    found = await _one(
        conn, "SELECT run_id FROM agent.approval WHERE tenant_id = %s AND id = %s", (tenant_id, approval_id)
    )
    if found is None:
        return False
    run = await _one(
        conn,
        "SELECT status FROM agent.run WHERE tenant_id = %s AND id = %s FOR UPDATE",
        (tenant_id, found["run_id"]),
    )
    assert run is not None  # noqa: S101  the approval's foreign key
    won = await _one(
        conn,
        "UPDATE agent.approval SET status = %s, reviewer_id = %s, decided_at = now() "
        "WHERE tenant_id = %s AND id = %s AND status = 'PENDING' AND (expires_at > now()) = %s RETURNING id",
        (decision, reviewer, tenant_id, approval_id, decision != "EXPIRED"),
    )
    if won is None:
        return False
    # Still RUNNING means the executor has not paused yet: its pause transaction will see this decision
    if run["status"] == "WAITING_APPROVAL" and not await _pending(conn, tenant_id, found["run_id"]):
        await conn.execute(
            "UPDATE agent.run SET status = 'RESUMING', updated_at = now() WHERE tenant_id = %s AND id = %s",
            (tenant_id, found["run_id"]),
        )
        await _set_work(conn, tenant_id, "RECOVER", found["run_id"])
    return True


async def cancel(conn: Conn, tenant_id: UUID, run_id: UUID, user_id: UUID | None) -> str | None:
    """A waiting run ends here and now; an executing one is asked to stop at its next step. Answers the
    status the run has afterwards, None when there is no such run (of that person, when one is given)."""
    run = await _one(
        conn,
        "SELECT status, conversation_id, owner_instance FROM agent.run WHERE tenant_id = %s AND id = %s "
        "AND (%s::uuid IS NULL OR user_id = %s) FOR UPDATE",
        (tenant_id, run_id, user_id, user_id),
    )
    if run is None:
        return None
    executing = run["status"] in ("QUEUED", "RUNNING", "RESUMING")
    if run["status"] == "WAITING_APPROVAL" or (executing and run["owner_instance"] is None):
        # Nobody is executing it (waiting, queued, or given back at a shutdown): it ends here and now.
        # The one event not written by an executor (ADR-0007)
        await end_cancelled(conn, tenant_id, run["conversation_id"], run_id, 0)
        return "CANCELLED"
    if executing:
        await conn.execute(
            "UPDATE agent.run SET cancel_requested = true, updated_at = now() "
            "WHERE tenant_id = %s AND id = %s",
            (tenant_id, run_id),
        )
    return str(run["status"])


async def end_cancelled(
    conn: Conn, tenant_id: UUID, conversation_id: UUID, run_id: UUID, executing_ms: int
) -> None:
    """Under the run's lock: the run and its undecided approvals are cancelled together."""
    await conn.execute(
        "UPDATE agent.approval SET status = 'CANCELLED', decided_at = now() "
        "WHERE tenant_id = %s AND run_id = %s AND status = 'PENDING'",
        (tenant_id, run_id),
    )
    await conn.execute(
        "UPDATE agent.run SET status = 'CANCELLED', reason = 'cancelled', owner_instance = NULL, "
        "lease_expires_at = NULL, executing_ms = executing_ms + %s, finished_at = now(), updated_at = now() "
        "WHERE tenant_id = %s AND id = %s",
        (executing_ms, tenant_id, run_id),
    )
    await emit(conn, tenant_id, conversation_id, run_id, "run.cancelled", {})
    await _drop_work(conn, tenant_id, "RECOVER", run_id)


# --- the work index ---------------------------------------------------------------------------------------


async def due_work(pool: Pool, limit: int, runs_too: bool) -> list[Work]:
    """Due rows across tenants. Read with no tenant set: ids and times only. An instance that can take no
    more runs leaves RECOVER rows out, so they do not stand in front of the other kinds."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, tenant_id, kind, ref_id FROM agent.pending_work WHERE due_at <= now() "
            "AND (%s OR kind <> 'RECOVER') ORDER BY due_at LIMIT %s",
            (runs_too, limit),
        )
        return [Work(**row) for row in await cur.fetchall()]


async def lock_work(conn: Conn, work: Work) -> bool:
    """Inside the row's tenant. False when another instance has it or it is no longer due."""
    row = await _one(
        conn,
        "SELECT 1 FROM agent.pending_work WHERE tenant_id = %s AND id = %s AND due_at <= now() "
        "FOR UPDATE SKIP LOCKED",
        (work.tenant_id, work.id),
    )
    return row is not None


async def recover(conn: Conn, work: Work, instance: str, lease: float) -> Claim | None:
    """A due RECOVER row: claim its run. If it cannot be claimed, the row is dropped when the run no longer
    needs recovery (waiting, ended, gone) and pushed to the lease's end when someone else is executing it."""
    mine = await claim(conn, work.tenant_id, work.ref_id, instance, lease)
    if mine is not None:
        return mine
    run = await _one(
        conn,
        "SELECT status, lease_expires_at FROM agent.run WHERE tenant_id = %s AND id = %s",
        (work.tenant_id, work.ref_id),
    )
    if run is None or run["status"] not in ("QUEUED", "RUNNING", "RESUMING"):
        await conn.execute("DELETE FROM agent.pending_work WHERE id = %s", (work.id,))
    else:
        await conn.execute(
            "UPDATE agent.pending_work SET due_at = GREATEST(%s, now() + interval '1 second') WHERE id = %s",
            (run["lease_expires_at"], work.id),
        )
    return None


async def expire(conn: Conn, work: Work) -> None:
    """A due APPROVAL_EXPIRY row: expiry is a decision like any other. The row goes once the approval is no
    longer pending, whoever decided it."""
    await decide(conn, work.tenant_id, work.ref_id, "EXPIRED", None)
    await conn.execute(
        "DELETE FROM agent.pending_work w WHERE w.id = %s AND NOT EXISTS (SELECT 1 FROM agent.approval a "
        "WHERE a.tenant_id = w.tenant_id AND a.id = w.ref_id AND a.status = 'PENDING')",
        (work.id,),
    )
    # ponytail: an approval still pending here was not yet due (clock skew); retried on the next sweep
    await conn.execute(
        "UPDATE agent.pending_work SET due_at = now() + interval '5 seconds' WHERE id = %s", (work.id,)
    )


# --- what the graph reads and pins --------------------------------------------------------------------------


async def pin(conn: Conn, mine: Claim, versions: dict[str, str]) -> None:
    await conn.execute(
        "UPDATE agent.run SET versions = %s WHERE tenant_id = %s AND id = %s",
        (Jsonb(versions), mine.tenant_id, mine.run_id),
    )


async def approvals_of(conn: Conn, tenant_id: UUID, run_id: UUID) -> dict[str, dict[str, Any]]:
    """The live approval of each tool call of a run, by tool-call id."""
    cur = await conn.execute(
        "SELECT id, tool_call_id, status, arguments FROM agent.approval WHERE tenant_id = %s AND run_id = %s "
        "AND status <> 'SUPERSEDED'",
        (tenant_id, run_id),
    )
    return {row["tool_call_id"]: row for row in await cur.fetchall()}


async def events_after(
    conn: Conn, tenant_id: UUID, conversation_id: UUID, after: int
) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "SELECT id, type, payload FROM agent.run_event WHERE tenant_id = %s AND conversation_id = %s "
        "AND id > %s ORDER BY id LIMIT 200",
        (tenant_id, conversation_id, after),
    )
    return await cur.fetchall()

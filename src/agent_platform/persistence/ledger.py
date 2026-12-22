"""The budget ledger (ADR-0013): hold before a model call, settle after it, reap what was never settled.

A hold is one conditional UPDATE per scope, `spent + reserved + amount <= limit`. PostgreSQL re-checks that
condition after waiting on the row, so two instances cannot both take the last of a budget. Scopes are
always taken in the same order (as given by the caller: run, user, tenant), which is what keeps two holds
from deadlocking. Every state change of a reservation is a compare-and-set on HELD: settling twice, or
settling after the reaper, changes nothing.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from psycopg import errors

from agent_platform.persistence.db import Conn

EPOCH = date(1970, 1, 1)


class BudgetExceeded(Exception):
    def __init__(self, scope: str) -> None:
        super().__init__(scope)
        self.scope = scope


@dataclass(frozen=True)
class Limit:
    scope: str
    key: UUID
    period_start: date
    hard: Decimal
    soft: Decimal | None = None


@dataclass(frozen=True)
class Invocation:
    node: str
    model: str
    status: str
    price_version: str
    cost: Decimal = Decimal(0)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    latency_ms: int | None = None
    error: str | None = None
    # Answered with the tenant's own provider key (ADR-0024): the provider bills the tenant, not us
    own_key: bool = False


async def _move(conn: Conn, balances: list[UUID], held: Decimal, spent: Decimal) -> None:
    for balance in balances:  # one row at a time, in the order they were taken
        await conn.execute(
            "UPDATE agent.budget_balance SET reserved = reserved - %s, spent = spent + %s, "
            "updated_at = now() WHERE id = %s",
            (held, spent, balance),
        )


async def _record(conn: Conn, tenant_id: UUID, run_id: UUID, reservation_id: UUID, inv: Invocation) -> None:
    await conn.execute(
        "INSERT INTO agent.model_invocation (tenant_id, run_id, reservation_id, node, model, status, "
        "input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost, price_version, "
        "latency_ms, error, own_key) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            tenant_id,
            run_id,
            reservation_id,
            inv.node,
            inv.model,
            inv.status,
            inv.input_tokens,
            inv.output_tokens,
            inv.cache_read_tokens,
            inv.cache_write_tokens,
            inv.cost,
            inv.price_version,
            inv.latency_ms,
            inv.error,
            inv.own_key,
        ),
    )


async def _close(
    conn: Conn, tenant_id: UUID, where: str, params: tuple[Any, ...], status: str, inv: Invocation | None
) -> list[dict[str, Any]]:
    """Compare-and-set HELD reservations to `status`. With no invocation given, each is charged at the
    amount it held and recorded as USAGE_UNKNOWN: the provider may have been paid, and nothing says how
    much."""
    cur = await conn.execute(
        # `where` is one of the three constants passed by the functions below
        f"UPDATE agent.reservation SET status = %s, settled_at = now() WHERE tenant_id = %s "  # noqa: S608
        f"AND {where} AND status = 'HELD' RETURNING id, run_id, amount, balances",
        (status, tenant_id, *params),
    )
    closed = await cur.fetchall()
    for row in closed:
        this = inv or Invocation("unknown", "unknown", "USAGE_UNKNOWN", "none", cost=row["amount"])
        await _move(conn, row["balances"], row["amount"], this.cost)
        await _record(conn, tenant_id, row["run_id"], row["id"], this)
        await conn.execute(
            "DELETE FROM agent.pending_work WHERE tenant_id = %s AND kind = 'RESERVATION_REAP' "
            "AND ref_id = %s",
            (tenant_id, row["id"]),
        )
    return closed


async def reserve(
    conn: Conn, tenant_id: UUID, run_id: UUID, call_no: int, amount: Decimal, limits: list[Limit], ttl: float
) -> tuple[UUID, list[str]]:
    """Hold `amount` on every scope or on none (the caller's transaction rolls back on BudgetExceeded).
    Answers the reservation and the scopes that are now over their soft limit: those only warn.

    A hold of this same model call that is still HELD was left by an executor that died between the
    provider's answer and the settlement, or by a stale one. It is charged in full and marked ORPHANED before
    a new hold is taken: a possible double payment is visible, never silent."""
    await _close(conn, tenant_id, "run_id = %s AND call_no = %s", (run_id, call_no), "ORPHANED", None)
    balances: list[UUID] = []
    warned: list[str] = []
    for limit in limits:
        where = (tenant_id, limit.scope, limit.key, limit.period_start)
        # The first call of a period finds no row: make it, so that it is not refused
        await conn.execute(
            "INSERT INTO agent.budget_balance (tenant_id, scope, key, period_start) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT DO NOTHING",
            where,
        )
        cur = await conn.execute(
            "UPDATE agent.budget_balance SET reserved = reserved + %s, updated_at = now() "
            "WHERE tenant_id = %s AND scope = %s AND key = %s AND period_start = %s "
            "AND spent + reserved + %s <= %s RETURNING id, spent + reserved AS used",
            (amount, *where, amount, limit.hard),
        )
        row = await cur.fetchone()
        if row is None:
            raise BudgetExceeded(limit.scope)
        balances.append(row["id"])
        if limit.soft is not None and row["used"] > limit.soft:
            warned.append(limit.scope)
    cur = await conn.execute(
        "INSERT INTO agent.reservation (tenant_id, run_id, call_no, attempt, amount, balances, expires_at) "
        "SELECT %s, %s, %s, count(*) + 1, %s, %s, now() + make_interval(secs => %s) FROM agent.reservation "
        "WHERE run_id = %s AND call_no = %s RETURNING id",
        (tenant_id, run_id, call_no, amount, balances, ttl, run_id, call_no),
    )
    made = await cur.fetchone()
    assert made is not None  # noqa: S101
    await conn.execute(
        "INSERT INTO agent.pending_work (tenant_id, kind, ref_id, due_at) "
        "VALUES (%s, 'RESERVATION_REAP', %s, now() + make_interval(secs => %s))",
        (tenant_id, made["id"], ttl),
    )
    return made["id"], warned


async def settle(conn: Conn, tenant_id: UUID, reservation_id: UUID, inv: Invocation) -> bool:
    """Release the hold and charge what the attempt cost. False when it was already settled or reaped."""
    return bool(await _close(conn, tenant_id, "id = %s", (reservation_id,), "SETTLED", inv))


async def reap(conn: Conn, tenant_id: UUID, reservation_id: UUID) -> None:
    """A due RESERVATION_REAP row: a hold nobody settled is charged in full and flagged."""
    await _close(conn, tenant_id, "id = %s AND expires_at <= now()", (reservation_id,), "REAPED", None)
    # The row goes once the reservation is no longer held, whoever closed it; otherwise it is tried again
    await conn.execute(
        "DELETE FROM agent.pending_work w WHERE w.tenant_id = %s AND w.kind = 'RESERVATION_REAP' "
        "AND w.ref_id = %s AND NOT EXISTS (SELECT 1 FROM agent.reservation r WHERE r.id = w.ref_id "
        "AND r.status = 'HELD')",
        (tenant_id, reservation_id),
    )
    await conn.execute(
        "UPDATE agent.pending_work SET due_at = now() + interval '5 seconds' WHERE tenant_id = %s "
        "AND kind = 'RESERVATION_REAP' AND ref_id = %s",
        (tenant_id, reservation_id),
    )


# --- limits that differ from the service's defaults ---------------------------------------------------------

type Configured = dict[str, tuple[Decimal | None, Decimal]]


async def limits(conn: Conn, tenant_id: UUID, user_id: UUID | None) -> Configured:
    """(soft, hard) per scope, where the tenant has its own. For USER, a row for that person wins over the
    tenant's row for everyone."""
    cur = await conn.execute(
        "SELECT scope, soft_limit, hard_limit FROM agent.budget WHERE tenant_id = %s "
        "AND (key IS NULL OR key = %s) ORDER BY key NULLS FIRST",
        (tenant_id, user_id),
    )
    return {row["scope"]: (row["soft_limit"], row["hard_limit"]) for row in await cur.fetchall()}


async def set_limit(
    conn: Conn, tenant_id: UUID, scope: str, key: UUID | None, soft: Decimal | None, hard: Decimal, by: str
) -> bool:
    """False when there is no such tenant or person."""
    try:
        await conn.execute(
            "INSERT INTO agent.budget (tenant_id, scope, key, soft_limit, hard_limit, updated_by) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (tenant_id, scope, key) DO UPDATE SET "
            "soft_limit = EXCLUDED.soft_limit, hard_limit = EXCLUDED.hard_limit, "
            "updated_by = EXCLUDED.updated_by, updated_at = now()",
            (tenant_id, scope, key, soft, hard, by),
        )
    except errors.ForeignKeyViolation:
        return False
    return True


async def used_today(conn: Conn, tenant_id: UUID) -> tuple[Decimal, Decimal]:
    """(spent, on hold) of the tenant in the current UTC day."""
    cur = await conn.execute(
        "SELECT spent, reserved FROM agent.budget_balance WHERE tenant_id = %s AND scope = 'TENANT' "
        "AND key = %s AND period_start = (now() AT TIME ZONE 'UTC')::date",
        (tenant_id, tenant_id),
    )
    row = await cur.fetchone()
    return (row["spent"], row["reserved"]) if row else (Decimal(0), Decimal(0))


async def over_soft(conn: Conn, tenant_id: UUID, user_id: UUID) -> list[str]:
    """The scopes (USER, TENANT) whose use of the current UTC day is already past their soft limit."""
    cur = await conn.execute(
        "SELECT DISTINCT ON (b.scope) b.scope, b.soft_limit, bb.spent + bb.reserved AS used "
        "FROM agent.budget b JOIN agent.budget_balance bb ON bb.tenant_id = b.tenant_id "
        "AND bb.scope = b.scope AND bb.key = CASE b.scope WHEN 'TENANT' THEN b.tenant_id ELSE %s END "
        "AND bb.period_start = (now() AT TIME ZONE 'UTC')::date "
        "WHERE b.tenant_id = %s AND (b.key IS NULL OR b.key = %s) ORDER BY b.scope, b.key NULLS LAST",
        (user_id, tenant_id, user_id),
    )
    return sorted(
        r["scope"]
        for r in await cur.fetchall()
        if r["soft_limit"] is not None and r["used"] > r["soft_limit"]
    )


# --- what was used ------------------------------------------------------------------------------------------


async def report(conn: Conn, tenant_id: UUID, days: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Model calls of the last `days` UTC days (today included): per day, model and outcome, and per person.
    Counted from the calls of runs that still exist: a deleted conversation takes its calls out of here,
    never out of the balance, which is what limits are held against."""
    since = "(now() AT TIME ZONE 'UTC')::date - %s::int + 1"
    cur = await conn.execute(
        "SELECT (created_at AT TIME ZONE 'UTC')::date AS day, model, status, own_key, count(*) AS calls, "  # noqa: S608
        "sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens, "
        "sum(cache_read_tokens) AS cache_read_tokens, sum(cost) AS cost FROM agent.model_invocation "
        f"WHERE tenant_id = %s AND created_at >= {since} GROUP BY 1, 2, 3, 4 ORDER BY 1 DESC, 2, 3, 4",
        (tenant_id, days),
    )
    by_day = await cur.fetchall()
    cur = await conn.execute(
        "SELECT r.user_id, count(DISTINCT r.id) AS runs, count(*) AS calls, sum(i.cost) AS cost "  # noqa: S608
        "FROM agent.model_invocation i JOIN agent.run r ON r.tenant_id = i.tenant_id AND r.id = i.run_id "
        f"WHERE i.tenant_id = %s AND i.created_at >= {since} GROUP BY 1 ORDER BY 4 DESC, 1 LIMIT 50",
        (tenant_id, days),
    )
    return by_day, await cur.fetchall()

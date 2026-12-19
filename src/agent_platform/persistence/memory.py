"""What the agent remembers about one person across conversations (ADR-0015): episodes, one summary per
closed conversation, and facts, key and value with versions. Stores and reads; never calls a model.

Every function names tenant and person: memory is never read or erased for a tenant as a whole.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from agent_platform.persistence.db import Conn


class Episode(BaseModel):
    id: UUID
    conversation_id: UUID
    summary: str
    created_at: datetime


class Fact(BaseModel):
    id: UUID
    key: str
    value: str
    version: int
    created_at: datetime


_LIVE = "(expires_at IS NULL OR expires_at > now())"


async def store_episode(
    conn: Conn, tenant_id: UUID, user_id: UUID, conversation_id: UUID, summary: str, days: int
) -> None:
    """One per conversation: a close that runs again replaces what the first attempt wrote."""
    await conn.execute(
        "INSERT INTO agent.memory_episode (tenant_id, user_id, conversation_id, summary, expires_at) "
        "VALUES (%s, %s, %s, %s, now() + make_interval(days => %s)) ON CONFLICT (conversation_id) "
        "DO UPDATE SET summary = EXCLUDED.summary, expires_at = EXCLUDED.expires_at",
        (tenant_id, user_id, conversation_id, summary, days),
    )


async def episodes(
    conn: Conn, tenant_id: UUID, user_id: UUID, limit: int = 50, besides: UUID | None = None
) -> list[Episode]:
    """The person's episodes, newest first; `besides` leaves one conversation's own episode out."""
    cur = await conn.execute(
        "SELECT id, conversation_id, summary, created_at FROM agent.memory_episode WHERE tenant_id = %s "  # noqa: S608
        f"AND user_id = %s AND {_LIVE} AND conversation_id IS DISTINCT FROM %s "
        "ORDER BY created_at DESC LIMIT %s",
        (tenant_id, user_id, besides, limit),
    )
    return [Episode.model_validate(row) for row in await cur.fetchall()]


async def write_fact(
    conn: Conn, tenant_id: UUID, user_id: UUID, key: str, value: str, by: str, source: UUID | None = None
) -> UUID:
    """A new value for a key is a new version; the one it replaces stays, marked as replaced. The only
    writer is the confirmed tool `memory_write` (Phase 4): never a side effect of a model's answer."""
    cur = await conn.execute(
        "SELECT id, version FROM agent.memory_fact WHERE tenant_id = %s AND user_id = %s AND key = %s "
        "AND superseded_by IS NULL FOR UPDATE",
        (tenant_id, user_id, key),
    )
    old = await cur.fetchone()
    # Two rows cannot both be current, and the old one cannot point at a row that is not there yet: the
    # new row is inserted pointing at itself, the old one is pointed at it, then the new one is made current
    cur = await conn.execute(
        "WITH made AS (SELECT gen_random_uuid() AS id) INSERT INTO agent.memory_fact "
        "(id, tenant_id, user_id, key, value, source_message_id, version, superseded_by, created_by) "
        "SELECT id, %s, %s, %s, %s, %s, %s, id, %s FROM made RETURNING id",
        (tenant_id, user_id, key, value, source, old["version"] + 1 if old else 1, by),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101  INSERT ... RETURNING always answers the row
    if old:
        await conn.execute(
            "UPDATE agent.memory_fact SET superseded_by = %s WHERE id = %s", (row["id"], old["id"])
        )
    await conn.execute("UPDATE agent.memory_fact SET superseded_by = NULL WHERE id = %s", (row["id"],))
    return row["id"]  # type: ignore[no-any-return]


async def facts(conn: Conn, tenant_id: UUID, user_id: UUID, limit: int = 50) -> list[Fact]:
    """The person's current facts, by key."""
    cur = await conn.execute(
        "SELECT id, key, value, version, created_at FROM agent.memory_fact WHERE tenant_id = %s "  # noqa: S608
        f"AND user_id = %s AND superseded_by IS NULL AND {_LIVE} ORDER BY key LIMIT %s",
        (tenant_id, user_id, limit),
    )
    return [Fact.model_validate(row) for row in await cur.fetchall()]


async def delete_episode(conn: Conn, tenant_id: UUID, user_id: UUID, episode_id: UUID) -> bool:
    cur = await conn.execute(
        "DELETE FROM agent.memory_episode WHERE tenant_id = %s AND user_id = %s AND id = %s",
        (tenant_id, user_id, episode_id),
    )
    return cur.rowcount > 0


async def delete_fact(conn: Conn, tenant_id: UUID, user_id: UUID, fact_id: UUID) -> bool:
    """Erases the fact with every earlier version of it: a deleted fact leaves no old value behind."""
    cur = await conn.execute(
        "DELETE FROM agent.memory_fact WHERE tenant_id = %s AND user_id = %s AND key = (SELECT key FROM "
        "agent.memory_fact WHERE tenant_id = %s AND user_id = %s AND id = %s)",
        (tenant_id, user_id, tenant_id, user_id, fact_id),
    )
    return cur.rowcount > 0


async def expire(conn: Conn, tenant_id: UUID) -> int:
    """Removes what has passed its expiry: it stopped being read the moment it expired."""
    gone = 0
    for table in ("agent.memory_fact", "agent.memory_episode"):
        cur = await conn.execute(
            f"DELETE FROM {table} WHERE tenant_id = %s AND expires_at <= now()",  # noqa: S608  two fixed names
            (tenant_id,),
        )
        gone += cur.rowcount
    return gone


async def forget(conn: Conn, tenant_id: UUID, user_id: UUID) -> int:
    """Everything remembered about one person. Returns how many rows went."""
    gone = 0
    for table in ("agent.memory_fact", "agent.memory_episode"):
        cur = await conn.execute(
            f"DELETE FROM {table} WHERE tenant_id = %s AND user_id = %s",  # noqa: S608  two fixed names
            (tenant_id, user_id),
        )
        gone += cur.rowcount
    return gone

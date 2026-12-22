"""Conversations. A person sees their own only; the tenant filter is in the SQL as well as in row-level
security, which is the backstop."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from agent_platform.persistence.db import Conn, Principal

_COLUMNS = "id, title, status, created_at, agent_id"


class Conversation(BaseModel):
    id: UUID
    title: str | None
    status: str
    created_at: datetime
    # The tenant's agent that answers it. None: the agent the release ships with
    agent_id: UUID | None = None


async def create(conn: Conn, who: Principal, title: str | None, agent_id: UUID | None = None) -> Conversation:
    cur = await conn.execute(
        "INSERT INTO agent.conversation (tenant_id, user_id, title, agent_id, updated_by) "  # noqa: S608
        f"VALUES (%s, %s, %s, %s, %s) RETURNING {_COLUMNS}",
        (who.tenant_id, who.user_id, title, agent_id, str(who.user_id)),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101  INSERT ... RETURNING always answers the row
    return Conversation.model_validate(row)


async def list_own(conn: Conn, who: Principal, limit: int = 50) -> list[Conversation]:
    cur = await conn.execute(
        f"SELECT {_COLUMNS} FROM agent.conversation WHERE tenant_id = %s AND user_id = %s "  # noqa: S608
        "ORDER BY created_at DESC LIMIT %s",
        (who.tenant_id, who.user_id, limit),
    )
    return [Conversation.model_validate(row) for row in await cur.fetchall()]


async def history(conn: Conn, tenant_id: UUID, conversation_id: UUID, limit: int) -> list[tuple[str, str]]:
    """The last messages of a conversation, oldest first, as (role, content)."""
    cur = await conn.execute(
        "SELECT role, content FROM (SELECT role, content, seq FROM agent.message WHERE tenant_id = %s "
        "AND conversation_id = %s ORDER BY seq DESC LIMIT %s) m ORDER BY seq",
        (tenant_id, conversation_id, limit),
    )
    return [(row["role"], row["content"]) for row in await cur.fetchall()]


class Message(BaseModel):
    id: UUID
    run_id: UUID
    role: str
    content: str
    # The knowledge passages an answer cites: n, document, excerpt, score
    sources: list[dict[str, Any]] = []
    created_at: datetime


async def messages(
    conn: Conn, who: Principal, conversation_id: UUID, limit: int = 200
) -> list[Message] | None:
    """The messages of the caller's own conversation, oldest first. None when it is not theirs."""
    owned = await conn.execute(
        "SELECT 1 FROM agent.conversation WHERE tenant_id = %s AND id = %s AND user_id = %s",
        (who.tenant_id, conversation_id, who.user_id),
    )
    if await owned.fetchone() is None:
        return None
    cur = await conn.execute(
        "SELECT id, run_id, role, content, sources, created_at FROM agent.message WHERE tenant_id = %s "
        "AND conversation_id = %s ORDER BY seq LIMIT %s",
        (who.tenant_id, conversation_id, limit),
    )
    return [Message.model_validate(row) for row in await cur.fetchall()]


async def unsummarised(
    conn: Conn, tenant_id: UUID, conversation_id: UUID, window: int, most: int = 40
) -> tuple[str, list[tuple[str, str]], int]:
    """The summary so far, the messages that have left the recent window and are not in it yet (oldest
    first, at most `most`), and the seq the summary reaches once they are added."""
    cur = await conn.execute(
        "SELECT summary, summary_seq FROM agent.conversation WHERE tenant_id = %s AND id = %s",
        (tenant_id, conversation_id),
    )
    row = await cur.fetchone()
    if row is None:
        return "", [], 0
    cur = await conn.execute(
        "SELECT seq, role, content FROM agent.message WHERE tenant_id = %s AND conversation_id = %s "
        "AND seq > %s AND seq < (SELECT min(seq) FROM (SELECT seq FROM agent.message WHERE tenant_id = %s "
        "AND conversation_id = %s ORDER BY seq DESC LIMIT %s) recent) ORDER BY seq LIMIT %s",
        (tenant_id, conversation_id, row["summary_seq"], tenant_id, conversation_id, window, most),
    )
    older = await cur.fetchall()
    through = older[-1]["seq"] if older else row["summary_seq"]
    return row["summary"] or "", [(m["role"], m["content"]) for m in older], through


async def summarise(conn: Conn, tenant_id: UUID, conversation_id: UUID, summary: str, through: int) -> None:
    """Never moves backwards: a replayed step that summarised less changes nothing."""
    await conn.execute(
        "UPDATE agent.conversation SET summary = %s, summary_seq = %s, updated_at = now() "
        "WHERE tenant_id = %s AND id = %s AND summary_seq < %s",
        (summary, through, tenant_id, conversation_id, through),
    )

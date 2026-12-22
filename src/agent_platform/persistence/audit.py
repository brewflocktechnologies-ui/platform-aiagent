"""Who did what to what (T19). A row is written in the transaction of the action itself, so there is no
action without its record and no record of something that did not happen. The service may insert and read:
it has no right to change or delete a row.

`details` holds names, counts and hashes. Never what a person wrote, never the arguments of a call in clear.
"""

import hashlib
import json
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from agent_platform.persistence.db import Conn


def digest(value: Any) -> str:
    """Says whether two sets of arguments were the same without saying what they were."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


async def record(
    conn: Conn,
    tenant_id: UUID,
    actor: UUID | None,
    action: str,
    resource_type: str,
    resource_id: UUID | None = None,
    **details: Any,
) -> None:
    await conn.execute(
        "INSERT INTO agent.audit_event (tenant_id, actor_user_id, action, resource_type, resource_id, "
        "details) VALUES (%s, %s, %s, %s, %s, %s)",
        (tenant_id, actor, action, resource_type, resource_id, Jsonb(details)),
    )


class Event(BaseModel):
    id: UUID
    actor_user_id: UUID | None
    action: str
    resource_type: str
    resource_id: UUID | None
    details: dict[str, Any]
    created_at: datetime


async def recent(
    conn: Conn,
    tenant_id: UUID,
    limit: int = 100,
    before: datetime | None = None,
    before_id: UUID | None = None,
) -> list[Event]:
    cur = await conn.execute(
        "SELECT id, actor_user_id, action, resource_type, resource_id, details, created_at "
        "FROM agent.audit_event WHERE tenant_id = %s "
        "AND (%s::timestamptz IS NULL OR (created_at, id) < "
        "(%s, coalesce(%s::uuid, '00000000-0000-0000-0000-000000000000'))) "
        "ORDER BY created_at DESC, id DESC LIMIT %s",
        (tenant_id, before, before, before_id, limit),
    )
    return [Event.model_validate(row) for row in await cur.fetchall()]

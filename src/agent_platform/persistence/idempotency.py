"""A request repeated with the same `Idempotency-Key` finds what the first one made, instead of making it
again. The row is written in the transaction of the request itself."""

from uuid import UUID

from agent_platform.persistence.db import Conn, Principal


class KeyReused(Exception):
    """The key was used before for a different request."""


async def seen(conn: Conn, who: Principal, key: str, request_hash: str) -> UUID | None:
    """What the first request with this key made, or None when this is the first. Two requests with one
    key take turns here, until the end of the transaction."""
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{who.tenant_id}:{who.user_id}:{key}",)
    )
    row = await (
        await conn.execute(
            "SELECT request_hash, resource_id FROM agent.idempotency_request WHERE tenant_id = %s "
            "AND user_id = %s AND idempotency_key = %s",
            (who.tenant_id, who.user_id, key),
        )
    ).fetchone()
    if row is None:
        return None
    if row["request_hash"] != request_hash:
        raise KeyReused
    return row["resource_id"]  # type: ignore[no-any-return]


async def record(conn: Conn, who: Principal, key: str, request_hash: str, resource_id: UUID) -> None:
    await conn.execute(
        "INSERT INTO agent.idempotency_request (tenant_id, user_id, idempotency_key, request_hash, "
        "resource_id) VALUES (%s, %s, %s, %s, %s)",
        (who.tenant_id, who.user_id, key, request_hash, resource_id),
    )


async def expire(conn: Conn, tenant_id: UUID, hours: int = 24) -> None:
    await conn.execute(
        "DELETE FROM agent.idempotency_request WHERE tenant_id = %s "
        "AND created_at < now() - make_interval(hours => %s)",
        (tenant_id, hours),
    )

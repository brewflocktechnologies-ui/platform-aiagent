"""Which knowledge datasets belong to a tenant (`agent.knowledge_source`)."""

from collections.abc import Collection
from uuid import UUID

from psycopg.errors import UniqueViolation

from agent_platform.persistence.db import Conn


async def datasets(
    conn: Conn, tenant_id: UUID, audiences: Collection[str], provider: str = "ragflow"
) -> dict[str, str]:
    """dataset id -> audience, for the audiences the caller may be answered from, in the knowledge base
    in use: a dataset of another one means nothing to it."""
    cur = await conn.execute(
        "SELECT dataset_id, audience FROM agent.knowledge_source WHERE tenant_id = %s AND audience = ANY(%s) "
        "AND provider = %s",
        (tenant_id, list(audiences), provider),
    )
    return {row["dataset_id"]: row["audience"] for row in await cur.fetchall()}


async def add(
    conn: Conn, tenant_id: UUID, audience: str, dataset_id: str, name: str, by: str, provider: str = "ragflow"
) -> bool:
    """False when the tenant already has a dataset for this audience, or the dataset is somebody's."""
    try:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO agent.knowledge_source (tenant_id, audience, dataset_id, name, created_by, "
                "provider) VALUES (%s, %s, %s, %s, %s, %s)",
                (tenant_id, audience, dataset_id, name, by, provider),
            )
    except UniqueViolation:
        return False
    return True

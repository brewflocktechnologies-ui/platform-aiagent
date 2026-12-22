"""That a tenant gave its own key for a model provider (`agent.model_credential`, ADR-0024). The key is
never here: the model gateway keeps it. A row says the tenant's runs are answered with that key."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from agent_platform.persistence import audit
from agent_platform.persistence.db import Conn, Principal


class Credential(BaseModel):
    provider: str
    # The last four characters of the key, so a person can tell which one is in use
    key_hint: str
    created_at: datetime
    created_by: str


async def own(conn: Conn, tenant_id: UUID) -> frozenset[str]:
    """The providers whose models answer this tenant with the tenant's own key."""
    cur = await conn.execute("SELECT provider FROM agent.model_credential WHERE tenant_id = %s", (tenant_id,))
    return frozenset(row["provider"] for row in await cur.fetchall())


async def list_for(conn: Conn, tenant_id: UUID) -> list[Credential]:
    cur = await conn.execute(
        "SELECT provider, key_hint, created_at, created_by FROM agent.model_credential "
        "WHERE tenant_id = %s ORDER BY provider",
        (tenant_id,),
    )
    return [Credential(**row) for row in await cur.fetchall()]


async def keep(conn: Conn, who: Principal, provider: str, hint: str) -> Credential:
    cur = await conn.execute(
        "INSERT INTO agent.model_credential (tenant_id, provider, key_hint, created_by) "
        "VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (tenant_id, provider) DO UPDATE SET key_hint = EXCLUDED.key_hint, created_at = now(), "
        "created_by = EXCLUDED.created_by RETURNING provider, key_hint, created_at, created_by",
        (who.tenant_id, provider, hint, str(who.user_id)),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101
    await audit.record(
        conn, who.tenant_id, who.user_id, "model_credential.set", "model_credential", provider=provider
    )
    return Credential(**row)


async def forget(conn: Conn, who: Principal, provider: str) -> bool:
    cur = await conn.execute(
        "DELETE FROM agent.model_credential WHERE tenant_id = %s AND provider = %s", (who.tenant_id, provider)
    )
    if not cur.rowcount:
        return False
    await audit.record(
        conn, who.tenant_id, who.user_id, "model_credential.removed", "model_credential", provider=provider
    )
    return True

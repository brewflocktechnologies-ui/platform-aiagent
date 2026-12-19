"""The only ways into the database.

Every table of schema `agent` has forced row-level security keyed on `app.tenant_id`. The setting is made
with `set_config(..., true)`, so it ends with the transaction and cannot leak to the next user of a pooled
connection. Repository functions take the connection these context managers yield; there is no other
connection to use.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from psycopg import AsyncConnection, OperationalError
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from agent_platform.settings import Settings

type Conn = AsyncConnection[DictRow]
type Pool = AsyncConnectionPool[Conn]


@dataclass(frozen=True)
class Principal:
    tenant_id: UUID
    user_id: UUID
    permissions: frozenset[str]


# The database is away or a connection could not be had: the caller did nothing wrong
Unavailable = (OperationalError, PoolTimeout)


class NotAMember(Exception):
    """The person is not an active member of that active tenant."""


def create_pool(settings: Settings) -> Pool:
    return AsyncConnectionPool(
        kwargs={
            "host": settings.db_host,
            "port": settings.db_port,
            "dbname": settings.db_name,
            "user": settings.db_user,
            "password": settings.db_password.get_secret_value(),
            "application_name": "agent-api",
            "row_factory": dict_row,
        },
        connection_class=AsyncConnection[DictRow],
        min_size=1,
        max_size=settings.db_pool_max,
        open=False,
    )


@asynccontextmanager
async def member_transaction(
    pool: Pool, issuer: str, subject: str, tenant_id: UUID
) -> AsyncIterator[tuple[Conn, Principal]]:
    """A transaction inside the tenant, for a signed-in person. The database decides membership."""
    async with pool.connection() as conn, conn.transaction():
        cur = await conn.execute(
            "SELECT user_id, permissions FROM agent.enter_tenant(%s, %s, %s)", (issuer, subject, tenant_id)
        )
        row = await cur.fetchone()
        if row is None:
            raise NotAMember
        yield conn, Principal(tenant_id, row["user_id"], frozenset(row["permissions"]))


@asynccontextmanager
async def tenant_transaction(pool: Pool, tenant_id: UUID) -> AsyncIterator[Conn]:
    """A transaction inside the tenant without a person: background work whose tenant comes from our own
    records (a run, a work item), never from a request."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))
        yield conn


async def ping(pool: Pool) -> None:
    async with pool.connection(timeout=2) as conn:
        await conn.execute("SELECT 1")

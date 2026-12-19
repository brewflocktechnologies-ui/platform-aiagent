"""Checkpoints: a run's working state while it executes (ADR-0005). The thread id is the run's id.

The library's tables have no tenant column. Row-level security ties each row to the tenant of its run, so the
checkpointer works on a connection that has the tenant set for as long as one executing segment holds it; the
pool clears the setting when the connection comes back.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from agent_platform.persistence.db import Conn, Pool
from agent_platform.settings import Settings


async def _forget_tenant(conn: Conn) -> None:
    await conn.execute("RESET app.tenant_id")


def create_pool(settings: Settings, size: int) -> Pool:
    """One connection per run this instance may execute at a time. Autocommit and dict rows are what the
    library requires; the search path is where platform-db put its tables."""
    return AsyncConnectionPool(
        kwargs={
            "host": settings.db_host,
            "port": settings.db_port,
            "dbname": settings.db_name,
            "user": settings.db_user,
            "password": settings.db_password.get_secret_value(),
            "application_name": "agent-checkpoint",
            "row_factory": dict_row,
            "autocommit": True,
            "prepare_threshold": 0,
            "options": "-c search_path=agent_checkpoint",
        },
        connection_class=AsyncConnection[DictRow],
        min_size=0,
        max_size=size,
        reset=_forget_tenant,
        open=False,
    )


@asynccontextmanager
async def checkpointer(pool: Pool, tenant_id: UUID) -> AsyncIterator[AsyncPostgresSaver]:
    """The tenant comes from the run's own record (a claim), never from a request."""
    async with pool.connection() as conn:
        await conn.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))
        yield AsyncPostgresSaver(conn)

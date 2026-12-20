"""Checkpoints: a run's working state while it executes (ADR-0005). The thread id is the run's id.

The library's tables have no tenant column. Row-level security ties each row to the tenant of its run, so the
checkpointer works on a connection that has the tenant set for as long as one executing segment holds it; the
pool clears the setting when the connection comes back.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from agent_platform.persistence.db import Conn, Pool
from agent_platform.persistence.runs import Claim, LeaseLost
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


def strict() -> JsonPlusSerializer:
    """Reads a stored checkpoint as data (T6). The library's default rebuilds an object of any importable
    class a row names, which runs that class's code: a row somebody altered would choose what runs. With no
    extra modules allowed, only the library's own short list (messages among them) is rebuilt, anything else
    comes back as a plain dict; pickle stays off."""
    return JsonPlusSerializer(allowed_msgpack_modules=None)


class _Guarded(AsyncPostgresSaver):
    """Stores a checkpoint only while the claim holds, in one transaction with the proof: an executor that
    lost its run (its event loop stalled past the lease, say) cannot write into the thread of the one that
    took over. The shared lock makes a takeover wait for a write in flight, and the write after it fail."""

    def __init__(self, conn: Conn, claim: Claim) -> None:
        super().__init__(conn, serde=strict())
        self._own, self._claim, self._gate = conn, claim, asyncio.Lock()

    @asynccontextmanager
    async def _proved(self) -> AsyncIterator[None]:
        mine = self._claim
        async with self._gate, self._own.transaction():
            cur = await self._own.execute(
                "SELECT 1 FROM agent.run WHERE tenant_id = %s AND id = %s AND epoch = %s "
                "AND status = 'RUNNING' FOR SHARE",
                (mine.tenant_id, mine.run_id, mine.epoch),
            )
            if await cur.fetchone() is None:
                raise LeaseLost
            yield

    async def aput(self, *args: Any, **kwargs: Any) -> Any:
        async with self._proved():
            return await super().aput(*args, **kwargs)

    async def aput_writes(self, *args: Any, **kwargs: Any) -> None:
        async with self._proved():
            await super().aput_writes(*args, **kwargs)


@asynccontextmanager
async def checkpointer(
    pool: Pool, tenant_id: UUID, claim: Claim | None = None
) -> AsyncIterator[AsyncPostgresSaver]:
    """The tenant comes from the run's own record (a claim), never from a request. An executor passes its
    claim; without one the saver is for reading."""
    async with pool.connection() as conn:
        await conn.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))
        yield _Guarded(conn, claim) if claim else AsyncPostgresSaver(conn, serde=strict())

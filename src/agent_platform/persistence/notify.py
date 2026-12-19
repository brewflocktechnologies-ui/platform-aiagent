"""Wakes event streams when a run writes an event (ADR-0007). One LISTEN connection per instance. A lost
notification, or no connection at all, costs latency only: every stream also looks again once a second."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from psycopg import AsyncConnection

from agent_platform.observability.logging import log
from agent_platform.settings import Settings

CHANNEL = "agent_events"


class Listener:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._watching: dict[str, set[asyncio.Event]] = {}

    @contextmanager
    def watch(self, conversation_id: UUID) -> Iterator[asyncio.Event]:
        """An event that is set whenever that conversation has something new. Clear it before reading."""
        changed, key = asyncio.Event(), str(conversation_id)
        self._watching.setdefault(key, set()).add(changed)
        try:
            yield changed
        finally:
            self._watching[key].discard(changed)
            if not self._watching[key]:
                del self._watching[key]

    async def run(self) -> None:
        s = self._settings
        while True:
            try:
                async with await AsyncConnection.connect(
                    host=s.db_host,
                    port=s.db_port,
                    dbname=s.db_name,
                    user=s.db_user,
                    password=s.db_password.get_secret_value(),
                    application_name="agent-listen",
                    autocommit=True,
                ) as conn:
                    await conn.execute(f"LISTEN {CHANNEL}")
                    async for note in conn.notifies():
                        for changed in self._watching.get(note.payload, ()):
                            changed.set()
            except Exception as error:
                log.warning("listen_failed", error=type(error).__name__)
                await asyncio.sleep(2)

"""Which AgentSpec answers a run (ADR-0020): the version the run was queued with, or the agent the release
ships with when it has none.

A published version never changes, so what is kept here cannot go stale and a second instance needs nothing
shared: each loads a version the first time it executes a run of it.
"""

from collections import OrderedDict
from uuid import UUID

from agent_platform.persistence import agents
from agent_platform.persistence.db import Pool, tenant_transaction
from agent_platform.spec import AgentSpec, published


class Specs:
    def __init__(self, pool: Pool, builtin: AgentSpec, keep: int = 256) -> None:
        self._pool, self._builtin, self._keep = pool, builtin, keep
        self._known: OrderedDict[tuple[UUID, UUID], AgentSpec] = OrderedDict()

    @property
    def builtin(self) -> AgentSpec:
        return self._builtin

    async def of(self, tenant_id: UUID, version_id: UUID | None) -> AgentSpec:
        if version_id is None:
            return self._builtin
        # By tenant as well as version: the database already keeps a run to its own tenant's versions, and
        # this cache does not depend on it
        if (known := self._known.get((tenant_id, version_id))) is not None:
            self._known.move_to_end((tenant_id, version_id))
            return known
        async with tenant_transaction(self._pool, tenant_id) as conn:
            found = await agents.published(conn, tenant_id, version_id)
        if found is None:  # a run points at its version by foreign key, and a version is never deleted
            raise LookupError(f"agent version {version_id} of tenant {tenant_id} is not there")
        spec = published(found.slug, found.version, found.definition, found.digest)
        self._known[tenant_id, version_id] = spec
        if len(self._known) > self._keep:
            self._known.popitem(last=False)
        return spec

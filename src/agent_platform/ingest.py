"""Adds one document to a tenant's knowledge: `python -m agent_platform.ingest <tenant> <audience> <name>`,
the document on standard input. Run where the service runs (`uv run tasks.py knowledge-ingest`).

The tenant's dataset for the audience is created on first use, and recorded in `agent.knowledge_source`
before any document goes into it: a dataset we have no row for is one no search can reach.
"""

import asyncio
import sys
from uuid import UUID

from agent_platform.knowledge.providers import connect
from agent_platform.persistence import knowledge as sources
from agent_platform.persistence.db import create_pool, tenant_transaction
from agent_platform.settings import Settings


async def ingest(tenant_id: UUID, audience: str, name: str, content: bytes) -> str:
    settings = Settings()  # type: ignore[call-arg]  # read from the environment
    appliance = connect(settings)
    if appliance is None:
        return f"the address and key of the knowledge base ({settings.knowledge_provider}) are not set"
    try:
        async with create_pool(settings) as pool:
            async with tenant_transaction(pool, tenant_id) as conn:
                mine = [
                    d
                    for d, a in (
                        await sources.datasets(conn, tenant_id, (audience,), appliance.provider)
                    ).items()
                ]
            if not mine:
                dataset_id = await appliance.create_dataset(f"{tenant_id}-{audience}")
                async with tenant_transaction(pool, tenant_id) as conn:
                    kept = await sources.add(
                        conn, tenant_id, audience, dataset_id, audience, "ingest-command", appliance.provider
                    )
                if not kept:  # somebody else made it meanwhile: ours is not needed
                    await appliance.delete_dataset(dataset_id)
                    return "this tenant's dataset was created by another command just now; run again"
                mine = [dataset_id]
            passages = await appliance.add_document(mine[0], name, content)
            return f"{name}: {passages} passages, audience {audience}, dataset {mine[0]}"
    finally:
        await appliance.close()


if __name__ == "__main__":
    tenant, audience, name = sys.argv[1:4]
    if audience not in ("customer", "staff"):
        sys.exit("audience is customer or staff")
    print(asyncio.run(ingest(UUID(tenant), audience, name, sys.stdin.buffer.read())))

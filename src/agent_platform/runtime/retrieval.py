"""The tool the model searches the tenant's knowledge with. It is made for one run: the datasets it may
read are fixed before the model says anything, and nothing the model writes can widen them."""

from collections.abc import Collection

from pydantic import BaseModel, ConfigDict, Field

from agent_platform.knowledge import Knowledge, Passage
from agent_platform.spec import Retrieval
from agent_platform.tools.registry import Tool

NAME = "knowledge_search"


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=2, max_length=300, description="What to look for, in plain words.")


def search_tool(knowledge: Knowledge, datasets: Collection[str], settings: Retrieval) -> Tool:
    async def run(asked: Query) -> list[Passage]:
        return await knowledge.search(asked.query, datasets, settings.top_k, settings.min_score)

    return Tool(
        NAME,
        "Searches this workspace's knowledge base (policies, product and how-to documents). "
        "Returns numbered passages.",
        Query,
        run,
        timeout=25,
    )

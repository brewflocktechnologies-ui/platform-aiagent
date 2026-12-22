"""Which knowledge base stands behind the port (ADR-0025): `KNOWLEDGE_PROVIDER`. One per installation. A
dataset belongs to the knowledge base it was made in (`agent.knowledge_source.provider`), and a search asks
only for the datasets of the one in use."""

from agent_platform.knowledge import Appliance
from agent_platform.knowledge.r2r import R2RKnowledge
from agent_platform.knowledge.ragflow import RagflowKnowledge
from agent_platform.settings import Settings


def connect(settings: Settings) -> Appliance | None:
    """None when the chosen knowledge base has no address or key: the agent then has no knowledge tool."""
    if settings.knowledge_provider == "r2r":
        if settings.r2r_url and settings.r2r_api_key:
            return R2RKnowledge(
                settings.r2r_url, settings.r2r_api_key.get_secret_value(), settings.r2r_score_floor
            )
        return None
    if settings.ragflow_url and settings.ragflow_api_key:
        return RagflowKnowledge(settings.ragflow_url, settings.ragflow_api_key.get_secret_value())
    return None

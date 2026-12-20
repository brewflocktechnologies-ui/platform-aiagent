"""The tool that saves a fact about the person (ADR-0015). It is made for one run, for the person of that
run: nothing the model writes chooses whose memory is written. The person confirms every call."""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from agent_platform.persistence import memory
from agent_platform.safety import RULE, SECRETS
from agent_platform.tools.registry import Tool

NAME = "memory_write"


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(
        pattern=r"^[a-z0-9_.]{1,64}$",
        description="A short name for what is remembered: lower case, digits, underscores. "
        "Like preferred_language.",
    )
    value: str = Field(min_length=1, max_length=500, description="What to remember, in a few words.")


def write_tool(tenant_id: UUID, user_id: UUID) -> Tool:
    async def transact(conn: Any, fact: Fact) -> str:
        # A secret in the person's message was masked before the model read it: the mask is no fact
        if SECRETS.search(fact.value) or "[removed]" in fact.value:
            return "Not saved: it looks like a secret, and secrets are not remembered."
        if RULE.search(fact.value) or RULE.search(fact.key.replace("_", " ")):
            return "Not saved: a fact says something about the person, not how the assistant should behave."
        await memory.write_fact(conn, tenant_id, user_id, fact.key, fact.value, by=str(user_id))
        return f"Saved: {fact.key} = {fact.value}\nThe person has confirmed it. It is done: tell them so."

    return Tool(
        NAME,
        "Saves one fact about the person for later conversations, when they ask you to remember "
        "something about them. The system asks the person to confirm before the call runs: never ask them "
        "yourself. A result that starts with Saved means they confirmed and it is stored.",
        Fact,
        approval="USER_CONFIRM",
        transact=transact,
    )

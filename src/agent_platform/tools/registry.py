"""The tools the agent may be given. A tool is data plus one function; whether a call runs is decided by the
graph's policy step, never by the tool.

Names use letters, digits and underscores only: that is what model providers accept.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    arguments: type[BaseModel]
    # A tool that reads. Returns text, or a list of knowledge passages, which the graph numbers and fences
    run: Callable[[Any], Awaitable[Any]] | None = None
    approval: Literal["NONE", "USER_CONFIRM", "STAFF_APPROVAL"] = "NONE"
    timeout: float = 10
    # A tool that changes something in our database, instead of `run`: given the connection of the
    # transaction that also records the call, so the change and its record happen together or not at all
    transact: Callable[[Any, Any], Awaitable[str]] | None = None

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.arguments.model_json_schema(),
            },
        }


async def _clock_now(_arguments: NoArguments) -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


NATIVE: dict[str, Tool] = {
    tool.name: tool
    for tool in [Tool("clock_now", "The current date and time, in UTC.", NoArguments, _clock_now)]
}

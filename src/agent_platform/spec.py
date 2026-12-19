"""AgentSpec: what the agent is allowed to be. Loaded once at start; its hash is pinned on every run."""

import hashlib
from decimal import Decimal
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_input_chars: int = Field(gt=0)
    max_model_calls: int = Field(gt=0)
    max_tool_calls: int = Field(ge=0)
    max_output_tokens: int = Field(gt=0)
    history_messages: int = Field(ge=0)
    # What one answering call may be given, in estimated tokens: see prompts.fit for what goes first
    max_context_tokens: int = Field(default=12_000, gt=0)
    max_run_cost: Decimal = Field(gt=0)


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    profile: str
    # Told to the model that sorts the task: when a request belongs to this category
    when: str


class Retrieval(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    top_k: int = Field(default=5, gt=0, le=20)
    # The evidence floor: a passage scoring lower is not evidence, and is not shown to the model
    min_score: float = Field(default=0.78, ge=0, le=1)


class Memory(BaseModel):
    """What is remembered about a person across conversations, and how much of it an answer is given."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Write a summary of a conversation when it is closed
    episodes: bool = False
    episode_days: int = Field(default=365, gt=0)
    recall_episodes: int = Field(default=3, ge=0, le=10)
    recall_facts: int = Field(default=20, ge=0, le=50)
    # A conversation nobody wrote in for this long is closed (and remembered, with `episodes`)
    idle_close_hours: float | None = Field(default=None, gt=0)


class AgentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    version: int
    instructions: str
    tools: list[str]
    limits: Limits
    profile: str
    # Task category -> the profile that answers it. Empty: every task is answered by `profile`, and no
    # sorting call is made. The sorting call itself, and the conversation summary, use `triage_profile`
    routing: dict[str, Route] = {}
    triage_profile: str = "economy"
    # How the tool `knowledge_search` searches, when it is among `tools` and the tenant has knowledge
    retrieval: Retrieval = Retrieval()
    memory: Memory = Memory()
    # Hosts a link in an answer may point to (https only). Every other address is removed
    link_hosts: frozenset[str] = frozenset()
    digest: str = ""

    @property
    def profiles(self) -> set[str]:
        return {self.profile, self.triage_profile} | {route.profile for route in self.routing.values()}

    @property
    def pinned(self) -> str:
        return f"{self.name}@{self.version}+{self.digest[:12]}"


def load_spec(path: str | Path) -> AgentSpec:
    raw = Path(path).read_bytes()
    return AgentSpec(**yaml.safe_load(raw), digest=hashlib.sha256(raw).hexdigest())

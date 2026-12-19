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
    max_run_cost: Decimal = Field(gt=0)


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    profile: str
    # Told to the model that sorts the task: when a request belongs to this category
    when: str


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

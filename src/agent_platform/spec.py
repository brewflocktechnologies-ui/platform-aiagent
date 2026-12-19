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


class AgentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    version: int
    instructions: str
    tools: list[str]
    limits: Limits
    profile: str
    # Hosts a link in an answer may point to (https only). Every other address is removed
    link_hosts: frozenset[str] = frozenset()
    digest: str = ""

    @property
    def pinned(self) -> str:
        return f"{self.name}@{self.version}+{self.digest[:12]}"


def load_spec(path: str | Path) -> AgentSpec:
    raw = Path(path).read_bytes()
    return AgentSpec(**yaml.safe_load(raw), digest=hashlib.sha256(raw).hexdigest())

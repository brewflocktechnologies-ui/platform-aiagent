"""AgentSpec: what an agent is allowed to be. Its hash is pinned on every run.

The agent a release ships with is a file, loaded once at start. A tenant's own agents are rows
(ADR-0020): a `Definition`, published as a version that is never changed afterwards."""

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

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
    # Seconds one run may spend executing, all its attempts together. Waiting for a person's decision, or
    # for room on an instance, is not counted. Past it the run fails with the reason `graph.TIME_LIMIT`
    max_run_seconds: int = Field(default=300, ge=1, le=3600)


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
    # Whose documents the agent reads: those written for customers, those for the tenant's own staff, or
    # both. The datasets themselves are the tenant's (agent.knowledge_source), never named here
    audiences: frozenset[Literal["customer", "staff"]] = Field(
        default=frozenset({"customer", "staff"}), min_length=1
    )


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


class Sampling(BaseModel):
    """How the answering model picks its words. Left out: the provider's own default."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)

    def settings(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class ToolRule(BaseModel):
    """What this agent changes about one of its tools. An agent can ask for more agreement than the tool
    needs by itself, never for less (checked when it is published)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    approval: Literal["USER_CONFIRM", "STAFF_APPROVAL"] | None = None
    # Seconds a tool that reads may take
    timeout: float | None = Field(default=None, gt=0, le=60)


class Output(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # A JSON Schema: the answer is one JSON object of this shape instead of free text. An answer that is
    # not is asked for once more, and then the run fails
    response_schema: dict[str, Any] | None = None


class Wording(BaseModel):
    """What the agent says when it does not answer. Plain text, shown to the person as it is."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    too_long: str = Field(
        default="Your message is too long for me to read. Please shorten it and send it again.",
        min_length=1,
        max_length=500,
    )
    limit: str = Field(
        default="I could not finish this within the limits of one request. "
        "Please try again with a narrower question.",
        min_length=1,
        max_length=500,
    )
    withheld: str = Field(default="I can't share that.", min_length=1, max_length=500)
    # Said in place of an answer that had to name its sources and named none (`guardrails.citations`)
    unsupported: str = Field(
        default="I could not find that in the documents I can read, so I would rather not guess.",
        min_length=1,
        max_length=500,
    )
    budget: str = Field(
        default="I can't answer right now: the usage budget for this workspace has been reached.",
        min_length=1,
        max_length=500,
    )


class Guardrails(BaseModel):
    """Checks this agent turns on, beside those that are always on (ADR-0026). Each is plain code."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # E-mail addresses and telephone numbers in what the person wrote: `redact` names them to the model
    # instead of giving them ("[email address]"). The conversation keeps the person's own words
    personal_data: Literal["allow", "redact"] = "allow"
    # An answer given after documents were found that cites none of them. `record`: an event, no more.
    # `retry`: asked once more, then let through. `require`: asked once more, then `wording.unsupported`
    citations: Literal["record", "retry", "require"] = "record"


class Definition(BaseModel):
    """What a tenant writes when it makes an agent: everything but its name and version, which are the
    registry's to give."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    instructions: str = Field(min_length=1, max_length=8000)
    tools: list[str] = Field(max_length=40)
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
    sampling: Sampling = Sampling()
    # Tool name -> what this agent changes about it. Only tools among `tools`
    tool_rules: dict[str, ToolRule] = {}
    output: Output = Output()
    wording: Wording = Wording()
    guardrails: Guardrails = Guardrails()

    @property
    def profiles(self) -> set[str]:
        return {self.profile, self.triage_profile} | {route.profile for route in self.routing.values()}

    def stored(self) -> dict[str, Any]:
        """As it is kept in the registry: plain JSON, the same for the same definition."""
        plain: dict[str, Any] = self.model_dump(mode="json", include=set(Definition.model_fields))
        plain["link_hosts"] = sorted(plain["link_hosts"])
        plain["retrieval"]["audiences"] = sorted(plain["retrieval"]["audiences"])
        return plain


def digest_of(stored: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(stored, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class AgentSpec(Definition):
    name: str
    version: int
    digest: str = ""

    @property
    def pinned(self) -> str:
        return f"{self.name}@{self.version}+{self.digest[:12]}"


def published(name: str, version: int, stored: dict[str, Any], digest: str) -> AgentSpec:
    """A version of the registry, as the runtime uses it."""
    return AgentSpec(**stored, name=name, version=version, digest=digest)


def load_definition(path: str | Path) -> Definition:
    """A definition kept as a file: an example to make an agent from, or the agent of a golden case."""
    return Definition(**yaml.safe_load(Path(path).read_bytes()))


def load_spec(path: str | Path) -> AgentSpec:
    raw = Path(path).read_bytes()
    return AgentSpec(**yaml.safe_load(raw), digest=hashlib.sha256(raw).hexdigest())

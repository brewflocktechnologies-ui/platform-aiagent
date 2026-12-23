"""The control catalogue, the profiles and the manifests: files under `certification/`, versioned by git."""

from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Status(StrEnum):
    PASS = "PASS"  # noqa: S105 - a status, not a password
    FAIL = "FAIL"
    # A prerequisite was missing: the evidence could not be run here
    BLOCKED = "BLOCKED"
    NOT_TESTED = "NOT_TESTED"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    # A person accepted the risk for a time. Never shown as passed
    WAIVED = "WAIVED"


class Environment(StrEnum):
    LOCAL = "LOCAL"
    VPS = "VPS"
    CLOUD = "CLOUD"
    STAGING = "STAGING"
    PRODUCTION = "PRODUCTION"
    ALL = "ALL"


GATES = {
    "01": "Agent purpose and autonomy",
    "02": "LangGraph architecture",
    "03": "AI quality and evaluation",
    "04": "Tool and integration reliability",
    "05": "Memory and persistence",
    "06": "Security and safety",
    "07": "Identity and multi-tenancy",
    "08": "Reliability and recovery",
    "09": "Scalability and performance",
    "10": "Observability and auditability",
    "11": "Deployment and release engineering",
    "12": "Governance and lifecycle",
}

LEVELS = {
    1: "Development Ready",
    2: "Local AI/RAG Functional Ready",
    3: "Local Integration and Concurrency Verified",
    4: "VPS/Cloud Deployment Verified",
    5: "Enterprise Production Certified",
}
# A failed or unproven control of these severities stops a level; the others are reported
BLOCKING = frozenset({"critical", "high"})

# Evidence is `kind:target`, a task optionally `task:name#words of one line it prints`
KINDS = ("pytest", "task", "probe", "attest", "golden")


def source_of(reference: str) -> str:
    """What has to run for this evidence: one source is run once and answers many controls."""
    kind, _, target = reference.partition(":")
    if kind == "pytest":
        return "unit" if target.startswith("tests/unit/") else "integration"
    if kind == "task":
        return target.partition("#")[0]
    if kind == "golden":
        return "integration" if target == "mock" else "eval-live"
    return kind


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^G(0[1-9]|1[0-2])-\d{2}$")
    name: str = Field(min_length=3)
    description: str = ""
    severity: Literal["critical", "high", "medium", "low"]
    # platform: proven once for the reusable foundation. agent: proven again for every specialised agent
    scope: Literal["platform", "agent"]
    # Where it can be verified. A control of a server is never answered by a local run
    environments: frozenset[Environment] = frozenset({Environment.LOCAL})
    # The level of certification this control belongs to (LEVELS)
    level: int = Field(ge=1, le=5)
    # What the assessment found in the code. `no`: the capability is absent, the control fails without
    # running anything. `partial`: what exists is proven by the evidence, and the control still fails
    implemented: Literal["yes", "partial", "no"] = "yes"
    evidence: tuple[str, ...] = ()
    # Why it does not apply to this platform at all (no queue, no second agent)
    not_applicable: str = ""
    gap: str = ""
    remediation: str = ""
    # For what only a deployment can show: how it is run there, and what must be kept
    procedure: str = ""
    required_evidence: str = ""
    owasp: tuple[str, ...] = ()

    @property
    def gate(self) -> str:
        return self.id[1:3]

    @property
    def category(self) -> str:
        return GATES[self.gate]

    @property
    def blocking(self) -> bool:
        return self.severity in BLOCKING

    @property
    def verification(self) -> str:
        """How it is verified, from its evidence."""
        kinds = {reference.partition(":")[0] for reference in self.evidence}
        names = {
            "pytest": "automated test",
            "golden": "evaluation dataset",
            "task": "live check",
            "probe": "static probe",
            "attest": "attestation",
        }
        if not kinds:
            return "procedure" if self.procedure else "none defined"
        return ", ".join(names[kind] for kind in KINDS if kind in kinds)

    @property
    def pass_criteria(self) -> str:
        if not self.evidence:
            return "Not passable until evidence is defined and run in the named environment."
        return "Every evidence reference ran in this run and passed, and nothing is recorded as missing."

    @property
    def fail_criteria(self) -> str:
        return "Any evidence reference failed, or the assessment records the capability as absent or partial."

    def applies(self, environment: Environment) -> bool:
        # what a laptop can verify, a run on a server can verify too (its profile runs the same sources)
        return bool({Environment.ALL, Environment.LOCAL, environment} & self.environments)

    @model_validator(mode="after")
    def _coherent(self) -> Control:
        for reference in self.evidence:
            kind, _, target = reference.partition(":")
            if kind not in KINDS or not target:
                raise ValueError(f"{self.id}: evidence {reference!r} is not one of {KINDS} with a target")
        if self.implemented == "no" and self.evidence:
            raise ValueError(f"{self.id}: an absent capability has no evidence to run")
        if self.implemented != "yes" and not self.gap:
            raise ValueError(f"{self.id}: say what is missing (gap)")
        return self


class Source(BaseModel):
    """Something that is run once: a test suite or a command of tasks.py."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    about: str
    # What must be there before it is run (runners.PREREQUISITES). One missing: BLOCKED, with its name
    needs: tuple[str, ...] = ()
    timeout: int = Field(default=900, gt=0)
    # Calls a model that is paid for
    paid: bool = False
    # Arguments after the command's name
    arguments: tuple[str, ...] = ()


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    about: str
    environment: Environment
    sources: tuple[str, ...]


class Profiles(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sources: dict[str, Source]
    profiles: dict[str, Profile]
    # Part of an agent -> the files that make it, and the gates to prove again when one changes
    parts: dict[str, Part]

    @model_validator(mode="after")
    def _known(self) -> Profiles:
        for name, profile in self.profiles.items():
            if unknown := set(profile.sources) - set(self.sources):
                raise ValueError(f"profile {name} names sources that are not defined: {sorted(unknown)}")
        return self


class Part(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    files: tuple[str, ...]
    gates: tuple[str, ...]
    # only the files no other part names: the part that leaves no source file out
    rest: bool = False


class Attestation(BaseModel):
    """What only a person can say: who says it, when, and where the record is."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    by: str = Field(min_length=2)
    on: date
    reference: str = Field(min_length=2)
    expires: date | None = None


class Waiver(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    control: str
    reason: str = Field(min_length=10)
    risk: str = Field(min_length=10)
    approved_by: str = Field(min_length=2)
    expires: date


class Owners(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    agent: str = ""
    business: str = ""
    technical: str = ""
    data: str = ""


class Evaluation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dataset: str
    # The value of `agent:` of this agent's cases in the dataset. None: the cases that name no agent
    agent: str | None = None
    minimum_cases: int = Field(default=5, ge=1)


class Manifest(BaseModel):
    """What is certified: the platform, or one agent. It holds what the agent's definition does not say
    (purpose, owners, references); what the definition says is read from the definition, never copied."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,62}$")
    name: str
    kind: Literal["platform", "agent"]
    purpose: str = Field(min_length=20)
    prohibited: tuple[str, ...] = ()
    owners: Owners = Owners()
    # agent only -------------------------------------------------------------------------------------------
    # The definition (AgentSpec or Definition) this manifest is about
    definition: str | None = None
    # assisted: every write waits for a person. supervised: some writes do. autonomous: none does
    autonomy: Literal["assisted", "supervised", "autonomous"] | None = None
    # Provider of the profile's models, and where its key is kept: a name, never the key
    provider: str | None = None
    credential: str | None = None
    rag_provider: str | None = None
    embedding: str | None = None
    knowledge: str | None = None
    # Tool -> what it may do
    tool_scopes: dict[str, Literal["read", "write-own", "write-tenant"]] = {}
    tenant_access: str = ""
    evaluation: Evaluation | None = None
    # Targets agreed for this agent. Empty: none agreed, measurements are a baseline only
    performance: dict[str, float] = {}
    # ------------------------------------------------------------------------------------------------------
    suspended: str = ""
    attestations: dict[str, Attestation] = {}
    waivers: tuple[Waiver, ...] = ()

    @model_validator(mode="after")
    def _agent_has_definition(self) -> Manifest:
        if self.kind == "agent" and not (self.definition and self.evaluation and self.autonomy):
            raise ValueError(f"{self.id}: an agent names its definition, its evaluation and its autonomy")
        return self


class Catalogue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int
    controls: tuple[Control, ...]

    @model_validator(mode="after")
    def _complete(self) -> Catalogue:
        ids = [control.id for control in self.controls]
        if twice := sorted({i for i in ids if ids.count(i) > 1}):
            raise ValueError(f"control ids used twice: {twice}")
        if missing := set(GATES) - {control.gate for control in self.controls}:
            raise ValueError(f"gates without a control: {sorted(missing)}")
        return self


HOME = "certification"


def _read(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_catalogue(root: Path) -> Catalogue:
    return Catalogue.model_validate(_read(root / HOME / "controls.yaml"))


def load_profiles(root: Path) -> Profiles:
    return Profiles.model_validate(_read(root / HOME / "profiles.yaml"))


def load_manifest(root: Path, agent: str | None) -> Manifest:
    """The manifest of an agent, or the platform's when none is named."""
    path = root / HOME / ("agents" if agent else "") / f"{agent or 'platform'}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"no manifest {path.relative_to(root).as_posix()}")
    return Manifest.model_validate(_read(path))


def agents(root: Path) -> list[str]:
    return sorted(path.stem for path in (root / HOME / "agents").glob("*.yaml"))

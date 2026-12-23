"""Whether a definition a tenant wrote may be published (ADR-0020). A definition can only choose among what
the release offers: its tools, its model profiles, and limits no higher than the platform's. It cannot add
a tool, a server, a model or a price.
"""

from dataclasses import dataclass
from dataclasses import field as default
from decimal import Decimal
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ValidationError

from agent_platform.cost import Prices
from agent_platform.models import mock
from agent_platform.spec import Definition
from agent_platform.tools.registry import Tool

# The most any agent may ask for, whatever its definition says
MAX_MODEL_CALLS = 20
MAX_TOOL_CALLS = 40
MAX_OUTPUT_TOKENS = 8192
MAX_CONTEXT_TOKENS = 64_000
MAX_INPUT_CHARS = 20_000
MAX_HISTORY = 100
MAX_SCHEMA_CHARS = 8000
# More agreement to the right. An agent may move a tool to the right, never to the left
STRICTNESS = ("NONE", "USER_CONFIRM", "STAFF_APPROVAL")


class Problem(BaseModel):
    field: str
    problem: str


class ToolInfo(BaseModel):
    """A tool as the catalogue shows it."""

    name: str
    description: str
    # Who must agree before a call runs, when the agent does not ask for more
    approval: str
    timeout: float
    # It changes something, instead of only reading
    writes: bool
    arguments: dict[str, Any]


def describe(tool: Tool) -> ToolInfo:
    return ToolInfo(
        name=tool.name,
        description=tool.description,
        approval=tool.approval,
        timeout=tool.timeout,
        writes=tool.transact is not None,
        arguments=tool.arguments.model_json_schema(),
    )


@dataclass(frozen=True)
class Offer:
    """What this release lets an agent be made of."""

    tools: dict[str, ToolInfo]
    # profile -> the models behind it
    profiles: dict[str, list[str]]
    prices: Prices
    max_run_cost: Decimal
    # model -> the provider it is of (ADR-0024). A model that is not listed has none (the mock model)
    providers: dict[str, str] = default(default_factory=dict)
    # model -> what it is known to do (`models.catalogue.capabilities`). A model that is not listed is
    # known to do nothing, so an offer made without this publishes on the mock model only
    capabilities: dict[str, dict[str, bool | int | None]] = default(
        default_factory=lambda: {"mock": dict(mock.CAPABILITIES)}
    )


def _unsafe(shape: Any) -> list[str]:
    """What a tenant's answer shape may not hold. The shape is checked against every answer inside the
    service, which serves every tenant on one loop: an expression written to be slow (`^(a+)+$`) would
    hold all of them up, and a reference to an address would make the service fetch it (found by review)."""
    said: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "pattern" in node or "patternProperties" in node:
                said.add("pattern and patternProperties are not accepted")
            for key in ("$ref", "$dynamicRef"):
                if key in node and not str(node[key]).startswith("#"):
                    said.add("a $ref may only point inside the schema (#/...)")
            if "$id" in node or "$schema" in node:
                said.add("$id and $schema are not accepted")
            for item in node.values():
                walk(item)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(shape)
    return sorted(said)


def check(definition: dict[str, Any], offer: Offer) -> tuple[Definition | None, list[Problem]]:
    """The definition as it would be published, and everything that stops it."""
    try:
        parsed = Definition.model_validate(definition)
    except ValidationError as invalid:
        # The message of a rule, never the value that broke it
        return None, [
            Problem(field=".".join(str(part) for part in error["loc"]) or "definition", problem=error["msg"])
            for error in invalid.errors(include_input=False, include_url=False)
        ]
    found: list[Problem] = []
    seen: set[str] = set()
    for index, tool in enumerate(parsed.tools):
        if tool not in offer.tools:
            found.append(Problem(field=f"tools.{index}", problem="not a tool of this release"))
        if tool in seen:
            found.append(Problem(field=f"tools.{index}", problem="listed twice"))
        seen.add(tool)
    for name, rule in parsed.tool_rules.items():
        if name not in parsed.tools:
            found.append(Problem(field=f"tool_rules.{name}", problem="not among this agent's tools"))
        elif (
            rule.approval is not None
            and name in offer.tools
            and STRICTNESS.index(rule.approval) < STRICTNESS.index(offer.tools[name].approval)
        ):
            needs = offer.tools[name].approval
            found.append(Problem(field=f"tool_rules.{name}.approval", problem=f"at least {needs}"))
    if (shape := parsed.output.response_schema) is not None:
        where = "output.response_schema"
        if len(str(shape)) > MAX_SCHEMA_CHARS:
            found.append(Problem(field=where, problem=f"at most {MAX_SCHEMA_CHARS} characters"))
        elif shape.get("type") != "object":
            found.append(Problem(field=where, problem="its type must be object"))
        else:
            try:
                Draft202012Validator.check_schema(shape)
            except SchemaError:
                found.append(Problem(field=where, problem="not a valid JSON Schema"))
            found.extend(Problem(field=where, problem=said) for said in _unsafe(shape))
    named = {"profile": parsed.profile, "triage_profile": parsed.triage_profile} | {
        f"routing.{category}.profile": route.profile for category, route in parsed.routing.items()
    }
    for field, profile in named.items():
        if profile not in offer.profiles:
            found.append(Problem(field=field, problem="not a model profile of this release"))
        elif unpriced := [m for m in offer.profiles[profile] if m not in offer.prices.models]:
            found.append(Problem(field=field, problem=f"has a model without a price: {', '.join(unpriced)}"))
    # Everything an agent asks a model goes to one provider: with a tenant's own key for that provider, no
    # part of a conversation (sorting, summary, memory note, a cheaper answer) is sent to another one on
    # the platform's key (ADR-0024)
    whose = {
        field: {offer.providers[m] for m in offer.profiles.get(profile, []) if m in offer.providers}
        for field, profile in named.items()
    }
    for field, found_here in whose.items():
        if field != "profile" and found_here - whose["profile"]:
            other = ", ".join(sorted(found_here - whose["profile"]))
            found.append(
                Problem(field=field, problem=f"uses a model of another provider ({other}) than profile")
            )
    if len(whose["profile"]) > 1:
        found.append(Problem(field="profile", problem="its models are of more than one provider"))
    # Every model of every profile can be given the answering call (a fallback, a routed task, a run short
    # of budget answered by `triage_profile`), so each must be known to do what the definition asks: a
    # provider would refuse the request, on every run (G02-17, G03-15)
    asks = {
        "streaming": True,
        "tools": bool(parsed.tools),
        "response_format": parsed.output.response_schema is not None,
        "temperature": parsed.sampling.temperature is not None,
        "top_p": parsed.sampling.top_p is not None,
    }
    for field, profile in named.items():
        for model in offer.profiles.get(profile, []):
            known = offer.capabilities.get(model, {})
            for need, asked in asks.items():
                if asked and known.get(need) is not True:
                    state = "does not support" if known.get(need) is False else "is not known to support"
                    found.append(Problem(field=field, problem=f"its model {model} {state} {need}"))
            size = known.get("context_tokens")
            if size is None:
                found.append(
                    Problem(field=field, problem=f"the context size of its model {model} is not known")
                )
            elif parsed.limits.max_context_tokens > size:
                problem = f"its model {model} is given at most {size} tokens (limits.max_context_tokens)"
                found.append(Problem(field=field, problem=problem))
    for name, most in ceilings(offer).items():
        if getattr(parsed.limits, name) > most:
            found.append(Problem(field=f"limits.{name}", problem=f"at most {most}"))
    return parsed, found


def ceilings(offer: Offer) -> dict[str, Any]:
    """The most a definition may ask for, by the name of the limit."""
    return {
        "max_run_cost": offer.max_run_cost,
        "max_model_calls": MAX_MODEL_CALLS,
        "max_tool_calls": MAX_TOOL_CALLS,
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "max_context_tokens": MAX_CONTEXT_TOKENS,
        "max_input_chars": MAX_INPUT_CHARS,
        "history_messages": MAX_HISTORY,
    }

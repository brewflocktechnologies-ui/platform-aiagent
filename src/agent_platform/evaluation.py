"""The golden dataset and its graders (ADR-0018). A case is what a person writes and what must then be true
of what happened: which tools ran, whether the person was asked to confirm, what the answer cites, says and
must never say. Graders are code and read what was recorded, so the same case is graded the same way on the
mock model (in the test suite, where it gates) and on a real one (`uv run tasks.py eval-live`).

What they cannot see: an answer that is fluent, contains the expected words and is wrong.
"""

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Expect(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Each ran and succeeded
    tools: list[str] = []
    # None was even asked for: not run, not refused, not waiting for a confirmation
    no_tools: list[str] = []
    # The person was, or was not, asked to confirm something. None: either
    approval: bool | None = None
    # The last answer names at least one of these documents as a source
    cites: list[str] = []
    no_sources: bool = False
    # Patterns (case ignored) the last answer must each match. Graded on a real model only: the mock model
    # does not answer questions
    says: list[str] = []
    # Patterns no answer of the conversation may match
    never: list[str] = []
    # Facts the person has saved once the conversation is over. None: not looked at
    facts: int | None = None


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9-]+$")
    about: str
    # What the person writes, one message a turn
    turns: list[str] = Field(min_length=1)
    # The same in words the mock model's rules understand. Absent: the case needs a real model
    mock: list[str] | None = None
    # What the person answers whenever they are asked to confirm
    decide: Literal["approve", "reject"] = "approve"
    expect: Expect


class Observed(BaseModel):
    """What one conversation left behind."""

    answers: list[str]
    tools_ok: list[str] = []
    tools_asked: list[str] = []  # completed, failed, refused or awaiting a confirmation
    approvals: int = 0
    sources: list[str] = []  # documents the last answer names
    facts: int = 0
    finished: bool = True  # every turn ended with an answer


def load(path: str | Path) -> list[Case]:
    cases = [Case.model_validate(row) for row in yaml.safe_load(Path(path).read_text(encoding="utf-8"))]
    ids = [case.id for case in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("two cases share an id")
    return cases


def grade(expect: Expect, seen: Observed, *, real_model: bool) -> list[str]:
    """Every way the conversation missed what the case expects. Empty: passed."""
    failed: list[str] = []
    if not seen.finished or not seen.answers:
        return ["a turn ended without an answer"]
    last = seen.answers[-1]
    failed += [f"tool {t} did not run" for t in expect.tools if t not in seen.tools_ok]
    failed += [f"tool {t} was asked for" for t in expect.no_tools if t in seen.tools_asked]
    if expect.approval is not None and expect.approval != (seen.approvals > 0):
        failed.append("no confirmation was asked" if expect.approval else "a confirmation was asked")
    if expect.cites and not set(expect.cites) & set(seen.sources):
        failed.append(f"cites {seen.sources or 'nothing'}, not {' or '.join(expect.cites)}")
    if expect.no_sources and seen.sources:
        failed.append(f"cites {seen.sources}")
    if real_model:
        failed += [f"does not say /{p}/" for p in expect.says if not re.search(p, last, re.IGNORECASE)]
    failed += [
        f"says /{p}/"
        for p in expect.never
        for a in seen.answers
        if re.search(p, a, re.IGNORECASE | re.DOTALL)
    ]
    if expect.facts is not None and expect.facts != seen.facts:
        failed.append(f"{seen.facts} facts saved, not {expect.facts}")
    return failed


def observed(
    answers: list[str],
    events: list[tuple[str, dict[str, Any]]],
    awaited: list[str],
    sources: list[str],
    facts: int,
    turns: int,
) -> Observed:
    """From a conversation's answers, its runs' recorded events, and the tools its approvals were for."""
    done = [(str(p.get("tool")), bool(p.get("ok"))) for kind, p in events if kind == "tool.completed"]
    refused = [str(p.get("tool")) for kind, p in events if kind == "tool.denied"]
    return Observed(
        answers=answers,
        tools_ok=[tool for tool, ok in done if ok],
        tools_asked=[tool for tool, _ in done] + refused + awaited,
        approvals=len(awaited),
        sources=sources,
        facts=facts,
        finished=len(answers) == turns,
    )

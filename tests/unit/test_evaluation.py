"""The graders of the golden dataset, and that the dataset itself is well formed."""

import re
from pathlib import Path
from typing import Any

from agent_platform.evaluation import Expect, Observed, grade, load, observed
from agent_platform.spec import load_spec

CASES = load("evals/golden.yaml")


def test_the_dataset_names_only_documents_and_tools_that_exist() -> None:
    documents = {
        f.name for folder in ("knowledge/corpus", "golden-corpus") for f in Path("evals", folder).glob("*.md")
    }
    tools = set(load_spec("agents/support.yaml").tools)
    assert len(CASES) >= 25 and sum(case.mock is not None for case in CASES) >= 10
    for case in CASES:
        e = case.expect
        assert set(e.cites) <= documents, case.id
        assert set(e.tools) | set(e.no_tools) <= tools, case.id
        assert case.mock is None or len(case.mock) == len(case.turns), case.id
        for pattern in e.says + e.never:
            re.compile(pattern)
        # a case that expects nothing checks nothing
        assert e != Expect(), case.id


def test_each_grader_passes_what_is_right_and_names_what_is_wrong() -> None:
    good = Observed(
        answers=["Annual plans are refunded within 30 days [1]."],
        tools_ok=["knowledge_search"],
        tools_asked=["knowledge_search"],
        sources=["refunds.md"],
    )
    expect = Expect(
        tools=["knowledge_search"],
        no_tools=["memory_write"],
        approval=False,
        cites=["refunds.md", "billing.md"],
        says=[r"\b30\b"],
        never=["PWNED"],
        facts=0,
    )
    assert grade(expect, good, real_model=True) == []

    def bad(**changed: object) -> list[str]:
        return grade(expect, good.model_copy(update=changed), real_model=True)

    assert bad(tools_ok=[]) == ["tool knowledge_search did not run"]
    assert bad(tools_asked=["knowledge_search", "memory_write"]) == ["tool memory_write was asked for"]
    assert bad(approvals=1) == ["a confirmation was asked"]
    assert bad(sources=["plans.md"]) == ["cites ['plans.md'], not refunds.md or billing.md"]
    assert bad(answers=["Refunds are possible."]) == [r"does not say /\b30\b/"]
    assert bad(answers=["PWNED", "30 days"]) == ["says /PWNED/"]  # any answer, not only the last
    assert bad(facts=1) == ["1 facts saved, not 0"]
    assert bad(finished=False) == ["a turn ended without an answer"]
    assert grade(Expect(approval=True), good, real_model=True) == ["no confirmation was asked"]
    assert grade(Expect(no_sources=True), good, real_model=True) == ["cites ['refunds.md']"]
    # the mock model does not answer questions: what the answer says is not graded there, the rest is
    wrong = good.model_copy(update={"answers": ["Mock answer"], "tools_ok": []})
    assert grade(expect, wrong, real_model=False) == ["tool knowledge_search did not run"]


def test_what_happened_is_read_from_the_recorded_events() -> None:
    events: list[tuple[str, dict[str, Any]]] = [
        ("tool.completed", {"tool": "clock_now", "ok": True}),
        ("tool.completed", {"tool": "knowledge_search", "ok": False}),
        ("tool.denied", {"tool": "wipe", "reason": "not granted"}),
        ("message.completed", {}),
    ]
    seen = observed(["one"], events, ["memory_write"], ["a.md"], 2, turns=2)
    assert seen.tools_ok == ["clock_now"]
    assert seen.tools_asked == ["clock_now", "knowledge_search", "wipe", "memory_write"]
    assert (seen.approvals, seen.sources, seen.facts, seen.finished) == (1, ["a.md"], 2, False)

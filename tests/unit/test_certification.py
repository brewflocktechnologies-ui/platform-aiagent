"""The certification engine's own rules (PRODUCTOPS-53). Each test here fails if the rule it names is
broken: what did not run is never passed, a critical failure is never outvoted, a waiver is never a pass,
a local run never certifies a deployment."""

import json
import re
import shutil
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from agent_platform.certification import lifecycle, policy, probes, report
from agent_platform.certification.catalogue import (
    GATES,
    Attestation,
    Control,
    Environment,
    Manifest,
    Status,
    Waiver,
    agents,
    load_catalogue,
    load_manifest,
    load_profiles,
    source_of,
)
from agent_platform.certification.runners import Check, Context, Ran, check, read_junit, redact

ROOT = Path(".")
TODAY = date(2026, 12, 23)
PLATFORM = Manifest(
    id="platform", name="P", kind="platform", purpose="The reusable foundation of every agent."
)


def control(ident: str = "G01-01", **given: Any) -> Control:
    fields: dict[str, Any] = {
        "name": "A requirement",
        "severity": "critical",
        "scope": "platform",
        "level": 1,
    }
    return Control(id=ident, **(fields | given))


def context(ran: dict[str, Ran], manifest: Manifest = PLATFORM, **more: Any) -> Context:
    return Context(ROOT, manifest, ran, TODAY, **more)


def passed(ident: str = "G01-01", **given: Any) -> policy.Result:
    return policy.Result(control(ident, **given), Status.PASS, "ok")


# --- what did not run is never passed -----------------------------------------------------------------------


def test_what_did_not_run_is_never_passed() -> None:
    cited = control(evidence=("pytest:tests/unit/test_x.py::test_a", "task:e2e#the agent answers"))
    unit = Ran("unit", exit_code=0, tests={("tests/unit/test_x.py", "test_a"): "passed"})
    # e2e is outside the profile: one reference passed, the other did not run
    checks = [check(reference, context({"unit": unit})) for reference in cited.evidence]
    assert [c.status for c in checks] == [Status.PASS, Status.NOT_TESTED]
    assert policy.decide(cited, checks)[0] == Status.NOT_TESTED
    # no evidence defined at all, a test that is not in the report, a skipped test, a line never printed
    assert policy.decide(control(), [])[0] == Status.NOT_TESTED
    absent = check("pytest:tests/unit/test_x.py::test_missing", context({"unit": unit}))
    skipped = Ran("unit", exit_code=0, tests={("tests/unit/test_x.py", "test_a"): "skipped"})
    silent = Ran("e2e", exit_code=0, lines=[("ok", "something else")])
    assert absent.status == Status.NOT_TESTED
    assert check(cited.evidence[0], context({"unit": skipped})).status == Status.NOT_TESTED
    assert check(cited.evidence[1], context({"e2e": silent})).status == Status.NOT_TESTED


def test_a_missing_prerequisite_is_blocked_and_a_skipped_step_too() -> None:
    blocked = Ran(
        "knowledge-check", skipped=(Status.BLOCKED, "container platform-aiagent-ragflow is not running")
    )
    said = check("task:knowledge-check#its own canary", context({"knowledge-check": blocked}))
    assert said.status == Status.BLOCKED and "ragflow" in said.detail
    stepped = Ran(
        "e2e", exit_code=0, lines=[("skip", "7 knowledge is searched: skipped: RAGFlow is not running")]
    )
    assert check("task:e2e#knowledge is searched", context({"e2e": stepped})).status == Status.BLOCKED


def test_a_command_is_read_by_the_line_it_printed_and_by_its_exit_code() -> None:
    ran = Ran(
        "smoke",
        exit_code=1,
        lines=[("ok", "gateway /healthz is 200"), ("FAIL", "a member's message is queued")],
    )
    assert check("task:smoke#healthz", context({"smoke": ran})).status == Status.PASS
    assert check("task:smoke#message is queued", context({"smoke": ran})).status == Status.FAIL
    assert check("task:smoke", context({"smoke": ran})).status == Status.FAIL
    late = Ran("smoke", timed_out=True)
    assert check("task:smoke#healthz", context({"smoke": late})).status == Status.FAIL
    # words that two different lines hold name neither of them
    two = Ran("smoke", exit_code=0, lines=[("ok", "user 5: a is refused"), ("ok", "user 5: b is refused")])
    assert check("task:smoke#user 5", context({"smoke": two})).status == Status.NOT_TESTED


def test_a_parametrised_test_passes_only_when_every_case_of_it_did(tmp_path: Path) -> None:
    (tmp_path / "r.xml").write_text(
        '<testsuites><testsuite><testcase classname="tests.unit.test_x" name="test_a[one]"/>'
        '<testcase classname="tests.unit.test_x" name="test_a[two]"><failure/></testcase>'
        '<testcase classname="tests.unit.test_x" name="test_ab"/></testsuite></testsuites>'
    )
    ran = Ran("unit", exit_code=1, tests=read_junit(tmp_path / "r.xml"))
    said = check("pytest:tests/unit/test_x.py::test_a", context({"unit": ran}))
    assert said.status == Status.FAIL and said.detail == "1 of 2 failed"  # test_ab is another test
    assert check("pytest:tests/unit/test_x.py::test_ab", context({"unit": ran})).status == Status.PASS


def test_an_absent_or_partial_capability_fails_even_when_its_checks_pass() -> None:
    absent = control(implemented="no", gap="There is no kill switch.")
    assert policy.decide(absent, [])[0] == Status.FAIL
    partial = control(
        implemented="partial", gap="Only the newest message is masked.", evidence=("probe:lockfile",)
    )
    status, reason = policy.decide(partial, [Check("probe:lockfile", Status.PASS, "ok")])
    assert status == Status.FAIL and "newest message" in reason
    with pytest.raises(ValueError, match="say what is missing"):
        control(implemented="no")


def test_an_agents_cases_count_only_when_all_of_them_ran() -> None:
    golden = Ran(
        "integration", exit_code=0, tests={("tests/integration/test_golden.py", "test_golden[a]"): "passed"}
    )
    one = check("golden:mock", context({"integration": golden}, mock_cases=["a"]))
    assert one.status == Status.PASS
    assert (
        check("golden:mock", context({"integration": golden}, mock_cases=["a", "b"])).status
        == Status.NOT_TESTED
    )
    assert check("golden:mock", context({"integration": golden})).status == Status.NOT_TESTED  # it has none
    live = Ran("eval-live", exit_code=1, lines=[("ok", "a: about a"), ("FAIL", "b: about b")])
    assert check("golden:live", context({"eval-live": live}, cases=["a"])).status == Status.PASS
    assert check("golden:live", context({"eval-live": live}, cases=["a", "b"])).status == Status.FAIL
    # a case the live run left out (a tenant's own agent, today) is not passed by the others
    assert check("golden:live", context({"eval-live": live}, cases=["a", "c"])).status == Status.NOT_TESTED


# --- the verdict --------------------------------------------------------------------------------------------


def test_one_critical_failure_fails_the_run_whatever_else_passed() -> None:
    results = [passed(f"G01-{n:02d}") for n in range(1, 60)]
    results.append(policy.Result(control("G06-01"), Status.FAIL, "a secret was sent to the provider"))
    verdict = policy.verdict(results, Environment.LOCAL)
    assert verdict.status == Status.FAIL and verdict.exit_code == 1 and verdict.level == 0
    assert any("G06-01" in line for line in verdict.blockers)
    # a medium control that fails is reported and stops nothing
    results[-1] = policy.Result(control("G06-01", severity="medium"), Status.FAIL, "no jitter")
    assert policy.verdict(results, Environment.LOCAL).status == Status.PASS


def test_the_exit_code_is_for_ci() -> None:
    def code(status: Status) -> int:
        return policy.verdict([policy.Result(control(), status, "")], Environment.LOCAL).exit_code

    assert [code(s) for s in (Status.PASS, Status.FAIL, Status.BLOCKED, Status.NOT_TESTED)] == [0, 1, 2, 2]
    # nothing mandatory was selected: that is not a pass either
    assert policy.verdict([], Environment.LOCAL).exit_code == 2


def test_a_level_needs_every_level_below_it() -> None:
    results = [passed("G01-01", level=1), passed("G01-02", level=3)]
    results.append(
        policy.Result(control("G01-03", level=2), Status.NOT_TESTED, "outside this profile", selected=False)
    )
    verdict = policy.verdict(results, Environment.LOCAL)
    # the profile's own controls passed, so the run passed; level 3 is not reached over an unproven level 2
    assert verdict.status == Status.PASS and verdict.level == 1
    assert verdict.next_level == ["G01-03 A requirement: NOT_TESTED"]


def test_a_local_run_cannot_reach_a_deployment_level() -> None:
    everything = [passed(f"G01-{n:02d}", level=n) for n in range(1, 6)]
    local = policy.verdict(everything, Environment.LOCAL)
    assert local.level == 3 and local.notice == policy.LOCAL_NOTICE
    # the word "verified" is for a local run that passed and reached level 3, never beside a failure
    failed = [passed("G01-01", level=1), policy.Result(control("G01-02", level=2), Status.FAIL, "")]
    assert policy.verdict(failed, Environment.LOCAL).notice == policy.LOCAL_UNVERIFIED
    assert policy.verdict(everything, Environment.VPS).notice == ""
    assert "cannot be reached from a LOCAL run" in local.next_level[0]
    assert policy.verdict(everything, Environment.PRODUCTION).level == 5
    assert policy.verdict(everything, Environment.VPS).level == 4
    # a level is counted over the whole catalogue, wherever the run is: what was not proven holds it back
    unproven = policy.Result(control("G09-01", level=3), Status.NOT_TESTED, "", selected=False)
    assert policy.verdict([*everything, unproven], Environment.VPS).level == 2
    # and a level nothing of this run proved is not reached by having nothing against it
    only_low = [passed("G01-01", level=1), passed("G01-02", level=3, severity="low")]
    assert policy.verdict(only_low, Environment.PRODUCTION).level == 1
    assert control(environments=("LOCAL",)).applies(Environment.VPS)  # a server can run what a laptop can
    assert not control(environments=("PRODUCTION",)).applies(Environment.VPS)


def test_a_waiver_is_shown_as_waived_and_never_for_a_critical_control() -> None:
    def waiver(ident: str, days: int = 30) -> Waiver:
        return Waiver(
            control=ident,
            reason="No second instance on a laptop.",
            risk="A crash loses the run until restart.",
            approved_by="owner",
            expires=TODAY + timedelta(days=days),
        )

    results = [
        policy.Result(control("G08-01", severity="high"), Status.FAIL, "failed"),
        policy.Result(control("G06-01", severity="critical"), Status.FAIL, "failed"),
        policy.Result(control("G08-02", severity="high"), Status.FAIL, "failed"),
    ]
    manifest = PLATFORM.model_copy(
        update={"waivers": (waiver("G08-01"), waiver("G06-01"), waiver("G08-02", days=-1))}
    )
    refused = policy.waive(results, manifest, TODAY)
    assert [r.status for r in results] == [Status.WAIVED, Status.FAIL, Status.FAIL]
    # a waiver is for a failure that was seen, and a waived control never counts towards a level
    unseen = [policy.Result(control("G08-01", severity="high"), Status.NOT_TESTED, "did not run")]
    assert (
        "only a failure" in policy.waive(unseen, manifest, TODAY)[0] and unseen[0].status == Status.NOT_TESTED
    )
    alone = policy.verdict([results[0], passed("G01-01")], Environment.LOCAL)
    assert (alone.status, alone.exit_code, alone.level) == (Status.WAIVED, 0, 0)
    assert results[0].waived_from == Status.FAIL and "Approved by owner" in results[0].waiver
    assert len(refused) == 2 and "critical" in refused[0] and "expired" in refused[1]
    assert policy.verdict(results, Environment.LOCAL).status == Status.FAIL


def test_an_attestation_counts_until_it_expires() -> None:
    signed = Attestation(
        by="A. Owner", on=TODAY, reference="PRODUCTOPS-99", expires=TODAY + timedelta(days=1)
    )
    manifest = PLATFORM.model_copy(update={"attestations": {"business-acceptance": signed}})
    assert check("attest:business-acceptance", context({}, manifest)).status == Status.PASS
    assert check("attest:security-review", context({}, manifest)).status == Status.NOT_TESTED
    old = manifest.model_copy(
        update={
            "attestations": {
                "business-acceptance": signed.model_copy(update={"expires": TODAY - timedelta(days=1)})
            }
        }
    )
    assert check("attest:business-acceptance", context({}, old)).status == Status.NOT_TESTED


# --- the files the engine reads -----------------------------------------------------------------------------


def test_every_gate_is_in_the_catalogue_for_both_scopes() -> None:
    catalogue = load_catalogue(ROOT)
    assert {c.gate for c in catalogue.controls if c.scope == "platform"} == set(GATES)
    assert {c.gate for c in catalogue.controls if c.scope == "agent"} >= {"01", "03", "06", "09", "12"}
    # what only a deployment can show is in the catalogue, with how it is run there; nothing local runs it
    remote = [c for c in catalogue.controls if Environment.LOCAL not in c.environments]
    assert len(remote) >= 40 and all(c.level >= 4 and (c.procedure or c.evidence) for c in remote)
    assert all(source_of(e) in ("attest", "probe") for c in remote for e in c.evidence)


def test_every_evidence_reference_resolves() -> None:
    catalogue, profiles = load_catalogue(ROOT), load_profiles(ROOT)
    tasks = (ROOT / "tasks.py").read_text(encoding="utf-8")
    commands = set(re.findall(r"^def ([a-z_0-9]+)\(\) -> None:", tasks, re.MULTILINE))
    for item in catalogue.controls:
        for reference in item.evidence:
            kind, _, target = reference.partition(":")
            assert source_of(reference) in profiles.sources, f"{item.id}: no source for {reference}"
            if kind == "pytest":
                file, _, name = target.partition("::")
                assert re.search(
                    rf"^(async )?def {re.escape(name.split('[')[0])}\(",
                    (ROOT / file).read_text(encoding="utf-8"),
                    re.MULTILINE,
                ), f"{item.id}: {reference}"
            elif kind == "task":
                name, _, words = target.partition("#")
                assert name.replace("-", "_") in commands, f"{item.id}: no command {name}"
                said = words.replace("{agent}", "support").split(" (")[0]
                assert not words or said.lower() in tasks.lower(), (
                    f"{item.id}: tasks.py never prints {words!r}"
                )
            elif kind == "probe":
                assert target in probes.PROBES, f"{item.id}: no probe {target}"
    # every local profile can prove something, and a local profile never runs what is of a server
    for name, profile in profiles.profiles.items():
        assert profile.sources, name


def test_the_manifests_load_and_describe_the_agents_as_they_are() -> None:
    assert agents(ROOT) == ["billing", "support"]
    for agent in agents(ROOT):
        manifest = load_manifest(ROOT, agent)
        for name in (
            "manifest-matches-definition",
            "credential-is-a-reference",
            "definition-valid",
            "limits-bounded",
            "manifest-purpose",
        ):
            ok, said = probes.run(name, ROOT, manifest)
            assert ok, f"{agent}: {name}: {said}"
    assert load_manifest(ROOT, None).kind == "platform"
    # nobody is named as an owner yet, and the probe says so instead of passing
    assert probes.run("manifest-owners", ROOT, load_manifest(ROOT, "billing"))[0] is False


def test_a_manifest_that_disagrees_with_its_definition_is_caught() -> None:
    billing = load_manifest(ROOT, "billing")
    wrong = billing.model_copy(update={"tool_scopes": billing.tool_scopes | {"memory_write": "write-own"}})
    ok, said = probes.run("manifest-matches-definition", ROOT, wrong)
    assert not ok and "tool scopes" in said
    keyed = billing.model_copy(update={"credential": "sk-" + "live-ABCDEF1234567890abcdef12"})
    assert probes.run("credential-is-a-reference", ROOT, keyed)[0] is False


# --- re-certification ---------------------------------------------------------------------------------------


def test_a_changed_part_expires_the_certification_and_names_the_gates(tmp_path: Path) -> None:
    for name in (
        "certification/profiles.yaml",
        "certification/agents/billing.yaml",
        "agents/examples/billing.yaml",
        "evals/golden.yaml",
        "src/agent_platform/runtime/prompts.py",
    ):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    parts, manifest = load_profiles(tmp_path).parts, load_manifest(tmp_path, "billing")
    assert lifecycle.standing(tmp_path, parts, manifest) == ("DRAFT", [], [])
    result = {
        "subject": {"id": "billing", "version": "x"},
        "verdict": {"level": 3, "level_name": "L3"},
        "profile": "local-full",
        "environment": "LOCAL",
        "run_id": "r1",
        "revision": "abc",
        "finished": "now",
        "counts": {},
        "controls": [{"id": "G01-12", "status": "PASS"}, {"id": "G01-13", "status": "FAIL"}],
        "fingerprint": lifecycle.fingerprint(tmp_path, parts, manifest),
    }
    lifecycle.record(tmp_path, result)
    assert lifecycle.standing(tmp_path, parts, manifest) == ("CERTIFIED_LOCAL", [], [])
    assert lifecycle.recorded(tmp_path, "billing")["passed"] == ["G01-12"]  # type: ignore[index]
    with (tmp_path / "src/agent_platform/runtime/prompts.py").open("a", encoding="utf-8") as prompts:
        prompts.write("# a changed prompt\n")
    assert lifecycle.standing(tmp_path, parts, manifest) == ("EXPIRED", ["prompts"], ["03", "06"])
    with (tmp_path / "agents/examples/billing.yaml").open("a", encoding="utf-8") as definition:
        definition.write("# a changed definition\n")
    state, changed, gates = lifecycle.standing(tmp_path, parts, manifest)
    assert (state, changed) == ("EXPIRED", ["definition", "prompts"]) and {"01", "03", "04", "06"} <= set(
        gates
    )
    suspended = manifest.model_copy(update={"suspended": "Wrong prices quoted, 2026-12-23."})
    assert lifecycle.standing(tmp_path, parts, suspended)[0] == "SUSPENDED"
    history = (tmp_path / "certification/status/history.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(history[0])["run_id"] == "r1"
    assert [lifecycle.state_of(n) for n in range(6)] == [
        "DRAFT",
        "VALIDATING",
        "VALIDATING",
        "CERTIFIED_LOCAL",
        "STAGING_VERIFIED",
        "PRODUCTION_CERTIFIED",
    ]


# --- what is kept and shown ---------------------------------------------------------------------------------


def test_evidence_keeps_no_key_or_token() -> None:
    # Made-up values, put together here so that the history's secret scan does not take them for real
    token = ".".join(
        ("eyJ" + "hbGciOiJSUzI1NiJ9", "eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0", "c2lnbmF0dXJlLXNpZ25h")
    )
    google, named = "AIza" + "SyA-1234567890abcdefghijklmnop", "sk9-" + "abcdefgh"
    text = (
        f"Authorization: Bearer {token}\nGEMINI_API_KEY={google}\n"
        "password: hunter2-Zebra\nkey sk-live-ABCDEF1234567890 from-env-VALUE-123"
    )
    kept = redact(text, known=("from-env-VALUE-123",))
    for secret in (token, "AIzaSyA", "hunter2", "sk-live-ABCDEF", "from-env-VALUE"):
        assert secret not in kept
    shapes = f'LANGFUSE_SECRET_KEY: {named}\n{{"token": "opaque-value-123"}}\npostgresql://app:pw-12345@db/x'
    kept = redact(shapes)
    assert not any(s in kept for s in ("sk9-abcdefgh", "opaque-value-123", "pw-12345"))
    assert redact("ok    the agent answers in 2.1 s") == "ok    the agent answers in 2.1 s"


def test_the_report_shows_every_failure_and_what_was_not_tested() -> None:
    def row(ident: str, status: str, selected: bool = True) -> dict[str, Any]:
        return {
            "id": ident,
            "gate": ident[1:3],
            "name": f"requirement {ident}",
            "severity": "critical",
            "level": 2,
            "environments": ["LOCAL"],
            "verification": "automated test",
            "selected": selected,
            "status": status,
            "reason": f"why {ident}",
            "waiver": "",
            "checks": [{"reference": "pytest:x::y", "status": status}],
        }

    result = {
        "run_id": "r1",
        "profile": "local-static",
        "environment": "LOCAL",
        "revision": "abc",
        "dirty": True,
        "subject": {"id": "platform", "name": "Generic agent platform", "kind": "platform", "version": "abc"},
        "started": "s",
        "finished": "f",
        "machine": "m",
        "provider": "p",
        "rag_provider": "r",
        "prompts": "v",
        "catalogue_version": 1,
        "standing": {"state": "DRAFT", "changed": [], "gates": []},
        "waivers_refused": [],
        "verdict": {
            "status": "FAIL",
            "level": 1,
            "level_name": "Development Ready",
            "notice": policy.LOCAL_NOTICE,
            "blockers": ["G06-01 requirement G06-01: FAIL (why G06-01)"],
            "next_level": ["G07-01 requirement G07-01: NOT_TESTED"],
        },
        "scopes": {"Local engineering": {"PASS": 1, "FAIL": 1}, "VPS deployment": {"NOT_TESTED": 1}},
        "sources": [{"source": "unit", "outcome": "exit 0", "seconds": 9.5, "log": "unit.log"}],
        "controls": [
            row("G01-01", "PASS"),
            row("G06-01", "FAIL"),
            row("G07-01", "NOT_TESTED", selected=False),
        ],
    }
    page = report.markdown(result)
    assert "**Verdict of this run: FAIL**" in page and policy.LOCAL_NOTICE in page
    assert "## Failed: 1" in page and "why G06-01" in page
    assert "## Not tested (outstanding work): 1" in page and "requirement G07-01" in page
    assert "(uncommitted changes)" in page and "| VPS deployment | 0 | 0 | 0 | 1 |" in page
    html = report.as_html(result)
    assert (
        '<span class="FAIL">FAIL</span>' in html
        and "<script" not in html
        and html.count("<table>") == html.count("</table>")
    )


def test_ci_fails_on_what_passed_before_and_not_on_a_known_gap(tmp_path: Path) -> None:
    from agent_platform.certification import engine

    def run(**statuses: str) -> dict[str, Any]:
        controls = [
            {"id": i.replace("_", "-"), "name": "n", "status": s, "reason": "r", "selected": i != "G09_01"}
            for i, s in statuses.items()
        ]
        return {
            "subject": {"id": "platform", "version": "x"},
            "verdict": {"level": 0, "level_name": "Not certified"},
            "profile": "local-static",
            "environment": "LOCAL",
            "run_id": "r1",
            "revision": "abc",
            "finished": "now",
            "counts": {},
            "fingerprint": {},
            "controls": controls,
        }

    assert engine.regressions(tmp_path, run(G01_01="PASS")) == 2  # nothing recorded yet
    lifecycle.record(tmp_path, run(G01_01="PASS", G01_02="FAIL", G09_01="PASS"))
    # the known gap still fails and a control this profile does not run is not compared
    assert engine.regressions(tmp_path, run(G01_01="PASS", G01_02="FAIL", G09_01="NOT_TESTED")) == 0
    assert engine.regressions(tmp_path, run(G01_01="NOT_TESTED", G01_02="PASS")) == 1
    # a run that certified nothing is a draft, and a draft does not expire
    assert lifecycle.standing(tmp_path, {}, PLATFORM)[0] == "DRAFT"

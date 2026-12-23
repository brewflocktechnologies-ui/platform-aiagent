"""One certification run: choose the controls, run what the profile allows once, read every control's
status off the results, apply the policy, write the evidence and the reports.

    uv run tasks.py certify --profile local-static                 the platform
    uv run tasks.py certify --agent billing --profile local-full   one agent
    uv run tasks.py certify-status [--agent billing]               what holds now, and what changed
"""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from agent_platform.certification import lifecycle, policy, report
from agent_platform.certification.catalogue import (
    Control,
    Environment,
    Manifest,
    Profiles,
    Status,
    agents,
    load_catalogue,
    load_manifest,
    load_profiles,
    source_of,
)
from agent_platform.certification.runners import Context, Ran, check, known_secrets, run_source

ARTIFACTS = "artifacts/agent-certification"
# What a live source leaves for the report: figures, each with how it was obtained
MEASURED = "measurements.json"


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(["git", *arguments], cwd=root, capture_output=True, text=True).stdout.strip()


def scope_of(control: Control, profiles: Profiles) -> str:
    """Which of the six verifications a control belongs to. They are reported apart: a local result never
    stands in for a deployed one."""
    where = control.environments
    if Environment.LOCAL not in where and Environment.ALL not in where:
        if Environment.VPS in where:
            return "VPS deployment"
        return "Cloud infrastructure" if Environment.CLOUD in where else "Production operation"
    sources = {source_of(reference) for reference in control.evidence}
    if "five-users" in sources:
        return "Local five-user performance"
    if any(profiles.sources[s].paid for s in sources if s in profiles.sources):
        return "Local AI/RAG"
    return "Local engineering"


def describe(root: Path, manifest: Manifest) -> dict[str, str]:
    """What the run was measured on, by name. No value of a setting is read."""
    listed = yaml.safe_load((root / "agents/models.yaml").read_text(encoding="utf-8"))
    env = (root / ".env").read_text(encoding="utf-8") if (root / ".env").exists() else ""
    have = {
        line.split("=", 1)[0] for line in env.splitlines() if "=" in line and line.split("=", 1)[1].strip()
    }
    live = "MODEL_GATEWAY_URL" in have
    keyed = [p for p in listed["providers"] if f"{p.upper()}_API_KEY" in have]
    chosen = dict(line.split("=", 1) for line in env.splitlines() if line.startswith("KNOWLEDGE_PROVIDER="))
    rag = chosen.get("KNOWLEDGE_PROVIDER", "ragflow").strip() or "ragflow"
    cores, memory = os.cpu_count(), ""
    info = subprocess.run(
        ["docker", "info", "--format", "{{.NCPU}} {{.MemTotal}}"], cwd=root, capture_output=True, text=True
    )
    if info.returncode == 0 and len(info.stdout.split()) == 2:
        memory = f"; Docker has {info.stdout.split()[0]} CPUs, {int(info.stdout.split()[1]) / 2**30:.1f} GiB"
    return {
        "machine": f"{platform.system()} {platform.release()}, {cores} logical cores{memory}",
        "provider": (
            f"gateway configured; provider keys set for: {', '.join(keyed) or 'none'}; "
            f"balanced = {', '.join(listed['profiles']['balanced'])}"
            if live
            else "no gateway configured: the mock model answers"
        ),
        "rag_provider": f"{rag} ("
        + ("address and key set" if f"{rag.upper()}_URL" in have else "not configured")
        + ")"
        + (f"; this agent: {manifest.rag_provider}" if manifest.kind == "agent" else ""),
    }


def certify(
    root: Path, profile_name: str, agent: str | None, *, paid: bool = True, record: bool = False
) -> dict[str, Any]:
    catalogue, profiles = load_catalogue(root), load_profiles(root)
    if profile_name not in profiles.profiles:
        raise SystemExit(f"no profile {profile_name}: " + ", ".join(profiles.profiles))
    profile, manifest = profiles.profiles[profile_name], load_manifest(root, agent)
    mine = [c for c in catalogue.controls if c.scope == manifest.kind]
    allowed = {s for s in profile.sources if paid or not profiles.sources[s].paid}

    def selected(control: Control) -> bool:
        """In this profile: it can be verified in the profile's environment, and all its evidence is among
        what the profile runs. Anything else is reported, as NOT_TESTED, and is not this run's verdict."""
        return (
            control.applies(profile.environment)
            # a run decides the levels its environment can reach; the rest is reported and decides nothing
            and (profile.environment != Environment.LOCAL or control.level <= policy.LOCAL_CEILING)
            and all(source_of(e) in allowed for e in control.evidence)
        )

    started = datetime.now(UTC)
    revision = _git(root, "rev-parse", "--short=12", "HEAD") or "unknown"
    run_id = f"{started:%Y%m%dT%H%M%SZ}-{profile_name}-{revision}"
    prints = lifecycle.fingerprint(root, profiles.parts, manifest)
    version = prints.get("definition") or revision
    out = root / ARTIFACTS / manifest.id / version / run_id
    out.mkdir(parents=True, exist_ok=True)
    state, changed, gates = lifecycle.standing(root, profiles.parts, manifest)

    needed = {source_of(e) for c in mine if selected(c) for e in c.evidence} & set(profiles.sources)
    secrets = known_secrets(root)
    ran: dict[str, Ran] = {}
    print(
        f"certify {manifest.id} with {profile_name}: {sum(map(selected, mine))} of {len(mine)} controls, "
        f"sources {sorted(needed)}",
        file=sys.stderr,
    )
    for name in profile.sources:  # in the profile's order: tests before the live checks
        if name in needed:
            ran[name] = run_source(name, profiles.sources[name], root, out, secrets)

    cases: list[str] = []
    mock_cases: list[str] = []
    if manifest.evaluation:
        from agent_platform.evaluation import load

        every = [c for c in load(root / manifest.evaluation.dataset) if c.agent == manifest.evaluation.agent]
        cases, mock_cases = [c.id for c in every], [c.id for c in every if c.mock]
    context = Context(root, manifest, ran, started.date(), cases, mock_cases)

    results = []
    for control in mine:
        checks = [check(reference.replace("{agent}", manifest.id), context) for reference in control.evidence]
        status, reason = policy.decide(control, checks)
        if not control.applies(profile.environment) and status not in (Status.NOT_APPLICABLE, Status.FAIL):
            status, reason = (
                Status.NOT_TESTED,
                f"only a {'/'.join(sorted(control.environments))} run can verify this",
            )
        results.append(policy.Result(control, status, reason, checks, selected=selected(control)))
    refused = policy.waive(results, manifest, started.date())
    verdict = policy.verdict(results, profile.environment)

    measured = out / MEASURED
    latest = root / ARTIFACTS / MEASURED
    if "five-users" in ran and latest.exists() and latest.stat().st_mtime >= started.timestamp():
        shutil.copy(latest, measured)
    from agent_platform.runtime import prompts

    scopes: dict[str, Counter[str]] = {}
    for r in results:
        scopes.setdefault(scope_of(r.control, profiles), Counter())[r.status.value] += 1
    result: dict[str, Any] = {
        "run_id": run_id,
        "profile": profile_name,
        "environment": profile.environment.value,
        "subject": {
            "id": manifest.id,
            "name": manifest.name,
            "kind": manifest.kind,
            "version": version,
            "definition": manifest.definition,
        },
        "revision": revision,
        "dirty": bool(_git(root, "status", "--porcelain")),
        "started": started.isoformat(timespec="seconds"),
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "catalogue_version": catalogue.version,
        "prompts": prompts.VERSION,
        **describe(root, manifest),
        "fingerprint": prints,
        "standing": {"state": state, "changed": changed, "gates": gates},
        "verdict": {
            "status": verdict.status.value,
            "level": verdict.level,
            "level_name": verdict.level_name,
            "notice": verdict.notice,
            "blockers": verdict.blockers,
            "next_level": verdict.next_level,
            "exit_code": verdict.exit_code,
        },
        "counts": dict(Counter(r.status.value for r in results)),
        "scopes": {name: dict(counts) for name, counts in sorted(scopes.items())},
        "waivers_refused": refused,
        "sources": [
            {
                "source": r.source,
                "outcome": f"{r.skipped[0].value}: {r.skipped[1]}"
                if r.skipped
                else ("timed out" if r.timed_out else f"exit {r.exit_code}"),
                "started": r.started,
                "seconds": r.seconds,
                "log": r.log,
            }
            for r in ran.values()
        ],
        "measurements": json.loads(measured.read_text(encoding="utf-8")) if measured.exists() else [],
        "controls": [
            {
                "id": r.control.id,
                "gate": r.control.gate,
                "category": r.control.category,
                "name": r.control.name,
                "severity": r.control.severity,
                "level": r.control.level,
                "scope": scope_of(r.control, profiles),
                "environments": sorted(e.value for e in r.control.environments),
                "verification": r.control.verification,
                "selected": r.selected,
                "status": r.status.value,
                "reason": r.reason,
                "waived_from": r.waived_from.value if r.waived_from else None,
                "waiver": r.waiver,
                "gap": r.control.gap,
                "remediation": r.control.remediation,
                "procedure": r.control.procedure,
                "required_evidence": r.control.required_evidence,
                "checks": [
                    {"reference": c.reference, "status": c.status.value, "detail": c.detail, "log": c.log}
                    for c in r.checks
                ],
            }
            for r in results
        ],
    }
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (out / "report.md").write_text(report.markdown(result) + "\n", encoding="utf-8")
    (out / "report.html").write_text(report.as_html(result), encoding="utf-8")
    result["evidence"] = out.relative_to(root).as_posix()
    if record:
        was = lifecycle.recorded(root, manifest.id)
        ran_now = {c["id"] for c in result["controls"] if c["selected"]}
        dropped = sorted(set(was["passed"]) & {c.id for c in mine} - ran_now) if was else []
        if dropped:
            # a narrower profile would forget what the recorded run proved, and CI would stop comparing it
            print(f"not recorded: this profile does not run {len(dropped)} controls the recorded run passed")
        else:
            kept = lifecycle.record(root, result)
            print(f"recorded: {kept.relative_to(root).as_posix()}")
    return result


def summary(result: dict[str, Any]) -> str:
    verdict, counts = result["verdict"], result["counts"]
    lines = [
        f"{result['subject']['id']} / {result['profile']}: {verdict['status']}; "
        f"level {verdict['level']} ({verdict['level_name']})"
        + (f"; {verdict['notice']}" if verdict["notice"] else ""),
        "controls: " + ", ".join(f"{counts.get(s.value, 0)} {s.value}" for s in Status),
    ]
    lines += [f"  stops it: {line}" for line in verdict["blockers"][:12]]
    if len(verdict["blockers"]) > 12:
        lines.append(f"  and {len(verdict['blockers']) - 12} more: see the report")
    lines.append(f"evidence and reports: {result['evidence']}")
    return "\n".join(lines)


def main(root: Path, arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="uv run tasks.py certify")
    parser.add_argument("--profile", help="a profile of certification/profiles.yaml")
    parser.add_argument(
        "--agent", help="an agent with a manifest in certification/agents; left out: the platform"
    )
    parser.add_argument(
        "--no-paid", action="store_true", help="leave out what calls a model that is paid for"
    )
    parser.add_argument("--record", action="store_true", help="keep this run as the subject's certification")
    parser.add_argument("--list", action="store_true", help="profiles and agents, and stop")
    parser.add_argument(
        "--regressions",
        action="store_true",
        help="exit 1 only when a control the recorded certification passed does not pass now (for CI)",
    )
    given = parser.parse_args(arguments)
    if given.list or not given.profile:
        profiles = load_profiles(root)
        for name, profile in profiles.profiles.items():
            print(f"{name:22} {profile.environment.value:10} {profile.about}")
        print("agents: " + ", ".join(agents(root)))
        return 0 if given.list else 2
    result = certify(root, given.profile, given.agent, paid=not given.no_paid, record=given.record)
    print(summary(result))
    if given.regressions:
        return regressions(root, result)
    return int(result["verdict"]["exit_code"])


def regressions(root: Path, result: dict[str, Any]) -> int:
    """For CI while known gaps keep the verdict at FAIL: what passed when a person last recorded a run must
    still pass. A control this profile does not run is not compared."""
    was = lifecycle.recorded(root, result["subject"]["id"])
    if was is None:
        print("nothing is recorded to compare with (certify --record)")
        return 2
    held = set(was["passed"])
    lost = [c for c in result["controls"] if c["selected"] and c["id"] in held and c["status"] != "PASS"]
    for control in lost:
        print(f"  no longer passes: {control['id']} {control['name']}: {control['status']}")
    compared = sum(c["selected"] and c["id"] in held for c in result["controls"])
    print(f"regressions against {was['run_id']}: {len(lost)} of {compared} compared")
    if not compared:
        return 2  # nothing was compared: that is not a pass
    return 1 if lost else 0


def status(root: Path, arguments: list[str]) -> int:
    """What each subject is certified as now. Exit 1 when a certification no longer holds."""
    parser = argparse.ArgumentParser(prog="uv run tasks.py certify-status")
    parser.add_argument("--agent")
    given = parser.parse_args(arguments)
    profiles, stale = load_profiles(root), False
    for subject in [given.agent] if given.agent else [None, *agents(root)]:
        manifest = load_manifest(root, subject)
        state, changed, gates = lifecycle.standing(root, profiles.parts, manifest)
        was = lifecycle.recorded(root, manifest.id)
        line = f"{manifest.id:12} {state}"
        if was:
            line += f" (level {was['level']} by {was['profile']} at {was['revision']}, {was['recorded']})"
        if changed:
            line += f"\n{'':12} changed: {', '.join(changed)}; prove again gates {', '.join(gates)}"
        print(line)
        stale = stale or state in ("EXPIRED", "SUSPENDED")
    return 1 if stale else 0

"""The control catalogue as a page for people, made from the files the engine reads: it cannot differ."""

from pathlib import Path

from agent_platform.certification.catalogue import GATES, LEVELS, load_catalogue, load_profiles


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render(root: Path) -> str:
    catalogue, profiles = load_catalogue(root), load_profiles(root)
    out = [
        "# Certification control catalogue",
        "",
        f"Generated from `certification/controls.yaml` (version {catalogue.version}) by "
        "`uv run tasks.py certify-catalogue`. Do not edit: change the YAML and generate again.",
        "",
        f"{len(catalogue.controls)} controls: "
        f"{sum(c.scope == 'platform' for c in catalogue.controls)} of the platform, "
        f"{sum(c.scope == 'agent' for c in catalogue.controls)} proven again for every agent.",
        "",
        "A control passes only when every evidence reference ran in the run and passed. `Built` says what "
        "the assessment found: `no` fails without running anything, `partial` fails even when what exists "
        "passes. "
        "Critical and high controls stop a level; medium and low are reported.",
        "",
        "## Levels",
        "",
        *[f"- **{n}. {name}**" for n, name in LEVELS.items()],
        "",
        "## Profiles",
        "",
        "| Profile | Environment | Runs | What it is |",
        "|---|---|---|---|",
        *[
            f"| `{name}` | {p.environment.value} | {', '.join(p.sources)} | {_cell(p.about)} |"
            for name, p in profiles.profiles.items()
        ],
        "",
    ]
    for scope, title in (("platform", "Platform controls"), ("agent", "Controls of one agent")):
        out += [f"## {title}", ""]
        for gate, name in GATES.items():
            rows = [c for c in catalogue.controls if c.scope == scope and c.gate == gate]
            if not rows:
                continue
            out += [
                f"### Gate {gate}: {name}",
                "",
                "| Id | Requirement | Severity | Level | Where | Built | Verified by | Evidence | Gap and "
                "remediation |",
                "|---|---|---|---|---|---|---|---|---|",
            ]
            for c in rows:
                evidence = "<br>".join(f"`{e}`" for e in c.evidence) or _cell(
                    c.procedure or c.not_applicable or "none"
                )
                gap = " ".join(filter(None, [c.gap, f"**Fix:** {c.remediation}" if c.remediation else ""]))
                where = "/".join(sorted(e.value for e in c.environments))
                out.append(
                    f"| {c.id} | {_cell(c.name)} | {c.severity} | {c.level} | {where} | "
                    f"{'n/a' if c.not_applicable else c.implemented} | {c.verification} | {evidence} | "
                    f"{_cell(gap)} |"
                )
            out.append("")
    return "\n".join(out)

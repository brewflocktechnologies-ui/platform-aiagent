"""The report of one run: the same result as JSON (for machines), Markdown and HTML (for people). The
Markdown and HTML are made from the JSON alone, so nothing can be shown that the machine result lacks."""

import html
from typing import Any

from agent_platform.certification.catalogue import GATES, LEVELS, Status

_ORDER = [s.value for s in Status]


def _table(heads: list[str], rows: list[list[str]]) -> str:
    def cell(text: str) -> str:
        return str(text).replace("|", "\\|").replace("\n", " ")

    lines = ["| " + " | ".join(heads) + " |", "|" + "---|" * len(heads)]
    return "\n".join(lines + ["| " + " | ".join(cell(c) for c in row) + " |" for row in rows])


def markdown(result: dict[str, Any]) -> str:
    verdict, subject, controls = result["verdict"], result["subject"], result["controls"]
    selected = [c for c in controls if c["selected"]]
    out = [
        f"# Certification report: {subject['name']} ({subject['kind']})",
        "",
        f"**Verdict of this run: {verdict['status']}** — profile `{result['profile']}`, "
        f"environment {result['environment']}.",
        f"**Level reached: {verdict['level']} ({verdict['level_name']}).**"
        + (f" **{verdict['notice']}**" if verdict["notice"] and verdict["level"] else ""),
        "",
        "A level is reached only when every critical and high control of it and of the levels below passed "
        "in this "
        "run. Nothing is averaged: one failed mandatory control fails the run. A control that did not run is "
        "NOT_TESTED, never passed.",
        "",
        _table(
            ["", ""],
            [
                ["Run", result["run_id"]],
                ["Subject", f"{subject['id']} {subject.get('version') or ''}".strip()],
                [
                    "Source revision",
                    f"{result['revision']}{' (uncommitted changes)' if result['dirty'] else ''}",
                ],
                ["Started, finished (UTC)", f"{result['started']}, {result['finished']}"],
                ["Machine", result["machine"]],
                ["Model provider and models", result["provider"]],
                ["Knowledge provider", result["rag_provider"]],
                ["Prompts version", result["prompts"]],
                ["Lifecycle state before this run", result["standing"]["state"]],
                [
                    "Catalogue",
                    f"version {result['catalogue_version']}, {len(controls)} controls for this subject",
                ],
            ],
        ),
        "",
    ]
    if result["standing"]["changed"]:
        out += [
            f"Changed since the recorded certification: {', '.join(result['standing']['changed'])}. "
            f"Gates to prove again: {', '.join(result['standing']['gates'])}.",
            "",
        ]
    if verdict["blockers"]:
        out += ["## What stops this run", ""] + [f"- {line}" for line in verdict["blockers"]] + [""]
    if verdict["next_level"]:
        nxt = verdict["level"] + 1
        out += [f"## What level {nxt} ({LEVELS.get(nxt, '')}) still needs", ""]
        out += [f"- {line}" for line in verdict["next_level"]] + [""]
    if result["waivers_refused"]:
        out += ["## Waivers refused", ""] + [f"- {line}" for line in result["waivers_refused"]] + [""]

    out += ["## By verification scope", ""]
    out += [
        _table(
            ["Scope", *_ORDER],
            [[name, *[str(counts.get(s, 0)) for s in _ORDER]] for name, counts in result["scopes"].items()],
        ),
        "",
        "## By gate (controls selected by this profile)",
        "",
        _table(
            ["Gate", *_ORDER],
            [
                [
                    f"{gate} {GATES[gate]}",
                    *[str(sum(c["status"] == s for c in selected if c["gate"] == gate)) for s in _ORDER],
                ]
                for gate in GATES
            ],
        ),
        "",
        "## Sources run",
        "",
        _table(
            ["Source", "Outcome", "Seconds", "Evidence file"],
            [[s["source"], s["outcome"], str(s["seconds"]), s["log"] or ""] for s in result["sources"]],
        ),
        "",
    ]
    if result.get("measurements"):
        out += ["## Measurements", "", "How each figure was obtained is in the evidence file named.", ""]
        out += [
            _table(
                ["Figure", "Value", "From"],
                [[m["name"], str(m["value"]), m["from"]] for m in result["measurements"]],
            ),
            "",
        ]
    for title, wanted in (
        ("Failed", "FAIL"),
        ("Blocked", "BLOCKED"),
        ("Waived", "WAIVED"),
        ("Not tested (outstanding work)", "NOT_TESTED"),
        ("Passed", "PASS"),
        ("Not applicable", "NOT_APPLICABLE"),
    ):
        rows = [c for c in controls if c["status"] == wanted]
        if not rows:
            continue
        out += [f"## {title}: {len(rows)}", ""]
        out += [
            _table(
                ["Control", "Severity", "Level", "Where", "Requirement", "Why", "Evidence"],
                [
                    [
                        c["id"],
                        c["severity"],
                        str(c["level"]),
                        "/".join(c["environments"]),
                        c["name"],
                        c["reason"] + (f" Waiver: {c['waiver']}" if c["waiver"] else ""),
                        "; ".join(f"{k['reference']} = {k['status']}" for k in c["checks"])
                        or c["verification"],
                    ]
                    for c in rows
                ],
            ),
            "",
        ]
    return "\n".join(out)


_CSS = (
    "body{font:14px/1.5 system-ui,sans-serif;margin:2rem auto;max-width:76rem;padding:0 1rem;color:#1c1c1c}"
    "table{border-collapse:collapse;width:100%;margin:.5rem 0 1.5rem}"
    "th,td{border:1px solid #d5d5d5;padding:.3rem .5rem;"
    "text-align:left;vertical-align:top}th{background:#f3f3f3}.PASS{color:#11652c}.FAIL{color:#a40e26;font-weight:600}"
    ".BLOCKED,.WAIVED{color:#8a5300}.NOT_TESTED,.NOT_APPLICABLE{color:#555}"
    "code{background:#f3f3f3;padding:0 .2rem}"
)


def as_html(result: dict[str, Any]) -> str:
    """The Markdown report as one plain page: headings, paragraphs, lists and tables, nothing else."""
    body, table = [], False
    for line in markdown(result).splitlines():
        text = html.escape(line)
        for status in _ORDER:
            text = text.replace(f"| {status} ", f'| <span class="{status}">{status}</span> ')
        if line.startswith("|"):
            cells = [c.strip() for c in text.strip("|").split(" | ")]
            if set(line) <= set("|-"):
                continue
            tag = "td" if table else "th"
            body.append(
                ("" if table else "<table>")
                + "<tr>"
                + "".join(f"<{tag}>{c}</{tag}>" for c in cells)
                + "</tr>"
            )
            table = True
            continue
        if table:
            body.append("</table>")
            table = False
        if line.startswith("# "):
            body.append(f"<h1>{text[2:]}</h1>")
        elif line.startswith("## "):
            body.append(f"<h2>{text[3:]}</h2>")
        elif line.startswith("- "):
            body.append(f"<li>{text[2:]}</li>")
        elif line:
            body.append(f"<p>{text}</p>")
    if table:
        body.append("</table>")
    title = html.escape(f"Certification: {result['subject']['name']}")
    return (
        f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title><style>{_CSS}</style>\n'
        + "\n".join(body)
        + "\n</html>\n"
    )

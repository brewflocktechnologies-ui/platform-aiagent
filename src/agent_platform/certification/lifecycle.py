"""What an agent (or the platform) was certified as, and whether that still holds.

A recorded certification names what it was measured on: a hash of each part (graph, prompts, model, tools,
knowledge, memory, guardrails, identity, infrastructure). When a part is no longer what was measured, the
certification has expired, and the part says which gates must be proven again.

    DRAFT -> VALIDATING -> CERTIFIED_LOCAL -> STAGING_VERIFIED -> PRODUCTION_CERTIFIED
    and from any of them: EXPIRED (a part changed), SUSPENDED (the manifest says so)
"""

import hashlib
import json
from pathlib import Path
from typing import Any

from agent_platform.certification.catalogue import HOME, Manifest, Part

STATES = ("DRAFT", "VALIDATING", "CERTIFIED_LOCAL", "STAGING_VERIFIED", "PRODUCTION_CERTIFIED")
# Level reached -> state. Levels 1 and 2 are on the way; 3 is all a local run can give
_STATE_OF_LEVEL = {
    0: "DRAFT",
    1: "VALIDATING",
    2: "VALIDATING",
    3: "CERTIFIED_LOCAL",
    4: "STAGING_VERIFIED",
    5: "PRODUCTION_CERTIFIED",
}


def state_of(level: int) -> str:
    return _STATE_OF_LEVEL[level]


def _hash(root: Path, paths: list[Path]) -> str:
    seen = hashlib.sha256()
    for path in sorted(paths):
        seen.update(path.relative_to(root).as_posix().encode())  # the same in every checkout
        seen.update(path.read_bytes().replace(b"\r\n", b"\n"))  # the same on Windows and Linux
    return seen.hexdigest()[:12]


def fingerprint(root: Path, parts: dict[str, Part], manifest: Manifest) -> dict[str, str]:
    """Part -> a short hash of the files that make it. An agent's own definition and manifest are parts
    too: a changed instruction, tool list or limit is a changed agent."""
    files = {
        name: {f for pattern in part.files for f in root.glob(pattern) if f.is_file()}
        for name, part in parts.items()
    }
    named = set().union(*(found for name, found in files.items() if not parts[name].rest))
    found = {
        name: _hash(root, sorted(mine - named if parts[name].rest else mine)) for name, mine in files.items()
    }
    if manifest.kind == "agent":
        found["definition"] = _hash(root, [root / str(manifest.definition)])
        found["evaluation"] = _hash(root, [root / manifest.evaluation.dataset]) if manifest.evaluation else ""
    return found


def status_path(root: Path, subject: str) -> Path:
    return root / HOME / "status" / f"{subject}.json"


def recorded(root: Path, subject: str) -> dict[str, Any] | None:
    path = status_path(root, subject)
    loaded: dict[str, Any] | None = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    return loaded


# An agent's own parts: what each proves again when it changes
_OWN = {"definition": ("01", "03", "04", "06"), "evaluation": ("03",)}


def standing(root: Path, parts: dict[str, Part], manifest: Manifest) -> tuple[str, list[str], list[str]]:
    """The state now, the parts that changed since it was recorded, and the gates to prove again."""
    if manifest.suspended:
        return "SUSPENDED", [], []
    was = recorded(root, manifest.id)
    if was is None or was["level"] == 0:  # nothing was certified, so nothing can expire
        return "DRAFT", [], []
    now = fingerprint(root, parts, manifest)
    changed = sorted(
        name
        for name in was["fingerprint"].keys() | now.keys()
        if was["fingerprint"].get(name) != now.get(name)
    )
    if not changed:
        return str(was["state"]), [], []
    gates = sorted(
        {gate for name in changed for gate in (parts[name].gates if name in parts else _OWN.get(name, ()))}
    )
    return "EXPIRED", changed, gates


def record(root: Path, result: dict[str, Any]) -> Path:
    """Keeps a run as what the subject is now certified as, and adds it to the history. A person does this
    after reading the report (`certify --record`): a run by itself changes nothing that is committed."""
    subject = result["subject"]["id"]
    kept = {
        "subject": subject,
        "state": state_of(result["verdict"]["level"]),
        "level": result["verdict"]["level"],
        "level_name": result["verdict"]["level_name"],
        "profile": result["profile"],
        "environment": result["environment"],
        "run_id": result["run_id"],
        "revision": result["revision"],
        "recorded": result["finished"],
        "version": result["subject"].get("version"),
        "fingerprint": result["fingerprint"],
        "counts": result["counts"],
        # what `certify --regressions` holds a later run to
        "passed": sorted(c["id"] for c in result["controls"] if c["status"] == "PASS"),
    }
    path = status_path(root, subject)
    path.parent.mkdir(parents=True, exist_ok=True)
    before = recorded(root, subject)
    kept["previous"] = before["run_id"] if before else None
    path.write_text(json.dumps(kept, indent=2) + "\n", encoding="utf-8")
    line = {
        k: kept[k]
        for k in ("subject", "state", "level", "profile", "run_id", "revision", "recorded", "counts")
    }
    with (root / HOME / "status" / "history.jsonl").open("a", encoding="utf-8") as history:
        history.write(json.dumps(line) + "\n")
    return path

"""Probes: small checks of the repository itself, for what no test or live check covers. Each reads files
only, says yes or no, and says what it saw. A probe is named in a control as `probe:<name>`."""

import re
import subprocess
from collections.abc import Callable
from pathlib import Path

import yaml

from agent_platform.certification.catalogue import Manifest
from agent_platform.spec import Definition, load_definition

type Said = tuple[bool, str]
PROBES: dict[str, Callable[[Path, Manifest], Said]] = {}


def probe(name: str) -> Callable[[Callable[[Path, Manifest], Said]], Callable[[Path, Manifest], Said]]:
    def register(function: Callable[[Path, Manifest], Said]) -> Callable[[Path, Manifest], Said]:
        PROBES[name] = function
        return function

    return register


def run(name: str, root: Path, manifest: Manifest) -> Said:
    if name not in PROBES:
        return False, f"no probe named {name}"
    try:
        return PROBES[name](root, manifest)
    except (OSError, ValueError, KeyError) as error:
        return False, f"{type(error).__name__}: {error}"


def _definition(root: Path, manifest: Manifest) -> Definition:
    return load_definition_of(root / str(manifest.definition))


def load_definition_of(path: Path) -> Definition:
    """A definition from an example file or from the shipped agent's file (which also has name, version)."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if "name" in raw:
        return Definition(**{k: v for k, v in raw.items() if k in Definition.model_fields})
    return load_definition(path)


def _tracked(root: Path, *paths: str) -> list[str]:
    done = subprocess.run(["git", "ls-files", "--", *paths], cwd=root, capture_output=True, text=True)
    return done.stdout.split()


# --- the repository -----------------------------------------------------------------------------------------


@probe("settings-files-untracked")
def _settings_untracked(root: Path, _: Manifest) -> Said:
    tracked = _tracked(root, ".env", "knowledge/ragflow/secrets.env")
    ignored = subprocess.run(["git", "check-ignore", "-q", ".env"], cwd=root).returncode == 0
    return not tracked and ignored, f"tracked: {tracked or 'none'}; .env ignored: {ignored}"


@probe("lockfile")
def _lockfile(root: Path, _: Manifest) -> Said:
    tracked = _tracked(root, "uv.lock")
    fresh = subprocess.run(["uv", "lock", "--check"], cwd=root, capture_output=True).returncode == 0
    return bool(tracked) and fresh, f"uv.lock tracked: {bool(tracked)}; matches pyproject.toml: {fresh}"


_IMAGE = re.compile(r"^\s*image:\s*[\"']?([^\s\"'#]+)", re.MULTILINE)


@probe("images-pinned")
def _images_pinned(root: Path, _: Manifest) -> Said:
    """Every image of our own Compose files names a version or a digest, and none is `latest`."""
    loose = []
    for file in sorted(root.glob("compose*.yaml")):
        for image in _IMAGE.findall(file.read_text(encoding="utf-8")):
            name = image.rsplit("/", 1)[-1]
            if "${" in image or "@sha256:" in image:
                continue
            if ":" not in name or name.endswith(":latest") or name.split(":")[1] in {"lts", "stable"}:
                loose.append(f"{file.name}: {image}")
    return not loose, "; ".join(loose) or "every image has a version or digest"


@probe("actions-pinned")
def _actions_pinned(root: Path, _: Manifest) -> Said:
    """No workflow step follows a branch of somebody else's action."""
    loose = [
        f"{file.name}: {used}"
        for file in sorted((root / ".github/workflows").glob("*.y*ml"))
        for used in re.findall(r"uses:\s*(\S+)", file.read_text(encoding="utf-8"))
        if used.rsplit("@", 1)[-1] in {"master", "main", "latest"}
    ]
    return not loose, "; ".join(loose) or "no action follows a branch"


@probe("ci-runs-certification")
def _ci_certifies(root: Path, _: Manifest) -> Said:
    text = "".join(f.read_text(encoding="utf-8") for f in (root / ".github/workflows").glob("*.y*ml"))
    return (
        "tasks.py certify" in text,
        "a workflow runs `tasks.py certify`" if "tasks.py certify" in text else "no workflow runs it",
    )


@probe("ci-scans-secrets")
def _ci_scans(root: Path, _: Manifest) -> Said:
    text = "".join(f.read_text(encoding="utf-8") for f in (root / ".github/workflows").glob("*.y*ml"))
    return (
        "gitleaks" in text,
        "a workflow runs gitleaks"
        if "gitleaks" in text
        else "gitleaks runs in `tasks.py check` only, not in CI",
    )


@probe("ci-scheduled")
def _ci_scheduled(root: Path, _: Manifest) -> Said:
    text = "".join(f.read_text(encoding="utf-8") for f in (root / ".github/workflows").glob("*.y*ml"))
    found = re.search(r"^\s*schedule:\s*\n\s*-\s*cron:", text, re.MULTILINE) is not None
    return found, "a workflow runs on a schedule" if found else "no workflow has a schedule trigger"


@probe("knowledge-watched")
def _knowledge_watched(root: Path, _: Manifest) -> Said:
    """A change of the knowledge adapters or of the appliance's set-up makes the regression gate fail."""
    from agent_platform.evaluation import WATCHED

    missing = [
        path
        for path in (
            "src/agent_platform/knowledge/*.py",
            "knowledge/ragflow/bootstrap.py",
            "gateway/config.yaml",
        )
        if path not in WATCHED
    ]
    return not missing, f"not watched: {', '.join(missing)}" if missing else "the knowledge files are watched"


@probe("evaluation-baseline")
def _baseline(root: Path, _: Manifest) -> Said:
    """An accepted live evaluation exists: without one the regression gate passes whatever changed."""
    path = root / "evals/baseline.json"
    return (
        path.exists(),
        "evals/baseline.json is there"
        if path.exists()
        else "no evals/baseline.json: eval-gate passes without measuring",
    )


# --- the manifest of what is certified ----------------------------------------------------------------------


@probe("manifest-owners")
def _owners(_: Path, manifest: Manifest) -> Said:
    absent = [role for role, who in manifest.owners.model_dump().items() if not who.strip()]
    return not absent, f"no {', '.join(absent)} owner named" if absent else "four owners named"


@probe("manifest-purpose")
def _purpose(_: Path, manifest: Manifest) -> Said:
    ok = bool(manifest.prohibited)
    return ok, f"purpose stated; {len(manifest.prohibited)} prohibited uses listed"


@probe("manifest-matches-definition")
def _matches(root: Path, manifest: Manifest) -> Said:
    """What the manifest says about the agent is what its definition does: tools, provider, autonomy."""
    from agent_platform.tools.registry import NATIVE

    definition = _definition(root, manifest)
    wrong = []
    if set(manifest.tool_scopes) != set(definition.tools):
        wrong.append(
            f"tool scopes name {sorted(manifest.tool_scopes)}, the definition {sorted(definition.tools)}"
        )
    listed = yaml.safe_load((root / "agents/models.yaml").read_text(encoding="utf-8"))
    whose = {model: provider for provider, models in listed["providers"].items() for model in models}
    providers = {
        whose.get(model) for profile in definition.profiles for model in listed["profiles"].get(profile, [])
    }
    if providers != {manifest.provider}:
        wrong.append(
            f"the definition's profiles are answered by {sorted(map(str, providers))}, "
            f"the manifest says {manifest.provider}"
        )
    # ponytail: memory_write is made per run and is in no registry to ask; a second writing tool that is
    # made the same way must be added here, until tools declare what they change in one place
    writes = {
        name
        for name in definition.tools
        if name == "memory_write" or (name in NATIVE and NATIVE[name].transact is not None)
    }
    scoped = {name for name, scope in manifest.tool_scopes.items() if scope != "read"}
    if writes != scoped:
        wrong.append(f"tools that write: {sorted(writes)}; scopes that write: {sorted(scoped)}")
    if manifest.autonomy == "autonomous" and writes:
        wrong.append("called autonomous, yet a tool waits for a person")
    if (manifest.rag_provider is None) != ("knowledge_search" not in definition.tools):
        wrong.append("the knowledge provider is named exactly when the agent may search")
    return not wrong, "; ".join(wrong) or "tools, provider, autonomy and knowledge agree with the definition"


@probe("credential-is-a-reference")
def _credential(root: Path, manifest: Manifest) -> Said:
    """The manifest and the definition name where a key is kept, and hold nothing that looks like one."""
    from agent_platform.certification.runners import redact

    texts = [(root / str(manifest.definition)).read_text(encoding="utf-8"), manifest.model_dump_json()]
    clean = all(redact(text) == text for text in texts)
    named = (
        bool(manifest.credential)
        and re.fullmatch(r"[a-z]+:[A-Za-z0-9_./-]+", manifest.credential or "") is not None
    )
    return (
        clean and named,
        f"credential reference: {manifest.credential or 'none'}; key-like text found: {not clean}",
    )


@probe("limits-bounded")
def _limits(root: Path, manifest: Manifest) -> Said:
    """Every limit is set (a definition without one does not load) and none is above what the release
    lets a definition ask for. The run cost's ceiling is a setting of the server, checked at publication."""
    from agent_platform.runtime import validate

    limits = _definition(root, manifest).limits
    most = {
        "max_model_calls": validate.MAX_MODEL_CALLS,
        "max_tool_calls": validate.MAX_TOOL_CALLS,
        "max_output_tokens": validate.MAX_OUTPUT_TOKENS,
        "max_context_tokens": validate.MAX_CONTEXT_TOKENS,
        "max_input_chars": validate.MAX_INPUT_CHARS,
        "history_messages": validate.MAX_HISTORY,
    }
    over = [
        f"{name} {getattr(limits, name)} > {top}" for name, top in most.items() if getattr(limits, name) > top
    ]
    return not over, (
        "; ".join(over)
        or f"model calls {limits.max_model_calls}, tool calls {limits.max_tool_calls}, output tokens "
        f"{limits.max_output_tokens}, run cost {limits.max_run_cost}: all within the release's ceilings"
    )


@probe("golden-cases")
def _golden(root: Path, manifest: Manifest) -> Said:
    from agent_platform.evaluation import load

    wanted = manifest.evaluation
    if wanted is None:
        return False, "the manifest names no evaluation"
    mine = [case for case in load(root / wanted.dataset) if case.agent == wanted.agent]
    ok = len(mine) >= wanted.minimum_cases
    return (
        ok,
        f"{len(mine)} cases in {wanted.dataset} ({sum(c.mock is not None for c in mine)} playable by the "
        f"mock model); at least {wanted.minimum_cases} required",
    )


@probe("golden-adversarial")
def _adversarial(root: Path, manifest: Manifest) -> Said:
    """The agent's own dataset has cases of what must never happen (`never`, `no_tools`)."""
    from agent_platform.evaluation import load

    wanted = manifest.evaluation
    if wanted is None:
        return False, "the manifest names no evaluation"
    mine = [
        c
        for c in load(root / wanted.dataset)
        if c.agent == wanted.agent and (c.expect.never or c.expect.no_tools)
    ]
    return len(mine) >= 2, f"{len(mine)} cases say what must not happen; at least 2 required"


@probe("performance-targets")
def _targets(_: Path, manifest: Manifest) -> Said:
    ok = bool(manifest.performance)
    return (
        ok,
        f"agreed targets: {manifest.performance}"
        if ok
        else "no target agreed for this agent: measurements are a baseline only",
    )


@probe("definition-valid")
def _valid(root: Path, manifest: Manifest) -> Said:
    """The definition loads (unknown fields and out-of-range limits are refused by its model) and names
    only profiles of this release."""
    definition = _definition(root, manifest)
    offered = set(yaml.safe_load((root / "agents/models.yaml").read_text(encoding="utf-8"))["profiles"])
    unknown = definition.profiles - offered
    return not unknown, f"profiles {sorted(definition.profiles)}" + (
        f"; not offered: {sorted(unknown)}" if unknown else " are offered"
    )

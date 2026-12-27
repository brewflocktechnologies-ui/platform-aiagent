"""How evidence is run and read. A source (a test suite, a command of tasks.py) is run once and kept as a
`Ran`; every evidence reference of every control is then answered from what the sources left behind.

Nothing here decides that something passed without output saying so: a test that is not in the report, a
line a command did not print, a source that was not run are all NOT_TESTED."""

import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from agent_platform.certification import probes
from agent_platform.certification.catalogue import Manifest, Source, Status, source_of

# --- what a source needs ------------------------------------------------------------------------------------


def _container(name: str) -> Callable[[Path], str]:
    def missing(root: Path) -> str:
        found = subprocess.run(
            ["docker", "ps", "-q", "--filter", f"name=^{name}$"], capture_output=True, text=True, cwd=root
        )
        return "" if found.stdout.strip() else f"container {name} is not running"

    return missing


def _healthy(name: str, wait: int = 90) -> Callable[[Path], str]:
    """Running and answering its health check. A source before this one may have just restarted it (the
    integration suite stops the service), so it is given time: a live check would fail against it."""

    def missing(root: Path) -> str:
        asked = ["docker", "inspect", "--format", "{{.State.Health.Status}}", name]
        until = time.monotonic() + wait
        while True:
            said = subprocess.run(asked, capture_output=True, text=True, cwd=root).stdout.strip()
            if said == "healthy":
                return ""
            if not said or time.monotonic() > until:
                return f"container {name} is {said or 'not running'}"
            time.sleep(2)

    return missing


def _setting(*names: str) -> Callable[[Path], str]:
    def missing(root: Path) -> str:
        env = root / ".env"
        lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
        have = {line.split("=", 1)[0] for line in lines if "=" in line and line.split("=", 1)[1].strip()}
        absent = [name for name in names if name not in have]
        return f".env has no {' or '.join(absent)}" if absent else ""

    return missing


def _all(*checks: Callable[[Path], str]) -> Callable[[Path], str]:
    return lambda root: next((said for check in checks if (said := check(root))), "")


# Name -> a check that says what is missing, or nothing. Names only: a value is never read out
PREREQUISITES: dict[str, Callable[[Path], str]] = {
    "docker": lambda root: (
        "" if subprocess.run(["docker", "info"], capture_output=True, cwd=root).returncode == 0
        else "Docker is not running"
    ),
    "database": _container("platform-db-local"),
    "gateway": _container("platform-traefik"),
    "keycloak": _container("platform-keycloak"),
    "service": _healthy("platform-aiagent"),
    "bff": _container("platform-admin-bff"),
    "model": _all(_container("platform-aiagent-gateway"), _setting("MODEL_GATEWAY_URL", "GEMINI_API_KEY")),
    "rag": _all(_container("platform-aiagent-ragflow"), _setting("RAGFLOW_URL", "RAGFLOW_API_KEY")),
    "tracing": _all(_container("platform-aiagent-langfuse"), _setting("LANGFUSE_PUBLIC_KEY")),
}  # fmt: skip


# --- what must never reach an evidence file -----------------------------------------------------------------

_SECRETS = (
    re.compile(r"eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}"),  # a signed token
    re.compile(r"\b(sk|pk|ragflow)-[\w-]{12,}"),
    re.compile(r"(?<=://)[^\s/:@]+:[^\s/@]+(?=@)"),  # user:password in an address
    re.compile(r"\bAIza[\w-]{20,}"),
    re.compile(r"(?i)\b(bearer|basic)\s+[\w.+/=-]{12,}"),
    # NAME_PASSWORD=..., "token": "...": the name may be part of a longer one, the value may be quoted
    re.compile(r"(?i)(password|secret|api[_-]?key|token)(\w*[\"']?\s*[=:]\s*[\"']?)[^\s,'\"}]{6,}"),
)


def redact(text: str, known: tuple[str, ...] = ()) -> str:
    """Output of a command, safe to keep: the values of this machine's settings and whatever looks like a
    key or a token are taken out."""
    for value in known:
        text = text.replace(value, "[redacted]")
    for pattern in _SECRETS:
        text = pattern.sub(
            lambda m: f"{m.group(1)}{m.group(2)}[redacted]" if m.lastindex == 2 else "[redacted]", text
        )
    return text


def known_secrets(root: Path) -> tuple[str, ...]:
    """The values of the git-ignored settings files, to be removed from anything kept."""
    found: list[str] = []
    for name in (".env", "knowledge/ragflow/secrets.env"):
        path = root / name
        for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
            key, _, value = line.partition("=")
            value = value.strip().strip("\"'")
            if len(value) >= 8 and not key.startswith("#"):
                found.append(value)
    return tuple(sorted(found, key=len, reverse=True))


# --- running a source ---------------------------------------------------------------------------------------


@dataclass
class Ran:
    """What one source left behind."""

    source: str
    # None: it ran. Otherwise why it did not: status and reason
    skipped: tuple[Status, str] | None = None
    exit_code: int | None = None
    started: str = ""
    seconds: float = 0.0
    log: str = ""  # file name in the evidence folder
    # Lines a command printed as `ok  <what>`, `FAIL  <what>`, `skip  <what>`
    lines: list[tuple[str, str]] = field(default_factory=list)
    # pytest: (file, test with its parameters) -> passed, failed, error, skipped
    tests: dict[tuple[str, str], str] = field(default_factory=dict)
    timed_out: bool = False


_LINE = re.compile(r"^(ok|FAIL|skip)\s{2,}(.+?)\s*$")


def command_of(name: str, source: Source, junit: Path) -> list[str]:
    if name == "unit":
        return ["uv", "run", "pytest", "tests/unit", "-q", f"--junitxml={junit}", *source.arguments]
    if name == "integration":
        # tasks.py test stops the running service for the duration: it would answer the tests' runs itself
        return [
            "uv",
            "run",
            "tasks.py",
            "test",
            "tests/integration",
            f"--junitxml={junit}",
            *source.arguments,
        ]
    return ["uv", "run", "tasks.py", name, *source.arguments]


def read_junit(path: Path) -> dict[tuple[str, str], str]:
    found: dict[tuple[str, str], str] = {}
    if not path.exists():
        return found
    for case in ET.parse(path).getroot().iter("testcase"):  # noqa: S314
        file = (case.get("classname") or "").replace(".", "/") + ".py"
        outcome = next(
            (child.tag for child in case if child.tag in ("failure", "error", "skipped")), "passed"
        )
        found[file, case.get("name") or ""] = {"failure": "failed"}.get(outcome, outcome)
    return found


def run_source(name: str, source: Source, root: Path, out: Path, secrets: tuple[str, ...]) -> Ran:
    """Runs it, keeps its output (redacted) in the evidence folder, reads what it said."""
    for need in source.needs:
        if said := PREREQUISITES[need](root):
            return Ran(name, skipped=(Status.BLOCKED, said))
    junit = out / f"{name}.junit.xml"
    started = datetime.now(UTC)
    clock = time.monotonic()
    ran = Ran(name, started=started.isoformat(timespec="seconds"), log=f"{name}.log")
    try:
        done = subprocess.run(
            command_of(name, source, junit),
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=source.timeout,
        )
        text, ran.exit_code = (done.stdout or "") + (done.stderr or ""), done.returncode
    except subprocess.TimeoutExpired as late:
        raw = late.stdout or b""
        text = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw) + "\n[timed out]"
        ran.timed_out = True
    ran.seconds = round(time.monotonic() - clock, 1)
    text = redact(text, secrets)
    (out / ran.log).write_text(text, encoding="utf-8")
    ran.lines = [(m.group(1), m.group(2)) for line in text.splitlines() if (m := _LINE.match(line))]
    ran.tests = read_junit(junit)
    if junit.exists():  # pytest wrote it, with captured output: kept only as the logs are
        junit.write_text(redact(junit.read_text(encoding="utf-8"), secrets), encoding="utf-8")
    print(f"  ran {name}: exit {ran.exit_code}, {ran.seconds} s", file=sys.stderr, flush=True)
    return ran


# --- reading an evidence reference -------------------------------------------------------------------------


@dataclass(frozen=True)
class Check:
    """One evidence reference, answered."""

    reference: str
    status: Status
    detail: str
    log: str = ""


@dataclass
class Context:
    root: Path
    manifest: Manifest
    ran: dict[str, Ran]
    today: date
    # Case ids of the manifest's agent in its dataset, and those among them the mock model can play
    cases: list[str] = field(default_factory=list)
    mock_cases: list[str] = field(default_factory=list)


def _from_tests(ran: Ran, file: str, names: list[str], *, exact: bool) -> tuple[Status, str]:
    # A name with its parameters is that one case; a bare name is the test with every case of it
    seen = [
        outcome
        for (in_file, test), outcome in ran.tests.items()
        if in_file == file
        and any(test == n or (not exact and "[" not in n and test.startswith(n + "[")) for n in names)
    ]
    if not seen:
        return Status.NOT_TESTED, "no such test in this run's report"
    if exact and len(seen) < len(names):
        return Status.NOT_TESTED, f"{len(names) - len(seen)} of {len(names)} are not in this run's report"
    if bad := sum(o in ("failed", "error") for o in seen):
        return Status.FAIL, f"{bad} of {len(seen)} failed"
    if skipped := seen.count("skipped"):
        return Status.NOT_TESTED, f"{skipped} of {len(seen)} skipped"
    return Status.PASS, f"{len(seen)} passed"


def check(reference: str, context: Context) -> Check:
    kind, _, target = reference.partition(":")
    if kind == "probe":
        ok, detail = probes.run(target, context.root, context.manifest)
        return Check(reference, Status.PASS if ok else Status.FAIL, detail)
    if kind == "attest":
        said = context.manifest.attestations.get(target)
        if said is None:
            return Check(reference, Status.NOT_TESTED, "nobody has attested this in the manifest")
        if said.expires and said.expires < context.today:
            return Check(reference, Status.NOT_TESTED, f"the attestation of {said.by} expired {said.expires}")
        return Check(reference, Status.PASS, f"attested by {said.by} on {said.on}: {said.reference}")

    source = source_of(reference)
    ran = context.ran.get(source)
    if ran is None:
        return Check(reference, Status.NOT_TESTED, f"{source} is outside this profile")
    if ran.skipped:
        return Check(reference, ran.skipped[0], f"{source}: {ran.skipped[1]}")
    if ran.timed_out:
        return Check(reference, Status.FAIL, f"{source} did not finish in time", ran.log)

    if kind == "pytest":
        file, _, test = target.partition("::")
        return Check(reference, *_from_tests(ran, file, [test], exact=False), ran.log)
    if kind == "golden" and target == "mock":
        if not context.mock_cases:
            return Check(
                reference, Status.NOT_TESTED, "the dataset has no case of this agent the mock model can play"
            )
        status, detail = _from_tests(
            ran,
            "tests/integration/test_golden.py",
            [f"test_golden[{c}]" for c in context.mock_cases],
            exact=True,
        )
        return Check(reference, status, f"{detail} (of {len(context.mock_cases)} cases, mock model)", ran.log)
    if kind == "golden":
        printed = {what.split(":")[0]: mark for mark, what in ran.lines}
        mine = [printed.get(case) for case in context.cases]
        if not context.cases or None in mine:
            absent = sum(m is None for m in mine)
            return Check(
                reference,
                Status.NOT_TESTED,
                f"{absent} of {len(mine)} cases were not run on the real model",
                ran.log,
            )
        bad = mine.count("FAIL")
        return Check(
            reference,
            Status.FAIL if bad else Status.PASS,
            f"{len(mine) - bad} of {len(mine)} cases passed on the real model",
            ran.log,
        )

    # task: the whole command, or one line it printed
    _, _, words = target.partition("#")
    if not words:
        ok = ran.exit_code == 0
        return Check(reference, Status.PASS if ok else Status.FAIL, f"exit {ran.exit_code}", ran.log)
    hits = [(mark, what) for mark, what in ran.lines if words.lower() in what.lower()]
    if not hits:
        return Check(
            reference,
            Status.NOT_TESTED,
            f"{source} printed no line with {words!r} (exit {ran.exit_code})",
            ran.log,
        )
    if len({what for _, what in hits}) > 1:
        return Check(
            reference,
            Status.NOT_TESTED,
            f"{len(hits)} different lines of {source} hold {words!r}: the reference must name one",
            ran.log,
        )
    if any(mark == "FAIL" for mark, _ in hits):
        return Check(reference, Status.FAIL, next(what for mark, what in hits if mark == "FAIL"), ran.log)
    if any(mark == "skip" for mark, _ in hits):
        return Check(reference, Status.BLOCKED, next(what for mark, what in hits if mark == "skip"), ran.log)
    return Check(reference, Status.PASS, hits[0][1], ran.log)

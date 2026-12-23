"""What a run's results amount to: each control's status, the verdict of the run, the level reached.

Three rules carry the weight, and each has a test that fails without it:
  - a control whose evidence did not all run is never PASS;
  - a failed control of critical or high severity fails the run whatever else passed: nothing is averaged;
  - a waiver is shown as WAIVED, never as PASS, is refused for a critical control and ends on its date.
"""

from dataclasses import dataclass, field
from datetime import date

from agent_platform.certification.catalogue import (
    LEVELS,
    Control,
    Environment,
    Manifest,
    Status,
)
from agent_platform.certification.runners import Check

# What a local run may claim at most. Levels 4 and 5 need a deployment
LOCAL_CEILING = 3
# The highest level a run in each environment can say was reached
CEILING = {
    Environment.LOCAL: LOCAL_CEILING,
    Environment.VPS: 4,
    Environment.CLOUD: 4,
    Environment.PRODUCTION: max(LEVELS),
}
LOCAL_NOTICE = "LOCAL VERIFIED — CLOUD / PRODUCTION CERTIFICATION PENDING"
# What a local run says when it did not reach level 3: "verified" would be untrue beside a failure
LOCAL_UNVERIFIED = "NOT LOCALLY VERIFIED — CLOUD / PRODUCTION CERTIFICATION PENDING"


@dataclass
class Result:
    control: Control
    status: Status
    reason: str
    checks: list[Check] = field(default_factory=list)
    # What it was before a waiver, when there is one
    waived_from: Status | None = None
    waiver: str = ""
    # Selected by the profile: its evidence was meant to run in this run
    selected: bool = True


def decide(control: Control, checks: list[Check]) -> tuple[Status, str]:
    """A control's status from its answered evidence."""
    if control.not_applicable:
        return Status.NOT_APPLICABLE, control.not_applicable
    if control.implemented == "no":
        return Status.FAIL, f"not implemented: {control.gap}"
    if not checks:
        what = "a deployment procedure only" if control.procedure else "no evidence is defined"
        return Status.NOT_TESTED, f"{what}: nothing was run"
    for status in (Status.FAIL, Status.BLOCKED, Status.NOT_TESTED):
        if hit := [c for c in checks if c.status == status]:
            return status, f"{hit[0].reference}: {hit[0].detail}"
    if control.implemented == "partial":
        return (
            Status.FAIL,
            f"what exists passed its {len(checks)} checks, but the requirement is only partly met: "
            f"{control.gap}",
        )
    # What the evidence does not cover is said beside the pass, never left for the catalogue alone
    limit = f". Known limit: {control.gap}" if control.gap else ""
    return Status.PASS, f"{len(checks)} of {len(checks)} evidence references passed{limit}"


def waive(results: list[Result], manifest: Manifest, today: date) -> list[str]:
    """Applies the manifest's waivers. Returns what was refused, to be shown."""
    refused = []
    by_id = {result.control.id: result for result in results}
    for waiver in manifest.waivers:
        result = by_id.get(waiver.control)
        if result is None:
            refused.append(f"{waiver.control}: no such control in this run")
        elif result.control.severity == "critical":
            refused.append(f"{waiver.control}: a critical control cannot be waived")
        elif waiver.expires < today:
            refused.append(f"{waiver.control}: the waiver expired {waiver.expires}")
        elif result.status != Status.FAIL:
            # a waiver accepts a failure that was seen; what did not run has nothing to accept
            if result.status in (Status.BLOCKED, Status.NOT_TESTED):
                refused.append(f"{waiver.control}: it is {result.status}, and only a failure can be waived")
        else:
            result.waived_from, result.status = result.status, Status.WAIVED
            result.waiver = (
                f"{waiver.reason} Risk: {waiver.risk} "
                f"Approved by {waiver.approved_by} until {waiver.expires}."
            )
    return refused


@dataclass(frozen=True)
class Verdict:
    # Of the controls this profile selected
    status: Status
    blockers: list[str]
    # The highest level whose controls, and those of every level below, are all proven
    level: int
    level_name: str
    # Why the next level was not reached
    next_level: list[str]
    notice: str

    @property
    def exit_code(self) -> int:
        """For CI: 0 passed, 1 a mandatory control failed, 2 a mandatory control could not be proven."""
        return {Status.PASS: 0, Status.WAIVED: 0, Status.FAIL: 1}.get(self.status, 2)


_OPEN = (Status.FAIL, Status.BLOCKED, Status.NOT_TESTED)


def verdict(results: list[Result], environment: Environment) -> Verdict:
    mandatory = [r for r in results if r.control.blocking]
    chosen = [r for r in mandatory if r.selected]
    status = Status.PASS
    # the last that applies wins. A run that needed a waiver says WAIVED, never PASS
    for worse in (Status.WAIVED, Status.NOT_TESTED, Status.BLOCKED, Status.FAIL):
        if any(r.status == worse for r in chosen):
            status = worse
    if not chosen:
        status = Status.NOT_TESTED
    blockers = [
        f"{r.control.id} {r.control.name}: {r.status} ({r.reason})" for r in chosen if r.status in _OPEN
    ]

    ceiling = CEILING[environment]
    level, missing = 0, []
    for candidate in sorted(LEVELS):
        missing = [
            f"{r.control.id} {r.control.name}: {r.status}"
            for r in mandatory
            # over the whole catalogue, whatever this profile ran; a waived control holds a level back
            if r.control.level == candidate and r.status in (*_OPEN, Status.WAIVED)
        ]
        if not missing and not any(
            r.control.level == candidate and r.selected and r.status == Status.PASS for r in mandatory
        ):
            missing = [f"no mandatory control of level {candidate} was proven in this run"]
        if candidate > ceiling:
            missing = [f"level {candidate} cannot be reached from a {environment} run"]
        if missing:
            break
        level = candidate
    return Verdict(
        status=status,
        blockers=blockers,
        level=level,
        level_name=LEVELS.get(level, "Not certified"),
        next_level=missing if level < max(LEVELS) else [],
        notice=(
            ""
            if environment != Environment.LOCAL
            else LOCAL_NOTICE
            if level >= LOCAL_CEILING and status in (Status.PASS, Status.WAIVED)
            else LOCAL_UNVERIFIED
        ),
    )

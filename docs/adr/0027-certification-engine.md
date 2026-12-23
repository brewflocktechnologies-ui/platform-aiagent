# ADR-0027: Certification is a catalogue of controls that cite evidence, run by one command

Status: Accepted (PRODUCTOPS-53).

## Context

The service has unit and integration suites, a golden dataset with a regression gate, and a dozen live checks in `tasks.py`. Nothing said which requirement each of them proves, which requirements nothing proves, or what may be claimed for a release or for one agent. PRODUCTOPS-53 asks for a certification framework: gates, controls, profiles, evidence, reports, an exit code for CI, and a lifecycle per agent.

## Decision

1. **A control cites evidence; it checks nothing itself.** `certification/controls.yaml` holds the requirements. Each names tests, printed lines of `tasks.py` commands, probes or attestations. No check is written twice, and a control with nothing to cite is visibly unproven.
2. **Pass needs proof from this run.** Every cited reference must have run and passed. Not run is `NOT_TESTED`; a missing prerequisite is `BLOCKED`; a capability the assessment found absent fails without running anything, and a partial one fails even when what exists passes.
3. **No score.** Critical and high controls decide; one failure fails the run. Waivers are in the manifest, dated, shown as `WAIVED`, and refused for critical controls.
4. **Levels 1 to 5, and a local run stops at 3.** Controls that only a server can prove are in the catalogue with a procedure and stay `NOT_TESTED` until a profile runs there.
5. **Two scopes.** The platform is certified once; each agent proves 18 controls of its own on top, from its manifest.
6. **A person records a result.** `--record` writes the accepted status and a fingerprint of the certified parts into the repository; a changed part makes `certify-status` report `EXPIRED` with the gates to prove again.
7. **No new dependency, no new service, no schema.** Python, pydantic and PyYAML, which the service already has. Evidence is files under `artifacts/` (git-ignored).

## Consequences

- The first honest verdict of the platform is `FAIL`: the catalogue records the capabilities that are missing (kill switch, maximum run duration, and others). CI therefore gates on regressions against the recorded run, not on the verdict.
- The catalogue is as right as its `implemented` field and as strong as the tests it names. Both need review when the code changes; the `certification` part re-opens gate 12.
- Adding a requirement is a YAML entry and, where needed, a test. `test_every_evidence_reference_resolves` keeps references from rotting.

## Alternatives

- **A checklist document.** Rejected: it cannot fail a build and drifts from the code.
- **Checks written inside the engine.** Rejected: a second copy of what the suites already assert.
- **A weighted score with a pass mark.** Rejected: a critical failure could be outvoted.

# Certification framework design

What decides whether the platform, or one agent on it, may be called ready. Code: `src/agent_platform/certification/`. Data: `certification/`. Command: `uv run tasks.py certify`. Decision record: ADR-0027.

## The idea in one paragraph

A **control** is one requirement. It does not check anything itself: it names its **evidence**, which is a test, a line a live check prints, a probe of the repository, or a person's attestation. A **profile** says which evidence sources run. The engine runs each source once, reads the results, and gives every control a status. A control passes only when every piece of evidence it names ran in this run and passed. What did not run is `NOT_TESTED`, never `PASS`.

## Parts

| Part | File | What it does |
|---|---|---|
| Control registry | `certification/controls.yaml`, model in `catalogue.py` | 300 controls in 12 gates: id, severity, scope, environments, level, whether built, evidence, gap, remediation |
| Profiles | `certification/profiles.yaml` | Sources (what can be run, what each needs, whether it costs money), profiles (which sources), parts (which files re-open which gates) |
| Manifests | `certification/platform.yaml`, `certification/agents/<id>.yaml` | What is being certified: purpose, owners, tools, data, attestations, waivers, suspension |
| Runner adapters | `runners.py` | Runs a source, checks prerequisites, parses JUnit XML and `ok` / `FAIL` / `skip` lines, redacts secrets from the log |
| Probes | `probes.py` | Small checks of the repository and manifests (lockfile, pinned images, manifest agrees with the agent definition, ...) |
| Policy engine | `policy.py` | Status of a control, waivers, verdict, level, exit code |
| Lifecycle | `lifecycle.py` | State, fingerprint of what was certified, what changed since |
| Orchestrator | `engine.py` | One run: select, run, decide, write evidence and reports |
| Reports | `report.py` | Markdown and HTML, built from `result.json` only |

## Evidence references

| Reference | Meaning | Passes when |
|---|---|---|
| `pytest:<file>::<test>` | A test of the unit or integration suite | Every case of that test passed in this run's JUnit report |
| `task:<command>` | A `tasks.py` command | It exited 0 |
| `task:<command>#<words>` | One line that command prints | Exactly one line contains the words, and it was printed with `ok`. Two different lines: `NOT_TESTED` |
| `probe:<name>` | A probe in `probes.py` | The probe returned true |
| `attest:<key>` | A person's attestation in the manifest | Present, with who, when and a reference, and not expired |
| `golden:mock` / `golden:live` | The agent's golden cases on the mock or the real model | All of its cases ran and passed; one missing case is `NOT_TESTED` |

`tests/unit/test_certification.py::test_every_evidence_reference_resolves` fails when a reference names a test, command, printed line or probe that does not exist.

## Status of a control

| Status | When |
|---|---|
| `PASS` | Built (`implemented: yes`), and every evidence reference ran and passed. When the control records a known limit of its evidence, the limit is printed beside the pass |
| `FAIL` | Evidence failed; or `implemented: no` (nothing is run); or `implemented: partial` (fails even when what exists passes) |
| `BLOCKED` | A prerequisite of the source is missing (container not running, key not set), or the command skipped the step |
| `NOT_TESTED` | The evidence is not part of this profile, did not appear in the results, or no evidence is defined |
| `NOT_APPLICABLE` | The control says why it does not apply |
| `WAIVED` | A waiver in the manifest covers a non-critical control that **failed** in this run; shown with reason, risk, approver and expiry. What did not run cannot be waived |

## Verdict

- Only **critical** and **high** controls decide. Medium and low are reported.
- A profile decides the controls that can be verified in its environment (what a laptop can verify, a server can too), whose evidence it runs, and (for a local profile) whose level is 1 to 3. Everything else is listed as `NOT_TESTED` and does not decide this run.
- One failing mandatory control makes the run `FAIL`. No score exists, so nothing can outvote it.
- A critical control cannot be waived. A waiver never shows as `PASS`: a run that needed one has the verdict `WAIVED`, and a waived control does not count towards a level. An expired waiver is refused.
- Exit code: 0 `PASS` or `WAIVED`, 1 `FAIL`, 2 `BLOCKED` or `NOT_TESTED`. `--regressions` (for CI) exits 1 when a control that passed in the recorded run no longer passes, 2 when nothing is recorded or nothing could be compared, 0 otherwise.

## Levels

| Level | Name | Reached when |
|---|---|---|
| 1 | Development Ready | All mandatory level 1 controls pass (static checks, unit tests, manifests) |
| 2 | Local Functional | And level 2: integration suite, live checks, real model and knowledge base |
| 3 | Local Verified | And level 3: five concurrent users, failover, load |
| 4 | Staging Verified | And level 4: controls only a deployed stage can prove. Not reachable from a local run |
| 5 | Production Certified | And level 5: production controls and the owners' attestations |

A level needs every level below it, over the whole catalogue, not only over the profile, and at least one mandatory control of the level proven in the run itself: a level is never reached by having nothing against it. A waived control holds its level back. A VPS or cloud run stops at level 4. A local run stops at level 3 and its result carries the line "LOCAL VERIFIED — CLOUD / PRODUCTION CERTIFICATION PENDING".

## Scopes

- **Platform** (`certify --profile <p>`): 282 controls. Certified once per release.
- **Agent** (`certify --profile <p> --agent <id>`): 18 controls proven again for each agent: purpose and owners, the manifest agrees with the definition, its golden cases on the mock and the real model, its tools and limits, its credentials, its behaviour under five users.

An agent's certification stands on the platform's: both reports are needed.

## Evidence kept

`artifacts/agent-certification/<subject>/<version>/<run-id>/` (git-ignored): one redacted log per source, the JUnit files, `measurements.json` when the five-user test ran, `result.json`, `report.md`, `report.html`. `certify --record` writes `certification/status/<subject>.json` (committed) and appends `history.jsonl`. It is refused when the profile does not run controls the recorded run passed: a narrower run must not replace a wider one.

## Limits of this design

- The level of a control and whether it is built were set by the assessment (six analysts, then merged by hand). A wrong `implemented: yes` with passing evidence would pass. The independent review sampled these; see `01-current-state-assessment.md`.
- Evidence is as strong as the test it names. A control cites a test by name, not by what it asserts. The independent review sampled 25 mandatory controls and found seven whose evidence was weaker than the name; those are now `partial` or renamed. The others were not sampled.
- A parametrised test cited with its case id (`[changes5-...]`) points at another case when the cases are reordered.
- The five-user test grades the name of the tool that ran and the answer, not the recorded arguments.
- Four mandatory local controls (G08-05, G10-21, G11-07, G11-21) are built but have no evidence yet and stay `NOT_TESTED`; so do 41 that only a server or a person can prove.
- Nothing has run a VPS, cloud or production profile.

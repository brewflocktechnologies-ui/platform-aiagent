# 07. VPS and cloud certification guide

How certification continues after a developer machine. **The stage server is planned and not built.** `compose.stage.yaml` and `docs/operations/DEPLOYMENT.md` have never been run on a server. Nothing has run a VPS, cloud or production profile: every control of a server is `NOT_TESTED` today.

## The wording rule

A local result is always worded: **"LOCAL VERIFIED — CLOUD / PRODUCTION CERTIFICATION PENDING"**. A local run stops at level 3. Never write "production ready" or "certified" without that line.

## What each environment proves

| Gate | A local run proves | Only a VPS run proves | Only cloud or production proves |
|---|---|---|---|
| 01 Purpose and autonomy | Limits, definitions, manifests | Nothing extra in the catalogue | Nothing extra |
| 02 LangGraph architecture | Graph, recovery, interrupts | Nothing extra | Nothing extra |
| 03 Quality and evaluation | Golden cases, gate, judge scores | Nothing extra | Nothing extra |
| 04 Tools and integrations | Timeouts, retries, approvals | Nothing extra | Nothing extra |
| 05 Memory and persistence | Scoping, erasure | Backup and restore | Same on managed storage |
| 06 Security and safety | Filters, fences, budgets | Ingress, TLS, DNS, secrets, segmentation, firewall, WAF, egress, penetration test | Workload identities (IAM), KMS encryption |
| 07 Identity and tenancy | Row-level security, token checks | Nothing extra | Nothing extra |
| 08 Reliability and recovery | Kill and recover on one host | HA, replication, point-in-time recovery, cross-host, disaster recovery | Same at the provider |
| 09 Scalability | Baselines on one machine, five users | Scaling, soak, stress, quota | Autoscaling |
| 10 Observability | Events, logs, traces, metrics | Alerts fire and arrive | Same with cloud monitoring |
| 11 Deployment and release | Static checks, CI | Image scan, reproducible build, canary, rollback, rolling, segregation, audit history, secret manager | Same |
| 12 Governance | Owners, attestations, engine rules | Stage verification of an agent, drift, risk acceptance | Production approval |

## Profiles

From `certification/profiles.yaml`. All three run the sources `probe` and `attest` only.

| Profile | Environment | Use |
|---|---|---|
| `vps-preproduction` | VPS | A deployed stage |
| `cloud-preproduction` | CLOUD | Production-like cloud infrastructure |
| `production-enterprise` | PRODUCTION | Final review: owners' attestations and every level below |

## How to run

On the server checkout of this repository, with `uv` installed and the commit that is deployed:

```powershell
uv run tasks.py certify --profile vps-preproduction
```

```powershell
uv run tasks.py certify --profile vps-preproduction --agent billing
```

Reports go to `artifacts/agent-certification/<subject>/<version>/<run-id>/`. Read "Limits today" before using `--record` on these runs.

## Limits today

Read from `src/agent_platform/certification/` (`catalogue.py`, `engine.py`, `policy.py`). Fix these before a stage certification is attempted.

1. **A control with no evidence can never pass.** It reports `NOT_TESTED` ("a deployment procedure only"). Of the controls below, only G12-23 names evidence. Carrying out a procedure does not change a result until the control gets `evidence: [attest:<key>]` in `controls.yaml`, or a test or task.
2. **A server run decides the controls that apply to its environment.** A control that only a local run can verify does not hold a server's level back (`policy.CEILING`: local 3, VPS and cloud 4, production 5). Controls that apply everywhere are run again on the server, so the profile must run their sources there.
3. **`--record` replaces the recorded status of the subject.** One status is kept per subject, not one per environment: record a server run only when it is the certification that should stand.
4. No profile runs a live check against a server: `tasks.py smoke` and the other live checks use local addresses (`docs/operations/DEPLOYMENT.md`).

## Evidence to attach

A person's statement goes into the manifest (`certification/platform.yaml` or `certification/agents/<id>.yaml`):

```yaml
attestations:
  production-approval:
    by: <name of the person>
    on: <date>
    reference: <where the record is: ticket, report, log folder>
    expires: <date>
```

`by`, `on` and `reference` are required; `expires` is optional. An expired attestation reads `NOT_TESTED`. Never put a secret or personal data in a reference. Keys already named by controls: `production-approval`, `model-provider-governance`, `data-retention-policy`, `incident-runbooks`, `agent-retirement`.

Keep the raw output (scan reports, logs, timings) outside git and point `reference` at it. For each drill record the image tag, the date, who ran it and the result.

## Controls that no local run can verify

54 controls (52 platform, 2 agent). The procedure text is from `controls.yaml`. Where the catalogue points to this guide, the procedure is marked **(here)** and is a proposal that has not been carried out. All need a stage that does not exist yet.

### Gate 05

| Id | Name | Procedure |
|---|---|---|
| G05-11 | Backup and restore | **(here)** Back up the platform database with `platform-infra`'s `scripts/backup-postgres.sh`, restore to an empty server with roles, compare tables and row counts, resume one run |

### Gate 06

| Id | Name | Procedure |
|---|---|---|
| G06-08 | Public network ingress | Probe the public host, including `/api`, 8000 and 9091, from outside |
| G06-09 | TLS and certificate configuration | TLS scan, redirect check, renewal dry run on the real domain |
| G06-10 | DNS and reverse proxy | Resolve the names and stream an answer through Traefik and the BFF |
| G06-11 | Cloud IAM and workload identities (CLOUD only) | Enumerate identities and attempt an out-of-scope action with each |
| G06-12 | Production secret management | Serve secrets from a secret store; rotate database, gateway and provider keys under load |
| G06-13 | KMS-backed encryption (CLOUD only) | Inspect volume, database and backup encryption; restore with the key revoked |
| G06-14 | Network segmentation | From each container try every other network port |
| G06-15 | Firewall and security groups | Scan externally and internally against the intended rules |
| G06-16 | WAF | Send an attack corpus through the WAF; confirm streams still flow |
| G06-17 | External API and callback security | Verify the outbound allowlist; attempt SSRF targets |
| G06-18 | End-to-end network security testing | Verify encryption between services; capture traffic |
| G06-19 | External security testing | Authorised third-party penetration test, injection and tenant isolation included |

### Gate 08

| Id | Name | Procedure |
|---|---|---|
| G08-16 | Backup restoration | **(here)** Restore the latest scheduled backup, not one made for the test; time it; follow with the checks of G05-11 |
| G08-17 | Rollback | **(here)** Deploy the next image, start runs, set the previous `AGENT_IMAGE`, record failed and recovered runs |
| G08-19 | Database HA | Kill the primary during load |
| G08-20 | Replication | Measure lag under load and promote the replica |
| G08-21 | Backup and point-in-time recovery | Restore base backup plus WAL to a chosen time on a new server, `litellm` included |
| G08-22 | Cross-host checkpoint recovery | Kill the executing host at each graph node |
| G08-23 | Multi-host resilience | Remove a host, then only its network |
| G08-24 | Infrastructure failover | Stop gateway, model gateway and identity provider redundancy members under load |
| G08-25 | Disaster recovery | Rebuild at a second site from backups and repositories only |
| G08-26 | RTO/RPO verification | Agree targets, run the drill, compare. No target exists today |
| G08-27 | Operational incident response | Game day for database, provider and gateway outage |

### Gate 09

| Id | Name | Procedure |
|---|---|---|
| G09-21 | Autoscaling design | **(here)** Write down what scales, on which signal and within which connection limit; review it against G09-29 |
| G09-24 | Horizontal API scaling | Same load with 1, 2 and 4 instances; reconnect streams across them |
| G09-25 | Horizontal worker scaling | Queue many runs and add an instance while draining |
| G09-26 | Multiple process/host execution | Kill-the-executor scenario across two hosts |
| G09-27 | Distributed coordination | Stall an instance past its lease, then resume it |
| G09-28 | Shared persistent state | Start a run on A, approve on B, read on C |
| G09-29 | Autoscaling (CLOUD only) | Step load up and down with scaling on queue wait |
| G09-30 | Capacity planning | Step load to saturation on a production-sized stage with real quota |
| G09-31 | Noisy-neighbor testing | Hold tenant A at its cap; measure tenant B |
| G09-32 | Distributed rate limiting | Burst one tenant across instances and conversations |
| G09-33 | Multi-instance race testing | Concurrent posts, decisions and cancels at several instances |
| G09-34 | Real production-like queue backpressure | Arrival above service rate for 30 minutes on the real model |
| G09-35 | Long-duration soak tests | 24 to 72 h steady load with open streams |
| G09-36 | Production-scale load/stress/spike tests | Ramp, spike and stress to failure, then recover |
| G09-37 | Cloud provider quota validation | Read quotas and drive to the model quota |

### Gate 10

| Id | Name | Procedure |
|---|---|---|
| G10-27 | Cloud monitoring and alert validation | Induce each alert condition on the server; record that the alert arrived, with times |

### Gate 11

| Id | Name | Procedure |
|---|---|---|
| G11-04 | Image scanning | **(here)** `trivy image --severity HIGH,CRITICAL --ignore-unfixed` on every image the server runs, not only this one |
| G11-06 | Reproducible builds | **(here)** Build the same commit twice from a clean machine; compare package and layer lists |
| G11-13 | Canary deployment | **(here)** No canary mechanism exists (one `container_name`); build one, then route a share of traffic and roll back |
| G11-14 | Rollback | **(here)** `docs/operations/DEPLOYMENT.md`, "Roll back"; include a run waiting for approval |
| G11-15 | Environment segregation | **(here)** Show that stage and production share no database, key, realm or trace project |
| G11-16 | Release audit history | **(here)** For each deployment record image tag, commit, who, when and the evaluation result. Nothing records this today |
| G11-19 | Server secrets from a secret manager or KMS | **(here)** Show that no secret is read from a `.env` file on the server |
| G11-24 | Rolling deployments | Replace instances one by one under load on one schema |
| G11-25 | Zero/minimal downtime deployment validation | Probe readiness and streams every second during a release |

### Gate 12

| Id | Name | Procedure |
|---|---|---|
| G12-03 | Applicable compliance obligations (level 5) | **(here)** A named person lists the obligations and how each is met |
| G12-06 | Model/prompt drift evaluation | **(here)** Run `eval-live` on a schedule against the deployed models; compare with the baseline. It has no server mode yet |
| G12-08 | Risk acceptance (level 5) | **(here)** A named owner signs the open risks and waivers with an end date |
| G12-22 | Agent: deployed and verified on a stage | Publish the agent on the stage, certify it with the stage profile, keep `result.json` and the version digest |
| G12-23 | Agent: production approval is documented (PRODUCTION) | No text in the catalogue. Evidence is `attest:production-approval` |

## Order of work

1. Build the stage server (open items in `docs/operations/DEPLOYMENT.md`).
2. Close the limits above, so that a stage result can be recorded.
3. Name the owners in the three manifests.
4. Run `vps-preproduction`, carry out the procedures, attach attestations, run again.
5. Cloud, then `production-enterprise`.

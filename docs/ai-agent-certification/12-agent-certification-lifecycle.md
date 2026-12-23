# Agent certification lifecycle

## Manifest

Every agent that is to be certified has `certification/agents/<id>.yaml`: what it is for, what it must not be used for, its owners, its definition file, provider, tools and their scopes, data it reads, its evaluation dataset and minimum number of cases, provisional performance targets, attestations, waivers, and `suspended`. Probes compare the manifest with the definition (`manifest-matches-definition`): a tool the definition grants and the manifest does not name fails the control.

Owners are empty in the three manifests today. Nobody has been named, and a name was not invented: the owner controls (G12-20, G12-21) fail until a person fills them in.

## States

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> VALIDATING: a run reached level 1 or 2, recorded
    VALIDATING --> CERTIFIED_LOCAL: level 3 recorded
    CERTIFIED_LOCAL --> STAGING_VERIFIED: level 4 recorded (VPS profile)
    STAGING_VERIFIED --> PRODUCTION_CERTIFIED: level 5 recorded
    CERTIFIED_LOCAL --> EXPIRED: a certified part changed
    STAGING_VERIFIED --> EXPIRED: a certified part changed
    PRODUCTION_CERTIFIED --> EXPIRED: a certified part changed
    EXPIRED --> VALIDATING: certified again
    DRAFT --> SUSPENDED: manifest says suspended
    CERTIFIED_LOCAL --> SUSPENDED: manifest says suspended
    PRODUCTION_CERTIFIED --> SUSPENDED: manifest says suspended
```

| State | Meaning | How it is entered |
|---|---|---|
| `DRAFT` | Nothing recorded, or the recorded run reached no level | Default |
| `VALIDATING` | Level 1 or 2 recorded | `certify --record` |
| `CERTIFIED_LOCAL` | Level 3 recorded | `certify --profile local-full --record` |
| `STAGING_VERIFIED` | Level 4 recorded | A VPS profile, not run yet |
| `PRODUCTION_CERTIFIED` | Level 5 recorded | The production profile, not run yet |
| `EXPIRED` | A file of a certified part differs from the recorded fingerprint | Computed by `certify-status`, nothing is written |
| `SUSPENDED` | A person wrote a reason in `suspended:` of the manifest | Edit the manifest |

A run by itself changes no state. A person records it after reading the report.

## Re-certification on material change

`certify --record` stores a hash for each **part** (`certification/profiles.yaml`, `parts`), and for an agent its definition and its evaluation dataset. `certify-status` compares them with the working tree, names the parts that changed and the gates to prove again, and exits 1.

| Part changed | Gates to prove again |
|---|---|
| graph (graph, lifecycle, runs, checkpoints) | 02, 05, 08 |
| prompts | 03, 06 |
| models (models, prices, gateway config, router) | 03, 06, 08, 09 |
| tools (registry, MCP, validation) | 01, 04, 06 |
| knowledge (port, adapters, retrieval, ingest) | 03, 06, 07 |
| corpus | 03 |
| memory | 05, 06, 07 |
| guardrails | 03, 06 |
| identity (auth, tenant entry, routes) | 06, 07 |
| infrastructure (Dockerfile, compose, lockfile, settings) | 08, 09, 11 |
| certification (catalogue, profiles, engine) | 12 |
| evidence (`tasks.py`, the tests, the graders, the golden dataset, the shipped agent) | all |
| service (every other source file and the console) | 06, 07, 08, 10 |
| an agent's definition | 01, 03, 04, 06 |
| an agent's evaluation dataset | 03 |

The table is a guide to what to read first. The certification that replaces the expired one is a whole profile run; the engine has no partial run.

## Limits

- A change of the provider's model behind the same name, of the knowledge base's content in a real tenant, or of a server's configuration is not in the fingerprint. Only files of this repository are.
- Suspension is a record. It does not stop the agent: there is no kill switch (control G01-10).
- Expiry by date is not built; only waivers and attestations carry a date.

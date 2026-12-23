# Architecture decisions of the certification work

Decisions taken for PRODUCTOPS-53, with the reason and what was not chosen. The decision on the engine itself is ADR-0027 (`docs/adr/0027-certification-engine.md`). Earlier decisions this work relies on: ADR-0006 (runs), ADR-0012 (model router), ADR-0018 and ADR-0023 (evaluation and its gate), ADR-0020 (agents), ADR-0024 (tenant provider keys), ADR-0025 (knowledge providers).

| # | Decision | Reason | Not chosen |
|---|---|---|---|
| 1 | The engine is a package of the service (`agent_platform.certification`), run by `uv run tasks.py certify` | One toolchain, one lockfile, the same lint, type and import rules; it reads the agent definitions with the service's own models | A separate repository or tool: a second place to keep in step with the code |
| 2 | Controls cite evidence instead of holding checks | No assertion exists twice; an unproven requirement is visible | Checks inside the engine |
| 3 | Catalogue, profiles and manifests are YAML under `certification/` | Reviewed in a pull request like code; the catalogue page is generated from them | A database table: schema belongs to `platform-db`, and nothing needs a query |
| 4 | Missing capabilities are recorded as failing controls; they were not built in this work item | The work item asks for the framework and an honest assessment. Building a kill switch, a run time limit or document access control is a change to the runtime with its own design and tests | Building them here: the change would be unreviewable, and `eval-gate` would need a new baseline |
| 5 | No score; critical and high controls decide | A critical failure must not be outvoted | Weighted score |
| 6 | A local run is capped at level 3 and always says "LOCAL VERIFIED — CLOUD / PRODUCTION CERTIFICATION PENDING" | A laptop proves nothing about TLS, backups, a second node or a provider contract | One level scale without environments |
| 7 | Server and production controls are in the catalogue now, with a procedure, as `NOT_TESTED` | The work is visible and sized before a server exists | Adding them when the stage is built |
| 8 | Evidence is files under `artifacts/` (git-ignored); the accepted status is committed under `certification/status/` | Evidence is large and holds answers of test conversations; the status is small and is what CI compares with | Committing evidence |
| 9 | CI runs `certify --profile local-static --regressions` | The verdict is FAIL until the recorded gaps are closed; a gate that is always red is ignored. What passed must keep passing | Gating CI on the verdict; or not gating at all |
| 10 | The five-user test uses the Keycloak test users `agent01` to `agent05`, two throwaway tenants, the real model and RAGFlow, and the golden dataset's graders | Real identities, real tenant entry, real provider; graders that already gate | A load tool with synthetic tokens: it would bypass tenant entry |
| 11 | The five-user test is paced (`--pace 60`) in the certification profile, and the unpaced result is a failing control | The configured provider account is a free-tier key of 15 calls a minute per model. Pacing measures the platform; the control (G09-42) records that the account does not carry five people | Hiding the limit by pacing without a control; or failing every five-user control for a reason outside the platform |
| 12 | Owners in the manifests are left empty | No owner was named by anyone. An invented name would pass a governance control falsely | Placeholder names |
| 13 | Performance targets in the manifests are marked PROVISIONAL and decide nothing | No SLO exists for this product yet | Invented thresholds |
| 14 | Six analyst agents assessed the code by area; one independent reviewer checked the result | Wide reading in parallel; a reader who did not write the catalogue | One pass by the author |

## Open decisions for the owners

- Who owns each agent (agent, business, technical, data owner).
- The SLOs that turn the provisional targets into pass criteria.
- A paid provider account, and whether a second provider joins the chain.
- Which missing capability is built first. Proposed order: kill switch and maximum run duration (G01-10, G01-07), masking of secrets in earlier turns, platform-wide spending ceiling, the provider's retry delay (G08-29).

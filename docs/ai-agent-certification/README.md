# AI agent certification

What must be true before the platform, or one agent on it, is called ready, and what is true today. Work item PRODUCTOPS-53. Decision record: `docs/adr/0027-certification-engine.md`.

Start with `01` for the result, `06` to run it yourself.

| File | What it is |
|---|---|
| `01-current-state-assessment.md` | The result of the certification runs of 2026-12-22, what works, what the run cannot say, and the independent review |
| `02-architecture-gap-analysis.md` | The gaps, gate by gate, with control ids and remediation |
| `03-target-architecture.md` | What closes the gaps (target, not built) |
| `04-certification-framework-design.md` | How the engine decides: controls, evidence, statuses, verdict, levels |
| `05-certification-control-catalogue.md` | All 300 controls, generated from `certification/controls.yaml` |
| `06-local-certification-guide.md` | Running a certification on a developer machine; the five-user test |
| `07-vps-cloud-certification-guide.md` | What only a server or production can prove, and how |
| `08-security-threat-model.md` | Security assessment (gates 06 and 07) |
| `09-llm-byok-architecture.md` | Model abstraction and tenant provider keys |
| `10-modular-rag-architecture.md` | The knowledge port and its adapters |
| `11-performance-and-scalability.md` | Performance assessment and the measured five-user runs |
| `12-agent-certification-lifecycle.md` | Manifest, states, re-certification on change |
| `13-operational-runbooks.md` | What an operator does today, with the commands that exist |
| `14-architecture-decisions.md` | Decisions of this work and what is left to the owners |
| `findings/` | The analysts' notes on the LangGraph runtime and on evaluation and release |

Documents `08` to `11`, `02`, `03`, `07`, `13` and `findings/` were written by analyst agents from the code; `02` and `13` say what they did not verify. The statuses in `01` and `05` come from the engine's runs.

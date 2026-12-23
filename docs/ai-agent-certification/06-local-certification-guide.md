# Local certification guide

How to run a certification on a developer machine. Design: `04-certification-framework-design.md`.

## Before

1. Platform stack up (`INFRA\platform-infra`): `docker compose up -d`, then `bash scripts/up-local.sh cache identity`.
2. `uv sync`, `uv run tasks.py doctor`, `uv run tasks.py up`.
3. For the profiles that use the real model and knowledge base: a provider key in `.env` (see `.env.example`) and `uv run tasks.py knowledge-up`.

A source whose prerequisite is missing is `BLOCKED`, not failed and not passed. The report names what was missing.

## Profiles

```powershell
uv run tasks.py certify --list
```

| Profile | Needs | Time | Cost |
|---|---|---|---|
| `local-static` | Nothing running | about 1 minute | none |
| `local-functional` | Stack, service | about 10 minutes | none (mock model) |
| `local-ai-rag` | And the provider key, RAGFlow, Langfuse | about 20 minutes | a few cents |
| `local-5-user` | The same | about 15 minutes | a few cents |
| `local-full` | Everything | about 50 minutes | under a dollar |

`--no-paid` leaves out every source that calls a paid model; its controls become `NOT_TESTED`.

## Run

```powershell
uv run tasks.py certify --profile local-static
```

```powershell
uv run tasks.py certify --profile local-full --agent billing
```

The last lines give the verdict, the counts, the first blockers and the evidence folder. Open `report.md` there. Exit code: 0 passed, 1 a mandatory control failed, 2 one could not be proven.

The integration source stops the running service while it runs (as `tasks.py test` does) and starts it again.

## The five-user test

```powershell
uv run tasks.py five-users --pace 60
```

Five Keycloak test users (`agent01` to `agent05`) in two throwaway tenants hold different kinds of conversation at the same time on the real model and knowledge base: knowledge questions, follow-ups, questions nothing answers, tools, attacks. Every answer is graded by the graders of the golden dataset. The second tenant's user also tries the first tenant's header and conversation. Figures come from the database (`agent.run`, `agent.run_event`, `agent.model_invocation`) and `docker stats`; nothing is estimated except the cost check before the start (`--budget`, default $0.50, the test does not start above it).

`--pace 60` makes the five send together once a minute. Without it each sends the next message five seconds after an answer; the provider account configured on this machine (free tier, 15 calls a minute per model) refuses that (controls G09-42, G08-29).

The figures are a baseline of this machine with five people. They are not a capacity or a production figure.

## Keep a result

```powershell
uv run tasks.py certify --profile local-full --record
```

Only after reading the report. It writes `certification/status/<subject>.json`, which is committed and is what CI's `--regressions` compares with.

```powershell
uv run tasks.py certify-status
```

shows what each subject is certified as and which parts changed since.

## Change the catalogue

Edit `certification/controls.yaml`, then:

```powershell
uv run tasks.py certify-catalogue
```

rewrites `05-certification-control-catalogue.md`. `uv run pytest tests/unit/test_certification.py` checks that every evidence reference resolves.

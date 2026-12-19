# platform-aiagent

The AI agent service of the support platform. It runs inside the platform stack: the database, gateway, sign-in and metrics are the platform's, not this repository's.

**State:** Phase 1 of six. A running, tested foundation (API, sign-in checks, tenant isolation, console shell); the agent itself is not built yet. See [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md).

## Start

1. Start the platform stack in `INFRA\platform-infra`: `docker compose up -d`, then `bash scripts/up-local.sh identity`.
2. The agent's schema is in `DB\platform-db`; the platform stack applies it on `up`.
3. Here: copy `.env.example` to `.env`, set `AGENT_DB_PASSWORD` to a new random value, then

```powershell
uv run tasks.py db-role
```

```powershell
uv run tasks.py up
```

```powershell
uv run tasks.py smoke
```

The console is at <http://agent.platform.localhost>. All commands: [CLAUDE.md](CLAUDE.md).

## Documents

| | |
|---|---|
| What is built and what is not | [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) |
| Requirements | [docs/prd/IMPROVED_PRD.md](docs/prd/IMPROVED_PRD.md) |
| Design | [docs/architecture/](docs/architecture/), [docs/adr/](docs/adr/README.md) |
| Threats and their tests | [docs/security/THREAT_MODEL.md](docs/security/THREAT_MODEL.md) |
| Tests | [docs/testing/TEST_STRATEGY.md](docs/testing/TEST_STRATEGY.md), [docs/testing/TEST_REPORT.md](docs/testing/TEST_REPORT.md) |
| Plan | [docs/IMPLEMENTATION_ROADMAP.md](docs/IMPLEMENTATION_ROADMAP.md) |

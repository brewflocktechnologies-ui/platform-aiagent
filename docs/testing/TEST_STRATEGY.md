# Test strategy

Status: Phase 1. Grows with each phase; the layers and rules below do not change.

## Rules

1. A result is recorded only from a command that was run. `TEST_REPORT.md` holds the command, the date and the output summary; anything not run is listed there as not run.
2. No test is weakened, skipped or deleted to pass a gate. A skip is visible (`-rs`) and counted as not run.
3. Security and tenancy claims are tested against the real thing: the real schema from `platform-db`, the real login `agent_app`, real row-level security. No in-memory database, no mocked SQL.
4. The model is never live in a gating test. From Phase 2 the gating suite uses the mock model; live runs are separate and reported separately.
5. Every threat in `docs/security/THREAT_MODEL.md` names its test; the test names the threat (`T1` … in the docstring or the test name).

## Layers

| Layer | What it covers | Needs | Where | Gate |
|---|---|---|---|---|
| Static | Format, lint incl. security rules (Ruff `S`), types (mypy strict), import rules, dependency advisories, Compose validity | Nothing | `uv run tasks.py check` | Every phase |
| Unit | Everything decided before the database: token verification, settings, error shape, request ids, headers | Nothing (keys generated in the test process) | `tests/unit` | Every phase |
| Integration | Tenancy, membership, repositories, later the ledger and run lifecycle, against the platform stack's PostgreSQL as `agent_app` | Platform stack up, `platform-db` migrations applied | `tests/integration`, marker `integration` | Every phase |
| Schema | Isolation and privileges of schema `agent`, in SQL | Same database, as administrator | `platform-db/db/tests/agent_rls.sql` (owned by `platform-db`, run in its CI) | Every schema change |
| Smoke | The built container behind the gateway, a real Keycloak token | Service up, Keycloak up | `uv run tasks.py smoke` | Every phase |
| Evaluation | Golden dataset with deterministic graders (ADR-0018) | Mock model | From Phase 2 | From Phase 2 |
| End to end | The console in a browser (Playwright) | Full flow incl. BFF | From Phase 2, complete in Phase 6 | Phase 6 |
| Load, failure injection | k6 with the mock model; dependency outages | Service up | Phase 5 | Phase 5 |

## How the integration tests get their data

The service has no right to create tenants, users or memberships: those belong to `platform-core`. The tests create two fixture tenants through an administrator `psql` command (`TEST_ADMIN_PSQL`, by default `docker exec` into the local database container, so no administrator password is stored in this repository), run the service as `agent_app`, and remove the fixtures afterwards. Fixture ids are fixed (`…aaaaaaaa000N`) so a crashed run is cleaned by the next one.

Tokens in tests are signed by a key generated in the test process; the verifier is given that key in place of the realm's key set. The real key set is exercised by the smoke check.

On Windows the tests run the API on a selector event loop, because psycopg's async mode cannot use the default one. The service itself only runs in a Linux container.

## Not covered yet

- Key rotation against a live realm (an unknown `kid` causing one refetch) is PyJWT behaviour, not tested here.
- The console's sign-in: it needs the BFF route for this host, which does not exist yet.
- CI has not run: the repository has no remote. The workflow is written and unverified.

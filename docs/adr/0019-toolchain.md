# ADR-0019: Toolchain

Status: Accepted

| Concern | Choice | Reason (findings 05, 04) |
|---|---|---|
| Python | 3.14 | In bugfix support; LangGraph tests it in CI. Fall back to 3.13 if a pinned dependency fails on 3.14 |
| Packaging | uv with committed lockfile; multi-stage image, non-root | Official uv Docker guidance |
| Lint and format | Ruff, including its security rules | Replaces standalone Bandit |
| Types | mypy, strict on our package | Pyright has had no release since September 2026 |
| Tests | pytest, pytest-asyncio, testcontainers for PostgreSQL, Playwright for the console | Real database, because tenancy is enforced there |
| Module rules | import-linter | ADR-0003 |
| Dependency and image audit | pip-audit on the lockfile; Trivy on the image | |
| Web | FastAPI (0.135 or later, built-in SSE), uvicorn, Pydantic v2, pydantic-settings | No `sse-starlette` |
| HTTP client | httpx | |
| Retries | tenacity, on idempotent calls only | Maintained |
| Circuit breaker | purgatory | Maintained; its asyncio support is confirmed at pin time, with `pybreaker` as the alternative. `aiobreaker` is dead |
| Rate limit | Traefik middleware for coarse limits; a PostgreSQL window counter for per-tenant and per-user limits | `slowapi` is barely maintained and in-memory by default |
| Tokens | PyJWT | `python-jose` is stale |
| Load test | k6 with `xk6-sse`, against the mock model | Locust if the extension distorts results |
| Image | Built in CI, tagged with the commit hash, pushed to the platform's GitHub container registry; base and uv images pinned by digest; deployed by tag, rolled back by the previous tag | Findings 05 |
| Secrets on a server | Files mounted as Compose secrets, readable by root only; `.env` holds only non-secret settings there | Findings 04 |
| Container logs | Docker `local` log driver or size limits per service | Findings 05 |
| Tasks | One `tasks.py` run with `uv run`, plus a Makefile that calls it | Works in Windows PowerShell 5.1 and on Linux with nothing extra installed. Findings 05 advised against Make as the implementation; here it only forwards, because the brief names `make` commands |
| Injection detector, PII engine | None in v1. Pattern-based redaction of secrets and common identifiers, reusing the rules proven in `AI\standalone-agent` | LLM Guard is archived; detectors are a signal, not a control |

Every version is pinned in the lockfile at Phase 1 and recorded in the status file. The exact pins for `langgraph`, `langgraph-checkpoint-postgres`, `langchain-core`, `langchain-anthropic`, `langfuse` and `mcp` are re-read from the package index on the day, because several released within the week of this review.

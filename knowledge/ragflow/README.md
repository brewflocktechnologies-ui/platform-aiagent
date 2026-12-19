# RAGFlow, the knowledge appliance (ADR-0008)

| | |
|---|---|
| Version | `v1.1.0` (7 Dec 2026), image pinned by digest in `compose.override.yaml` |
| `upstream/` | The vendor's `docker/` files at that tag, **unchanged** (Apache-2.0, github.com/infiniflow/ragflow). Do not edit: an upgrade replaces them |
| `compose.override.yaml` | Everything we change |
| `secrets.env` | Git-ignored; written once by `uv run tasks.py knowledge-up` |

Start and stop: `uv run tasks.py knowledge-up`, `uv run tasks.py knowledge-down`. It is its own Compose
project (`platform-aiagent-ragflow`); the agent runs without it and says so when knowledge is away.

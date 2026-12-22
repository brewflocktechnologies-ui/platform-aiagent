"""What Prometheus scrapes: a few counters and a gauge, on their own port.

The port is never published and never routed by the gateway (`/metrics` on the console's host would be
public): Prometheus reaches it over the platform's monitoring network, as it reaches platform-core's.
Unset, which is how tests and a developer's machine run, nothing is served and the counters only count.

One counter per question the runbook asks. Figures a scrape cannot miss belong in the ledger or the audit
log, not here: a counter is reset by a restart and says nothing about a tenant.
"""

import threading
from decimal import Decimal
from typing import Any

from prometheus_client import Counter, Gauge, Histogram, generate_latest, start_http_server

from agent_platform.observability.logging import log

# `agent` is "shipped" or "own", never an agent's name: tenants make agents, and a label value per agent
# of every tenant would never stop growing. Which agent is on the run's trace and in the run list
RUNS = Counter("agent_runs_total", "Runs that ended, by how they ended", ["outcome", "agent"])
RUN_SECONDS = Histogram(
    "agent_run_executing_seconds",
    "Time a run spent executing, waiting for approvals left out",
    ["outcome"],
    buckets=(0.5, 1, 2, 5, 10, 20, 40, 80, 160),
)
ATTEMPT_SECONDS = Histogram(
    "agent_model_attempt_seconds",
    "How long a model attempt took, by model and outcome",
    ["model", "status"],
    buckets=(0.25, 0.5, 1, 2, 4, 8, 15, 30, 60),
)
REQUEST_SECONDS = Histogram(
    "agent_http_request_seconds",
    "How long an API request took, by route as it is declared (never a path with ids in it)",
    ["method", "route", "status"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
EXECUTING = Gauge("agent_runs_executing", "Runs this instance is executing right now")
ATTEMPTS = Counter("agent_model_attempts_total", "Model attempts, by model and outcome", ["model", "status"])
COST = Counter("agent_model_cost_usd_total", "What model attempts were charged, in US dollars")
REFUSED = Counter("agent_budget_refused_total", "Answers a budget refused, by scope", ["scope"])
GUARDED = Counter(
    "agent_guardrail_total", "What an agent's own checks did, by check and action", ["check", "action"]
)
WORK_FAILED = Counter("agent_work_failed_total", "Due work that threw, by kind", ["kind"])

_server: Any = None
_thread: threading.Thread | None = None


def serve(port: int) -> int:
    """A daemon thread with the exposition endpoint; answers the port it listens on. Port 0: nothing."""
    global _server, _thread
    if not port or _server is not None:
        return 0
    _server, _thread = start_http_server(port)
    listening = int(_server.server_port)
    log.info("metrics", port=listening)
    return listening


def stop() -> None:
    global _server, _thread
    if _server is not None:
        _server.shutdown()
        _server.server_close()
        if _thread is not None:
            _thread.join(timeout=5)
        _server, _thread = None, None


def render() -> bytes:
    """The exposition a scrape would read. For tests; the server renders it itself."""
    return generate_latest()


def attempt(model: str, status: str, cost: Decimal, seconds: float | None = None) -> None:
    ATTEMPTS.labels(model=model, status=status).inc()
    if seconds is not None:
        ATTEMPT_SECONDS.labels(model=model, status=status).observe(seconds)
    COST.inc(float(cost))

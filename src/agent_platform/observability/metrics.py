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

from prometheus_client import Counter, Gauge, generate_latest, start_http_server

from agent_platform.observability.logging import log

RUNS = Counter("agent_runs_total", "Runs that ended, by how they ended", ["outcome"])
EXECUTING = Gauge("agent_runs_executing", "Runs this instance is executing right now")
ATTEMPTS = Counter("agent_model_attempts_total", "Model attempts, by model and outcome", ["model", "status"])
COST = Counter("agent_model_cost_usd_total", "What model attempts were charged, in US dollars")
REFUSED = Counter("agent_budget_refused_total", "Answers a budget refused, by scope", ["scope"])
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


def attempt(model: str, status: str, cost: Decimal) -> None:
    ATTEMPTS.labels(model=model, status=status).inc()
    COST.inc(float(cost))

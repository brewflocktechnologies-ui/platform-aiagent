"""What a scrape of this instance shows, and that nothing is served unless a port is set."""

import urllib.request
from decimal import Decimal

from prometheus_client import REGISTRY

from agent_platform.observability import metrics


def value(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels or None) or 0.0


def test_a_scrape_shows_what_the_instance_did() -> None:
    before = (
        value("agent_runs_total", outcome="completed", agent="shipped"),
        value("agent_model_attempts_total", model="mock", status="OK"),
        value("agent_model_cost_usd_total"),
        value("agent_budget_refused_total", scope="TENANT"),
    )
    metrics.RUNS.labels(outcome="completed", agent="shipped").inc()
    metrics.attempt("mock", "OK", Decimal("0.00001370"), 1.5)
    metrics.REFUSED.labels(scope="TENANT").inc()
    metrics.EXECUTING.set(3)

    assert value("agent_runs_total", outcome="completed", agent="shipped") == before[0] + 1
    assert value("agent_model_attempts_total", model="mock", status="OK") == before[1] + 1
    assert round(value("agent_model_cost_usd_total") - before[2], 8) == 0.0000137
    assert value("agent_budget_refused_total", scope="TENANT") == before[3] + 1
    assert value("agent_runs_executing") == 3
    body = metrics.render().decode()
    assert 'agent_runs_total{agent="shipped",outcome="completed"}' in body
    # how long, beside how many: a model attempt of a second and a half is in the two-second bucket
    assert 'agent_model_attempt_seconds_bucket{le="2.0",model="mock",status="OK"}' in body
    assert 'agent_model_attempt_seconds_bucket{le="1.0",model="mock",status="OK"} 0.0' in body or before[1]


def test_nothing_is_served_without_a_port_and_the_endpoint_answers_with_one() -> None:
    metrics.serve(0)
    assert metrics._server is None

    port = metrics.serve(_free())
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics") as r:
            assert "agent_runs_total" in r.read().decode()
    finally:
        metrics.stop()
    assert metrics._server is None


def _free() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])

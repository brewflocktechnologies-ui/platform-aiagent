"""Tracing may never change what a run does: off it is a no-op, on it swallows its own failures, and
message text leaves only when asked for."""

from decimal import Decimal
from typing import Any

import pytest

from agent_platform.observability import tracing


class Observation:
    def __init__(self, sink: list[dict[str, Any]], fields: dict[str, Any]) -> None:
        self._sink, self._fields = sink, fields

    def update(self, **fields: Any) -> None:
        self._fields |= fields

    def end(self) -> None:
        self._sink.append(self._fields)


class Client:
    def __init__(self, broken: bool = False) -> None:
        self.seen: list[dict[str, Any]] = []
        self._broken = broken

    def start_observation(self, **fields: Any) -> Observation:
        if self._broken:
            raise ConnectionError("Langfuse is away")
        return Observation(self.seen, fields)

    def start_as_current_observation(self, **_: Any) -> Any:
        raise ConnectionError("Langfuse is away")


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Client:
    fake = Client()
    monkeypatch.setattr(tracing, "_client", fake)
    monkeypatch.setattr(tracing, "_content", False)
    return fake


def test_off_by_default_and_then_nothing_happens() -> None:
    tracing.configure(None, None, None, True, "local")
    assert tracing.trace_id("run-1") is None
    with tracing.run("run-1", user_id="u", conversation_id="c", version="v"):
        tracing.start("generation", "m", model="m", given="secret").end(output="secret", cost=Decimal(1))


def test_a_model_call_carries_the_ledgers_numbers_and_no_text(client: Client) -> None:
    call = tracing.start("generation", "gemini", model="gemini", given=[{"role": "human", "content": "hi"}])
    call.end(output="hello", usage={"input": 3, "output": 2}, cost=Decimal("0.00001370"), status="OK")
    (seen,) = client.seen
    assert seen["usage_details"] == {"input": 3, "output": 2}
    assert seen["cost_details"] == {"total": 0.0000137}
    assert seen["metadata"] == {"status": "OK"}
    assert "input" not in seen and "output" not in seen


def test_text_is_sent_only_when_switched_on(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tracing, "_content", True)
    tracing.start("tool", "clock_now", given={}).end(output="12:00")
    tracing.start("generation", "m", given="hi").end(output="hello", error="TimeoutError")
    tool, call = client.seen
    assert tool["output"] == "12:00"
    assert (call["input"], call["output"], call["level"]) == ("hi", "hello", "ERROR")


def test_a_failing_tracer_never_reaches_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tracing, "_client", Client(broken=True))
    with tracing.run("run-1", user_id="u", conversation_id="c", version="v"):
        tracing.start("generation", "m").end(output="x", cost=Decimal(1))

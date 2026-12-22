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


def test_the_collector_receives_the_spans_made_on_langfuses_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    given: dict[str, Any] = {}
    collected = InMemorySpanExporter()

    class FakeLangfuse:
        def __init__(self, **kwargs: Any) -> None:
            given.update(kwargs)

        def shutdown(self) -> None:
            given["shut down"] = True

    def exporter(endpoint: str) -> InMemorySpanExporter:
        given["endpoint"] = endpoint
        return collected

    monkeypatch.setattr(tracing, "Langfuse", FakeLangfuse)
    monkeypatch.setattr(tracing, "OTLPSpanExporter", exporter)
    tracing.configure("pk", "sk", "http://langfuse.test", False, "stage", "http://alloy:4318/v1/traces")
    try:
        provider = given["tracer_provider"]
        provider.get_tracer("test").start_span("run").end()
        provider.force_flush()
        (span,) = collected.get_finished_spans()
        assert span.name == "run"
        assert span.resource.attributes["service.name"] == tracing.SERVICE
        assert span.resource.attributes["deployment.environment"] == "stage"
        assert given["endpoint"] == "http://alloy:4318/v1/traces"
    finally:
        tracing.shutdown()


def test_a_collector_without_langfuses_keys_is_given_the_spans_made_here(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Before ADR-0026 it received nothing: Langfuse made the spans, and without its keys nobody did."""
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    kept, asked = InMemorySpanExporter(), {}

    def exporter(endpoint: str) -> InMemorySpanExporter:
        asked["endpoint"] = endpoint
        return kept

    monkeypatch.setattr(tracing, "OTLPSpanExporter", exporter)
    tracing.configure(None, None, None, False, "local", "http://alloy:4318/v1/traces")
    try:
        run_id = "0a0b0c0d-0000-4000-8000-00000000beef"
        with tracing.run(run_id, user_id="u", conversation_id="c", version="v"):
            tracing.start("generation", "m", model="m").end()
        assert tracing._provider is not None and tracing._provider.force_flush()
        assert [s.name for s in kept.get_finished_spans()] == ["m", "run"]
        assert asked == {"endpoint": "http://alloy:4318/v1/traces"} and tracing._client is None
    finally:
        tracing.shutdown()
    assert tracing.trace_id(run_id) is None  # off again


# --- a collector and no Langfuse (ADR-0026) -----------------------------------------------------------------


def test_with_a_collector_alone_a_run_is_one_trace_named_by_its_id_and_carries_no_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    kept = InMemorySpanExporter()
    provider = TracerProvider(resource=Resource.create({}), id_generator=tracing._RunIds())
    provider.add_span_processor(SimpleSpanProcessor(kept))
    monkeypatch.setattr(tracing, "_client", None)
    monkeypatch.setattr(tracing, "_tracer", provider.get_tracer("test"))
    run_id = "0a0b0c0d-0000-4000-8000-00000000beef"
    assert tracing.trace_id(run_id) == "0a0b0c0d000040008000" + "00000000beef"

    for attempt in (1, 2):  # two segments of the same run, as after an approval
        with tracing.run(
            run_id, user_id="u", conversation_id="c", version="v", agent="billing", attempt=attempt
        ):
            call = tracing.start("generation", "mock", model="mock", given="what the person wrote")
            call.end(output="what the model said", usage={"input": 3}, cost=Decimal("0.5"), status="OK")
            tracing.start("tool", "clock_now").end(error="Timeout")

    spans = kept.get_finished_spans()
    assert [s.name for s in spans] == ["mock", "clock_now", "run"] * 2
    assert {format(s.context.trace_id, "032x") for s in spans} == {tracing.trace_id(run_id)}
    run = spans[2]
    assert run.attributes is not None and run.attributes["agent"] == "billing" and run.parent is None
    model, tool = spans[0], spans[1]
    assert model.parent is not None and model.parent.span_id == run.context.span_id
    assert model.attributes is not None and model.attributes["gen_ai.usage.input"] == 3
    assert model.attributes["cost.usd"] == 0.5 and not tool.status.is_ok
    assert "person wrote" not in str([dict(s.attributes or {}) for s in spans])
    assert "model said" not in str([dict(s.attributes or {}) for s in spans])
    # and outside a run an id is random again
    with provider.get_tracer("test").start_as_current_span("other") as other:
        assert format(other.get_span_context().trace_id, "032x") != tracing.trace_id(run_id)

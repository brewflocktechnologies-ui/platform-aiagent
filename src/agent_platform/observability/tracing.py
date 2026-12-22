"""Traces of runs and model calls, sent to Langfuse (ADR-0016) and to the platform's collector. Off unless
configured.

Both receive the same spans: Langfuse's SDK is an OpenTelemetry one, so the collector is a second exporter
on its tracer provider, not a second pipeline. With a collector and no Langfuse keys the same spans are
made here, with plain OpenTelemetry, without message text (ADR-0026); the `tracing` line at start says
what is on.

Tracing never decides anything and never fails a run: every call here swallows its own errors. Message text
is sent only when content is switched on; ids, models, token counts and costs always are. The token counts
and the cost on a model call are the ledger's own (ADR-0013), so a trace and the ledger say the same.
"""

import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from decimal import Decimal
from typing import Any

from langfuse import Langfuse, propagate_attributes
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.trace import Span, Status, StatusCode, Tracer

from agent_platform.observability.logging import log

SERVICE = "platform-aiagent"

_client: Langfuse | None = None
_provider: TracerProvider | None = None
_tracer: Tracer | None = None  # set when there is a collector and no Langfuse
_content = False
_wanted: ContextVar[int | None] = ContextVar("trace_id", default=None)


class _RunIds(RandomIdGenerator):
    """The trace of a run has the run's id, so its segments are one trace whichever instance runs them."""

    def generate_trace_id(self) -> int:
        return _wanted.get() or super().generate_trace_id()


class _Plain:
    """A span of our own, with the two methods of a Langfuse observation that `Call` uses."""

    def __init__(self, span: Span) -> None:
        self._span = span

    def update(self, **fields: Any) -> None:
        for name, value in (fields.get("metadata") or {}).items():
            self._span.set_attribute(name, value)
        for name, value in (fields.get("usage_details") or {}).items():
            self._span.set_attribute(f"gen_ai.usage.{name}", value)
        if "cost_details" in fields:
            self._span.set_attribute("cost.usd", fields["cost_details"]["total"])
        if fields.get("level") == "ERROR":
            self._span.set_status(Status(StatusCode.ERROR, fields.get("status_message")))

    def end(self) -> None:
        self._span.end()


def configure(
    public_key: str | None,
    secret_key: str | None,
    host: str | None,
    content: bool,
    env: str,
    collector: str | None = None,
) -> None:
    """`collector` is the OTLP endpoint of the platform's collector, for example
    http://alloy:4318/v1/traces (ADR-0002: the metrics stack is the platform's)."""
    global _client, _content, _provider, _tracer
    langfuse = bool(public_key and secret_key and host)
    if not langfuse and not collector:
        log.info("tracing", langfuse=False, collector=False)
        return
    provider = TracerProvider(
        resource=Resource.create({"service.name": SERVICE, "deployment.environment": env}),
        id_generator=RandomIdGenerator() if langfuse else _RunIds(),
    )
    if collector:
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=collector)))
    if not langfuse:
        _provider, _tracer = provider, provider.get_tracer(SERVICE)
        log.info("tracing", langfuse=False, collector=True)
        return
    _client = Langfuse(
        public_key=public_key,
        secret_key=secret_key,
        base_url=host,
        environment=env,
        tracer_provider=provider,
    )
    _provider, _content = provider, content
    log.info("tracing", langfuse=True, collector=bool(collector))


def shutdown() -> None:
    global _client, _provider, _tracer
    _tracer = None
    if _client is not None:
        _quietly(_client.shutdown)
        _client = None
    if _provider is not None:
        # The collector's exporter is this provider's, not Langfuse's: it is flushed here
        _quietly(_provider.shutdown)
        _provider = None


def trace_id(run_id: object) -> str | None:
    """A run is one trace, whichever instances execute its segments."""
    if _client:
        return Langfuse.create_trace_id(seed=str(run_id))
    return uuid.UUID(str(run_id)).hex if _tracer else None


def _quietly(act: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return act(*args, **kwargs)
    except Exception:
        log.warning("tracing_failed", exc_info=True)
        return None


@contextmanager
def run(
    run_id: object, *, user_id: object, conversation_id: object, version: str, **labels: object
) -> Iterator[None]:
    """One executing segment of a run. Everything traced inside it belongs to the run's trace."""
    with ExitStack() as stack:
        if _client is not None:
            client = _client

            def enter() -> None:
                stack.enter_context(
                    client.start_as_current_observation(
                        name="run", as_type="agent", trace_context={"trace_id": str(trace_id(run_id))}
                    )
                )
                stack.enter_context(
                    propagate_attributes(
                        trace_name="run",
                        user_id=str(user_id),
                        session_id=str(conversation_id),
                        version=version,
                        metadata={"run_id": str(run_id)} | {k: str(v) for k, v in labels.items()},
                    )
                )

            _quietly(enter)
        elif _tracer is not None:
            tracer = _tracer

            def plain() -> None:
                # Ids and versions only on this path: no message text leaves without Langfuse's switch
                attributes = {
                    "run.id": str(run_id),
                    "conversation.id": str(conversation_id),
                    "version": version,
                }
                attributes |= {k: str(v) for k, v in labels.items()}
                token = _wanted.set(uuid.UUID(str(run_id)).int)
                stack.callback(_wanted.reset, token)
                stack.enter_context(tracer.start_as_current_span("run", attributes=attributes))

            _quietly(plain)
        yield


class Call:
    """One model attempt or one tool call, open until `end`."""

    def __init__(self, observation: Any) -> None:
        self._observation = observation

    def end(
        self,
        *,
        output: object = None,
        error: str | None = None,
        usage: dict[str, int] | None = None,
        cost: Decimal | None = None,
        **labels: object,
    ) -> None:
        if self._observation is None:
            return
        fields: dict[str, Any] = {"metadata": {k: str(v) for k, v in labels.items()}}
        if _content and output is not None:
            fields["output"] = output
        if error:
            fields |= {"level": "ERROR", "status_message": error}
        if usage is not None:
            fields["usage_details"] = usage
        if cost is not None:
            fields["cost_details"] = {"total": float(cost)}
        _quietly(self._observation.update, **fields)
        _quietly(self._observation.end)


def start(kind: str, name: str, *, model: str | None = None, given: object = None) -> Call:
    """`kind` is "generation" for a model attempt, "tool" for a tool call."""
    if _client is None:
        if _tracer is None:
            return Call(None)
        attributes = {"kind": kind} | ({"gen_ai.request.model": model} if model else {})
        span = _quietly(_tracer.start_span, name, attributes=attributes)
        return Call(_Plain(span) if span is not None else None)
    fields: dict[str, Any] = {"name": name, "as_type": kind}
    if model:
        fields["model"] = model
    if _content and given is not None:
        fields["input"] = given
    return Call(_quietly(_client.start_observation, **fields))

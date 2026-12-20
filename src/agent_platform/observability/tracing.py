"""Traces of runs and model calls, sent to Langfuse (ADR-0016) and to the platform's collector. Off unless
configured.

Both receive the same spans: Langfuse's SDK is an OpenTelemetry one, so the collector is a second exporter
on its tracer provider, not a second pipeline. Langfuse is what makes the spans, so a collector without
Langfuse keys receives nothing; the `tracing` line at start says what is on.

Tracing never decides anything and never fails a run: every call here swallows its own errors. Message text
is sent only when content is switched on; ids, models, token counts and costs always are. The token counts
and the cost on a model call are the ledger's own (ADR-0013), so a trace and the ledger say the same.
"""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from decimal import Decimal
from typing import Any

from langfuse import Langfuse, propagate_attributes
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from agent_platform.observability.logging import log

SERVICE = "platform-aiagent"

_client: Langfuse | None = None
_provider: TracerProvider | None = None
_content = False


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
    global _client, _content, _provider
    if not (public_key and secret_key and host):
        log.info("tracing", langfuse=False, collector=False)
        return
    provider = TracerProvider(
        resource=Resource.create({"service.name": SERVICE, "deployment.environment": env})
    )
    if collector:
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=collector)))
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
    global _client, _provider
    if _client is not None:
        _quietly(_client.shutdown)
        _client = None
    if _provider is not None:
        # The collector's exporter is this provider's, not Langfuse's: it is flushed here
        _quietly(_provider.shutdown)
        _provider = None


def trace_id(run_id: object) -> str | None:
    """A run is one trace, whichever instances execute its segments."""
    return Langfuse.create_trace_id(seed=str(run_id)) if _client else None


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
        return Call(None)
    fields: dict[str, Any] = {"name": name, "as_type": kind}
    if model:
        fields["model"] = model
    if _content and given is not None:
        fields["input"] = given
    return Call(_quietly(_client.start_observation, **fields))

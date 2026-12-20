"""Which model answers, and what happens when one fails (ADR-0012). The agent owns retries and fallback:
every attempt is made here, one model at a time, so each can be priced and recorded on its own.

A profile is a chain of models. A transient error is retried on the same model, with backoff; then the next
model of the chain is tried. A model that keeps failing is left alone for a while. Once text has reached the
person, nothing is retried and no model is switched: the run reports the failure.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage

from agent_platform.models.metering import Meter
from agent_platform.observability import tracing
from agent_platform.observability.logging import log
from agent_platform.persistence.ledger import Invocation


def _plain(messages: list[BaseMessage]) -> list[dict[str, str]]:
    return [{"role": m.type, "content": str(m.content)} for m in messages]


def _ledger(billed: Invocation | None) -> dict[str, Any]:
    """What the ledger recorded for the attempt, in the trace's words. Buckets are exclusive in both."""
    if billed is None:
        return {}
    usage = {
        "input": billed.input_tokens,
        "output": billed.output_tokens,
        "cache_read_input_tokens": billed.cache_read_tokens,
        "cache_creation_input_tokens": billed.cache_write_tokens,
    }
    return {"usage": usage, "cost": billed.cost, "status": billed.status, "prices": billed.price_version}


class ModelUnavailable(Exception):
    """No model of the profile could answer."""


@dataclass(frozen=True)
class Attempt:
    model: str
    number: int
    ok: bool
    latency_ms: int
    error: str | None = None
    usage: dict[str, Any] | None = None


def transient(error: Exception) -> bool:
    status = getattr(error, "status_code", None)
    return (
        isinstance(error, (TimeoutError, ConnectionError))
        or status in (408, 409, 429)
        or (isinstance(status, int) and status >= 500)
    )


def our_fault(error: Exception) -> bool:
    """The request itself is wrong (malformed, too large, unprocessable): another model would be sent the
    same request and charged for the same refusal. A key or a model one provider does not accept (401,
    403, 404) is that provider's, and the next model may still answer."""
    return getattr(error, "status_code", None) in (400, 413, 422)


class Router:
    def __init__(
        self,
        profiles: dict[str, list[tuple[str, BaseChatModel]]],
        *,
        retries: int = 2,
        backoff: float = 0.2,
        timeout: float = 60,
        trip_after: int = 3,
        cooldown: float = 30,
    ) -> None:
        self._profiles, self._retries, self._backoff, self._timeout = profiles, retries, backoff, timeout
        self._trip_after, self._cooldown = trip_after, cooldown
        # Per process by design: losing it costs a few failed attempts, not correctness (ADR-0006)
        self._failures: dict[str, int] = {}
        self._resting_until: dict[str, float] = {}

    @property
    def profiles(self) -> dict[str, list[tuple[str, BaseChatModel]]]:
        return self._profiles

    async def stream(
        self,
        profile: str,
        messages: list[BaseMessage],
        tools: list[dict[str, Any]],
        max_tokens: int,
        on_text: Callable[[str], Awaitable[None]],
        meter: Meter | None = None,
    ) -> tuple[AIMessage, list[Attempt]]:
        """With a meter, every attempt is held before it and settled after it; a refused hold
        (BudgetExceeded, Unpriced) is raised to the caller and no attempt is made."""
        attempts: list[Attempt] = []
        size = sum(len(str(m.content)) for m in messages) + len(str(tools))
        for name, model in self._profiles[profile]:
            if self._resting_until.get(name, 0) > time.monotonic():
                continue
            bound = model.bind_tools(tools) if tools else model
            for retry in range(self._retries + 1):
                held = await meter.hold(name, size, max_tokens) if meter else None
                started, shown, whole = time.monotonic(), False, None
                traced = tracing.start("generation", name, model=name, given=_plain(messages))
                try:
                    async with asyncio.timeout(self._timeout):
                        async for chunk in bound.astream(messages, max_tokens=max_tokens):
                            assert isinstance(chunk, AIMessageChunk)  # noqa: S101
                            whole = chunk if whole is None else whole + chunk
                            if chunk.text:
                                shown = True
                                await on_text(chunk.text)
                    if whole is None:
                        raise ConnectionError("the model sent nothing")
                except Exception as error:
                    spent = int((time.monotonic() - started) * 1000)
                    attempts.append(Attempt(name, len(attempts) + 1, False, spent, type(error).__name__))
                    billed = (
                        await meter.settle(held, name, spent, error=error, shown=shown)
                        if meter and held
                        else None
                    )
                    traced.end(error=type(error).__name__, **_ledger(billed))
                    log.warning("model_attempt_failed", model=name, error=type(error).__name__)
                    if our_fault(error):  # no fallback, and not held against the model
                        raise ModelUnavailable("the request was refused as invalid") from error
                    self._failures[name] = self._failures.get(name, 0) + 1
                    if self._failures[name] >= self._trip_after:
                        self._resting_until[name] = time.monotonic() + self._cooldown
                        self._failures[name] = 0
                    if shown:
                        raise ModelUnavailable("failed after output was shown") from error
                    if not transient(error) or retry == self._retries:
                        break  # the next model of the chain
                    # A rate limit does not clear in a fraction of a second: ten times the usual wait
                    # (2 s, then 4 s, with the defaults), and never more than ten seconds
                    slow = 10 if getattr(error, "status_code", None) == 429 else 1
                    await asyncio.sleep(min(self._backoff * slow * 2**retry, 10))
                    continue
                self._failures[name] = 0
                spent = int((time.monotonic() - started) * 1000)
                usage = dict(whole.usage_metadata) if whole.usage_metadata else None
                attempts.append(Attempt(name, len(attempts) + 1, True, spent, usage=usage))
                billed = await meter.settle(held, name, spent, usage=usage) if meter and held else None
                traced.end(output=whole.text or [c["name"] for c in whole.tool_calls], **_ledger(billed))
                message = AIMessage(
                    content=whole.content, tool_calls=whole.tool_calls, usage_metadata=whole.usage_metadata
                )
                return message, attempts
        raise ModelUnavailable(f"no model of profile {profile} answered")

"""Which model answers, and what happens when one fails (ADR-0012). The agent owns retries and fallback:
every attempt is made here, one model at a time, so each can be priced and recorded on its own.

A profile is a chain of models. A transient error is retried on the same model, with backoff; then the next
model of the chain is tried. A model that keeps failing is left alone for a while. Once text has reached the
person, nothing is retried and no model is switched: the run reports the failure.

A refusal that says when to come back (`retry-after`, or `retryDelay` in the body) is waited out for as long
as it asks, within PATIENCE; one that asks for more sends the call to the next model and rests this one.
"""

import asyncio
import random
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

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


# The most one model call waits because providers asked it to, all its attempts together: a run slot is
# held meanwhile, and the refusals measured on 2026-12-22 asked for 27 to 43 seconds
PATIENCE = 60.0
# The longest a model is left alone because its provider asked for more than that
REST = 300.0
# Every wait is longer by up to this share of itself, so that calls refused together do not return together
JITTER = 0.25
# Gemini's refusal, as the gateway passes it on inside its own message: "retryDelay": "27s", "retry in 27.3s"
_DELAY = re.compile(r"(?:retryDelay\W{1,8}|retry in )(\d{1,6}(?:\.\d{1,9})?)s")


class ModelUnavailable(Exception):
    """No model of the profile could answer."""


class OwnKeyUnusable(ModelUnavailable):
    """The tenant gave its own key for the provider of the profile's models and this installation cannot
    answer with it (tenants' keys are switched off). The platform's key is not used in its place."""

    code = "OWN_KEY_UNUSABLE"

    def __init__(self) -> None:
        super().__init__("the tenant's own provider key cannot be used here, and no other key is")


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


def asked_wait(error: Exception) -> float | None:
    """Seconds the provider asks us to stay away, when its refusal says: the header `retry-after` (or
    `retry-after-ms`) of the response the client keeps on its error, else the delay written in the body.
    A header that is a date is not read."""
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    for header, unit in (("retry-after-ms", 0.001), ("retry-after", 1.0)):
        try:
            seconds = float(headers[header]) * unit
        except KeyError, TypeError, ValueError:
            continue
        if seconds >= 0:  # not a number: neither
            return seconds
    found = _DELAY.search(f"{getattr(error, 'body', '')} {error}")
    return float(found[1]) if found else None


def our_fault(error: Exception) -> bool:
    """The request itself is wrong (malformed, too large, unprocessable): another model would be sent the
    same request and charged for the same refusal. A key or a model one provider does not accept (401,
    403, 404) is that provider's, and the next model may still answer."""
    return getattr(error, "status_code", None) in (400, 413, 422)


@dataclass(frozen=True)
class Own:
    """Tenants' own provider keys (ADR-0024): whose each model is, and how a tenant's own copy of a model
    is reached. The copy is priced and recorded under the model's name."""

    providers: dict[str, str]
    client: Callable[[UUID, str], BaseChatModel]


class Router:
    def __init__(
        self,
        profiles: dict[str, list[tuple[str, BaseChatModel]]],
        *,
        own: Own | None = None,
        providers: dict[str, str] | None = None,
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
        self._own = own
        # Model -> its provider, known also when tenants' keys are off: a tenant that recorded a key for a
        # provider is then refused, never answered with the platform's key (G06-07)
        self._providers = (providers or {}) | (own.providers if own else {})
        self._copies: dict[tuple[UUID, str], BaseChatModel] = {}  # clients only; rebuilt when missing

    @property
    def keyed(self) -> bool:
        """Whether a run must say which providers its tenant has a key for: whenever a model here is of a
        provider, also with tenants' keys switched off, so that a recorded key is never passed over."""
        return bool(self._providers)

    def _copy(self, tenant_id: UUID, model: str) -> BaseChatModel:
        assert self._own is not None  # noqa: S101
        if (found := self._copies.pop((tenant_id, model), None)) is None:
            found = self._own.client(tenant_id, model)
        self._copies[tenant_id, model] = found  # newest last
        while len(self._copies) > 256:
            del self._copies[next(iter(self._copies))]
        return found

    @property
    def profiles(self) -> dict[str, list[tuple[str, BaseChatModel]]]:
        return self._profiles

    async def stream(
        self,
        profile: str,
        messages: list[BaseMessage],
        tools: list[dict[str, Any]],
        max_tokens: int,
        on_text: Callable[[str], Awaitable[bool | None]],
        meter: Meter | None = None,
        settings: dict[str, Any] | None = None,
        keys: tuple[UUID, frozenset[str]] | None = None,
    ) -> tuple[AIMessage, list[Attempt]]:
        """With a meter, every attempt is held before it and settled after it; a refused hold
        (BudgetExceeded, Unpriced) is raised to the caller and no attempt is made. `settings` go to the
        model with the request as they are (temperature, top_p, response_format). `keys`: the run's tenant
        and the providers it gave its own key for. A model of such a provider is asked with the tenant's
        key and no other; what its key does to a model is not held against the model for other tenants.
        Where tenants' keys are off such a model is not asked at all, and OwnKeyUnusable is raised when no
        other model answered."""
        settings = settings or {}
        patience, keyless = PATIENCE, False
        attempts: list[Attempt] = []
        size = sum(len(str(m.content)) for m in messages) + len(str(tools))
        for name, model in self._profiles[profile]:
            breaker, own = name, False
            if keys and (provider := self._providers.get(name)) in keys[1]:
                if self._own is None:
                    log.error("own_key_unusable", model=name, provider=provider)
                    keyless = True
                    continue
                model, breaker, own = self._copy(keys[0], name), f"{keys[0]}/{name}", True
            if self._resting_until.get(breaker, 0) > time.monotonic():
                continue
            bound = model.bind_tools(tools) if tools else model
            for retry in range(self._retries + 1):
                held = await meter.hold(name, size, max_tokens) if meter else None
                started, shown, whole = time.monotonic(), False, None
                traced = tracing.start("generation", name, model=name, given=_plain(messages))
                try:
                    async with asyncio.timeout(self._timeout):
                        async for chunk in bound.astream(messages, max_tokens=max_tokens, **settings):
                            assert isinstance(chunk, AIMessageChunk)  # noqa: S101
                            whole = chunk if whole is None else whole + chunk
                            if chunk.text:
                                # False: the caller kept it to itself (an answer of a promised shape is
                                # given whole), so a break after it can still be tried again
                                shown = (await on_text(chunk.text)) is not False or shown
                    if whole is None:
                        raise ConnectionError("the model sent nothing")
                except Exception as error:
                    spent = int((time.monotonic() - started) * 1000)
                    attempts.append(Attempt(name, len(attempts) + 1, False, spent, type(error).__name__))
                    billed = (
                        await meter.settle(
                            held, name, spent, error=error, shown=whole is not None, own_key=own
                        )
                        if meter and held
                        else None
                    )
                    traced.end(error=type(error).__name__, **_ledger(billed))
                    log.warning("model_attempt_failed", model=name, error=type(error).__name__)
                    if our_fault(error):  # no fallback, and not held against the model
                        raise ModelUnavailable("the request was refused as invalid") from error
                    self._failures[breaker] = self._failures.get(breaker, 0) + 1
                    if self._failures[breaker] >= self._trip_after:
                        self._resting_until[breaker] = time.monotonic() + self._cooldown
                        self._failures[breaker] = 0
                    if shown:
                        raise ModelUnavailable("failed after output was shown") from error
                    if not transient(error) or retry == self._retries:
                        break  # the next model of the chain
                    if (wait := asked_wait(error)) is None:
                        # A rate limit does not clear in a fraction of a second: ten times the usual wait
                        # (2 s, then 4 s, with the defaults), and never more than ten seconds
                        slow = 10 if getattr(error, "status_code", None) == 429 else 1
                        wait = min(self._backoff * slow * 2**retry, 10)
                    elif wait > patience:
                        # Sooner is refused again and later holds the run: the next model, and this one
                        # is left alone for as long as it asked
                        until = time.monotonic() + min(wait, REST)
                        self._resting_until[breaker] = max(self._resting_until.get(breaker, 0), until)
                        log.warning("model_wait_too_long", model=name, asked=wait)
                        break
                    else:
                        patience -= wait
                    await asyncio.sleep(wait * (1 + JITTER * random.random()))  # noqa: S311
                    continue
                self._failures[breaker] = 0
                spent = int((time.monotonic() - started) * 1000)
                usage = dict(whole.usage_metadata) if whole.usage_metadata else None
                attempts.append(Attempt(name, len(attempts) + 1, True, spent, usage=usage))
                billed = (
                    await meter.settle(held, name, spent, usage=usage, own_key=own)
                    if meter and held
                    else None
                )
                traced.end(output=whole.text or [c["name"] for c in whole.tool_calls], **_ledger(billed))
                message = AIMessage(
                    content=whole.content, tool_calls=whole.tool_calls, usage_metadata=whole.usage_metadata
                )
                return message, attempts
        if keyless:
            raise OwnKeyUnusable
        raise ModelUnavailable(f"no model of profile {profile} answered")

"""Retry, fallback and the rule that nothing is retried once text has been shown (ADR-0012)."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from langchain_core.messages import AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGenerationChunk
from pydantic import Field

from agent_platform.models.mock import MockChatModel
from agent_platform.models.router import ModelUnavailable, Own, Router, transient


class Scripted(MockChatModel):
    """Fails with each scripted error in turn, then behaves like the mock. "mid" fails after one word."""

    script: list[Any] = Field(default_factory=list)
    calls: int = 0

    async def _astream(
        self, messages: list[BaseMessage], *args: Any, **kwargs: Any
    ) -> AsyncIterator[ChatGenerationChunk]:
        self.calls += 1
        step = self.script.pop(0) if self.script else None
        if step == "mid":
            yield ChatGenerationChunk(message=AIMessageChunk(content="Half an "))
            raise ConnectionError
        if step is not None:
            raise step
        async for chunk in super()._astream(messages, *args, **kwargs):
            yield chunk


class Refused(Exception):
    """This provider does not accept our key: another one may."""

    status_code = 401


class Malformed(Exception):
    status_code = 400


def ask(router: Router) -> tuple[str, list[tuple[str, bool]], str]:
    shown: list[str] = []

    async def on_text(text: str) -> None:
        shown.append(text)

    async def go() -> Any:
        return await router.stream("p", [HumanMessage(content="hi")], [], 100, on_text)

    message, attempts = asyncio.run(go())
    return str(message.content), [(a.model, a.ok) for a in attempts], "".join(shown)


def test_a_transient_error_is_retried_on_the_same_model() -> None:
    first = Scripted(script=[TimeoutError(), ConnectionError()])
    text, attempts, shown = ask(Router({"p": [("a", first), ("b", Scripted())]}, backoff=0))
    assert text == shown == "Mock answer to: hi"
    assert attempts == [("a", False), ("a", False), ("a", True)]


def test_retries_are_bounded_and_then_the_next_model_answers() -> None:
    first, second = Scripted(script=[TimeoutError()] * 5), Scripted()
    _, attempts, _ = ask(Router({"p": [("a", first), ("b", second)]}, retries=1, backoff=0))
    assert attempts == [("a", False), ("a", False), ("b", True)]
    assert first.calls == 2


def test_an_error_that_a_retry_cannot_fix_goes_straight_to_the_next_model() -> None:
    first = Scripted(script=[Refused()])
    _, attempts, _ = ask(Router({"p": [("a", first), ("b", Scripted())]}, backoff=0))
    assert attempts == [("a", False), ("b", True)]
    assert not transient(Refused()) and transient(TimeoutError())


class Limited(Exception):
    status_code = 429


def test_a_rate_limit_is_waited_out_longer_than_a_dropped_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    waited: list[float] = []

    async def record(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr("agent_platform.models.router.asyncio.sleep", record)
    ask(Router({"p": [("a", Scripted(script=[Limited(), Limited()]))]}, backoff=0.2))
    ask(Router({"p": [("a", Scripted(script=[ConnectionError(), ConnectionError()]))]}, backoff=0.2))
    ask(Router({"p": [("a", Scripted(script=[Limited()] * 2))]}, backoff=4))
    assert waited == [2, 4, 0.2, 0.4, 10, 10]


def test_cost_13_a_request_refused_as_invalid_is_not_sent_to_another_model() -> None:
    first, second = Scripted(script=[Malformed()]), Scripted()
    router = Router({"p": [("a", first), ("b", second)]}, backoff=0, trip_after=1)
    with pytest.raises(ModelUnavailable):
        ask(router)
    assert (first.calls, second.calls) == (1, 0)
    # and the model is not rested for it: the fault was the request's
    assert ask(router)[1] == [("a", True)]


def test_nothing_is_retried_after_text_was_shown() -> None:
    first, second = Scripted(script=["mid"]), Scripted()
    with pytest.raises(ModelUnavailable):
        ask(Router({"p": [("a", first), ("b", second)]}, backoff=0))
    assert (first.calls, second.calls) == (1, 0)


def test_a_model_that_keeps_failing_is_left_alone_for_a_while() -> None:
    first = Scripted(script=[Refused()] * 2)
    router = Router({"p": [("a", first), ("b", Scripted())]}, backoff=0, trip_after=2)
    ask(router)
    ask(router)
    _, attempts, _ = ask(router)  # resting: not even tried
    assert attempts == [("b", True)] and first.calls == 2


def test_when_no_model_answers_the_caller_is_told() -> None:
    with pytest.raises(ModelUnavailable):
        ask(Router({"p": [("a", Scripted(script=[Refused()]))]}))


def test_the_settings_of_a_call_reach_the_model_with_the_request() -> None:
    seen: list[dict[str, Any]] = []

    class Recording(MockChatModel):
        async def _astream(self, messages: Any, *args: Any, **kwargs: Any) -> Any:
            seen.append(kwargs)
            async for chunk in super()._astream(messages, *args, **kwargs):
                yield chunk

    router = Router({"p": [("mock", Recording())]})

    async def on_text(_text: str) -> None:
        return None

    asked = {"temperature": 0.2, "top_p": 0.9}
    asyncio.run(router.stream("p", [HumanMessage(content="hi")], [], 100, on_text, None, asked))
    assert {k: seen[0][k] for k in ("temperature", "top_p", "max_tokens")} == asked | {"max_tokens": 100}


# --- a tenant's own provider key (ADR-0024) -----------------------------------------------------------------

T1, T2 = UUID(int=1), UUID(int=2)


def keyed(shared: dict[str, Scripted], copies: dict[tuple[UUID, str], Scripted]) -> Router:
    own = Own({"a": "anthropic", "b": "gemini"}, lambda tenant, model: copies[tenant, model])
    return Router({"p": list(shared.items())}, own=own, backoff=0, trip_after=1)


def asked(router: Router, keys: tuple[UUID, frozenset[str]] | None) -> list[tuple[str, bool]]:
    async def unseen(_: str) -> None:
        return None

    async def go() -> Any:
        return await router.stream("p", [HumanMessage(content="hi")], [], 100, unseen, keys=keys)

    try:
        return [(a.model, a.ok) for a in asyncio.run(go())[1]]
    except ModelUnavailable:
        return []


def test_a_tenant_with_its_own_key_is_answered_with_it_and_recorded_under_the_models_name() -> None:
    shared, copy = {"a": Scripted(), "b": Scripted()}, Scripted()
    router = keyed(shared, {(T1, "a"): copy})
    assert asked(router, (T1, frozenset({"anthropic"}))) == [("a", True)]  # priced as the model it is
    assert (copy.calls, shared["a"].calls) == (1, 0)
    assert asked(router, (T2, frozenset())) == [("a", True)] and shared["a"].calls == 1
    assert asked(router, None) == [("a", True)] and copy.calls == 1


def test_a_refused_tenant_key_never_falls_back_to_the_platforms_key_for_that_provider() -> None:
    shared = {"a": Scripted()}
    router = keyed(shared, {(T1, "a"): Scripted(script=[Refused()])})
    assert asked(router, (T1, frozenset({"anthropic"}))) == []
    assert shared["a"].calls == 0


def test_what_a_tenants_key_does_to_a_model_is_not_held_against_it_for_others() -> None:
    shared = {"a": Scripted(), "b": Scripted()}
    router = keyed(shared, {(T1, "a"): Scripted(script=[Refused(), Refused()])})
    # The tenant's copy fails and rests; the next model of the chain is another provider's, with our key
    assert asked(router, (T1, frozenset({"anthropic"}))) == [("a", False), ("b", True)]
    assert asked(router, (T1, frozenset({"anthropic"}))) == [("b", True)]  # resting, for this tenant
    assert asked(router, (T2, frozenset())) == [("a", True)]  # and for nobody else


def test_an_attempt_answered_with_the_tenants_key_is_recorded_as_such() -> None:
    """So that a report can tell what the provider bills the tenant from what it bills us."""
    marked: list[tuple[str, bool]] = []

    class Counting:
        async def hold(self, model: str, size: int, most: int) -> tuple[UUID, Any]:
            return UUID(int=0), 0

        async def settle(self, held: Any, model: str, spent: int, **said: Any) -> None:
            marked.append((model, said["own_key"]))

    async def unseen(_: str) -> None:
        return None

    router = keyed({"a": Scripted(), "b": Scripted()}, {(T1, "a"): Scripted()})
    for keys in ((T1, frozenset({"anthropic"})), None):
        asyncio.run(
            router.stream("p", [HumanMessage(content="hi")], [], 100, unseen, Counting(), keys=keys)  # type: ignore[arg-type]
        )
    assert marked == [("a", True), ("a", False)]


def test_text_the_caller_kept_to_itself_does_not_stop_a_second_try() -> None:
    """Third review: an answer of a promised shape is not shown in parts, yet a break in the middle of it
    counted as "failed after output was shown" and was never tried again."""

    async def kept(_: str) -> bool:
        return False

    async def shown(_: str) -> None:
        return None

    def attempts(on_text: Any) -> list[tuple[str, bool]]:
        router = Router({"p": [("a", Scripted(script=["mid"])), ("b", Scripted())]}, backoff=0)
        try:
            done = asyncio.run(router.stream("p", [HumanMessage(content="hi")], [], 9, on_text))
            return [(a.model, a.ok) for a in done[1]]
        except ModelUnavailable:
            return []

    assert attempts(shown) == []  # shown to a person: never said twice
    assert attempts(kept) == [("a", False), ("a", True)]  # kept back: asked again, and answered

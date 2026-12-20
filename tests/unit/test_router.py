"""Retry, fallback and the rule that nothing is retried once text has been shown (ADR-0012)."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from langchain_core.messages import AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGenerationChunk
from pydantic import Field

from agent_platform.models.mock import MockChatModel
from agent_platform.models.router import ModelUnavailable, Router, transient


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

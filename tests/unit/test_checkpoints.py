"""T6: what is read from a checkpoint row is data, whoever wrote the row."""

import pickle
import warnings
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Interrupt
from pydantic import BaseModel

from agent_platform.persistence.checkpoints import strict

RAN: list[str] = []


class Planted(BaseModel):
    """Stands for any importable class whose construction does something."""

    command: str = "x"

    def model_post_init(self, _context: Any) -> None:
        RAN.append(self.command)


class Pickled:
    def __reduce__(self) -> tuple[Any, tuple[str]]:
        return RAN.append, ("pickle",)


def test_t6_a_tampered_row_does_not_choose_what_runs() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        row = JsonPlusSerializer().dumps_typed({"messages": [Planted(command="rm -rf")]})
    RAN.clear()
    read = strict().loads_typed(row)
    assert RAN == [] and read == {"messages": [{"command": "rm -rf"}]}  # a dict, not the class
    with pytest.raises(NotImplementedError):
        strict().loads_typed(("pickle", pickle.dumps(Pickled())))
    assert RAN == []


def test_what_a_run_really_stores_still_comes_back() -> None:
    state = {
        "messages": [
            HumanMessage("hi"),
            AIMessage("", tool_calls=[{"name": "clock_now", "args": {}, "id": "1"}]),
            ToolMessage("12:00", tool_call_id="1"),
        ],
        "calls": [{"id": "1", "tool": "clock_now", "arguments": {}, "decision": "allowed"}],
        "tokens": 12,
        "waiting": [Interrupt(value={"calls": ["1"]}, id="i")],
    }
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # nothing of ours is outside the library's list
        assert strict().loads_typed(strict().dumps_typed(state)) == state

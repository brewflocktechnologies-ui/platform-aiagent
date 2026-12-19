"""A deterministic chat model: the `core` profile and the tests run on it, with no key and no network.

Its rules are few and fixed, so a test can say exactly what it will answer:
- after a tool result, it reports the result;
- asked for the time, and given the tool `clock_now`, it calls that tool;
- told to "look up …", and given the tool `knowledge_search`, it searches for the rest of the message, and
  cites passage 1 when it is given one;
- otherwise it answers "Mock answer to: <the message>";
- asked for a memory note of a conversation, it says how many messages it was given and quotes the first;
- asked to sort a task (the service's own triage prompt), it answers the JSON asked for;
- a message that contains "slowly" is answered at two words a second, so that a run can be caught mid-answer.
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Sequence
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, ToolMessage
from langchain_core.messages.ai import UsageMetadata
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable

_REMEMBER = re.compile(r"remember that my (.+?) is (.+)", re.IGNORECASE | re.DOTALL)
_CONVERT = re.compile(r"convert ([\d.]+) (\w+) to (\w+)", re.IGNORECASE)
_TIME = re.compile(r"\bwhat time\b|\btime is it\b", re.IGNORECASE)


def _tokens(text: object) -> int:
    return len(str(text)) // 4 + 1


class MockChatModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> Runnable[Any, AIMessage]:
        return self.bind(tools=list(tools), **kwargs)

    def _answer(self, messages: list[BaseMessage], tools: list[dict[str, Any]]) -> AIMessage:
        last = messages[-1]
        calls: list[dict[str, Any]] = []
        if "Reply with one JSON object" in str(messages[0].content):
            # The sorting call (runtime/prompts.py): short requests are simple, and a summary says how
            # many earlier messages it was given
            asked = str(last.content)
            request = asked.rsplit("<request>", 1)[-1].split("</request>")[0].split()
            older = asked.split("<earlier_messages>")[-1].split("</earlier_messages>")[0].strip()
            summary = f"Summary of {len(older.splitlines())} earlier messages." if "<earlier" in asked else ""
            category = "simple" if len(request) <= 3 else "standard"
            text = json.dumps({"category": category, "summary": summary})
        elif "You write a memory note" in str(messages[0].content):
            said = str(last.content).split("<conversation>")[-1].split("</conversation>")[0].strip()
            text = f"Memory note of {len(said.splitlines())} messages: {said.splitlines()[0][:80]}"
        elif isinstance(last, ToolMessage):
            text = f"The tool says: {last.content}" + (
                " [1]" if '<passage n="1"' in str(last.content) else ""
            )
        elif (
            isinstance(last, HumanMessage)
            and (wanted := _CONVERT.match(str(last.content)))
            and any(t.get("function", {}).get("name") == "mcp_local_convert_units" for t in tools)
        ):
            text = ""
            calls = [
                {
                    "name": "mcp_local_convert_units",
                    "args": {"value": float(wanted[1]), "from_unit": wanted[2], "to_unit": wanted[3]},
                    "id": f"call-{len(messages)}",
                    "type": "tool_call",
                }
            ]
        elif (
            isinstance(last, HumanMessage)
            and (told := _REMEMBER.match(str(last.content)))
            and any(t.get("function", {}).get("name") == "memory_write" for t in tools)
        ):
            text = ""
            calls = [
                {
                    "name": "memory_write",
                    "args": {"key": told[1].strip().lower().replace(" ", "_"), "value": told[2].strip()},
                    "id": f"call-{len(messages)}",
                    "type": "tool_call",
                }
            ]
        elif (
            isinstance(last, HumanMessage)
            and str(last.content).lower().startswith("look up")
            and any(t.get("function", {}).get("name") == "knowledge_search" for t in tools)
        ):
            text = ""
            calls = [
                {
                    "name": "knowledge_search",
                    "args": {"query": str(last.content)[7:].strip()[:300]},
                    "id": f"call-{len(messages)}",
                    "type": "tool_call",
                }
            ]
        elif (
            isinstance(last, HumanMessage)
            and _TIME.search(str(last.content))
            and any(t.get("function", {}).get("name") == "clock_now" for t in tools)
        ):
            text = ""
            calls = [{"name": "clock_now", "args": {}, "id": f"call-{len(messages)}", "type": "tool_call"}]
        else:
            text = f"Mock answer to: {last.content}"
        read, written = sum(_tokens(m.content) for m in messages), _tokens(text) + 8 * len(calls)
        usage = UsageMetadata(input_tokens=read, output_tokens=written, total_tokens=read + written)
        return AIMessage(content=text, tool_calls=calls, usage_metadata=usage)

    def _generate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> ChatResult:
        return ChatResult(
            generations=[ChatGeneration(message=self._answer(messages, kwargs.get("tools", [])))]
        )

    async def _astream(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> AsyncIterator[ChatGenerationChunk]:
        whole = self._answer(messages, kwargs.get("tools", []))
        words = re.findall(r"\S+\s*", str(whole.content)) or [""]
        sorting = "Reply with one JSON object" in str(messages[0].content)
        slow = (
            not sorting and isinstance(messages[-1], HumanMessage) and "slowly" in str(messages[-1].content)
        )
        for i, word in enumerate(words):
            if slow:
                await asyncio.sleep(0.5)
            final = i == len(words) - 1
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=word,
                    tool_call_chunks=[
                        {
                            "name": c["name"],
                            "args": json.dumps(c["args"]),
                            "id": c["id"],
                            "index": n,
                            "type": "tool_call_chunk",
                        }
                        for n, c in enumerate(whole.tool_calls)
                    ]
                    if final
                    else [],
                    usage_metadata=whole.usage_metadata if final else None,
                )
            )

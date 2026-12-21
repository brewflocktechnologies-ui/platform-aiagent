"""The agent: one explicit state graph of eight nodes (ADR-0001). A model is called in `call_model` only;
every other node is plain code. A node runs again from its start after a crash or an approval, so each one
is written to give the same result the second time.
"""

import asyncio
import re
import time
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Annotated, Any, TypedDict

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    ToolMessage,
)
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import interrupt

from agent_platform.cost import Prices, Unpriced
from agent_platform.models.metering import Meter
from agent_platform.models.router import ModelUnavailable, Router
from agent_platform.observability import metrics, tracing
from agent_platform.observability.logging import log
from agent_platform.persistence import conversations, ledger, memory, runs
from agent_platform.persistence.db import Pool, Unavailable, tenant_transaction
from agent_platform.persistence.ledger import BudgetExceeded
from agent_platform.persistence.runs import LeaseLost
from agent_platform.runtime import prompts
from agent_platform.runtime.lifecycle import Segment
from agent_platform.safety import SECRETS, StreamFilter, sanitise
from agent_platform.spec import AgentSpec
from agent_platform.tools.registry import Tool

TOO_LONG = "Your message is too long for me to read. Please shorten it and send it again."
LIMIT = "I could not finish this within the limits of one request. Please try again with a narrower question."
WITHHELD = "I can't share that."
BUDGET = "I can't answer right now: the usage budget for this workspace has been reached."
APPROVAL_TTL = 24 * 3600.0
PASSAGE_CHARS = 2000


class Cancelled(Exception):
    """A cancel was requested; the run stops at this node boundary."""


class State(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    calls: list[dict[str, Any]]
    model_calls: int
    tool_calls: int
    tokens: int
    retried: bool
    outcome: str
    reason: str
    answer: str
    summary: str
    profile: str
    memory: str
    # Over a soft limit: the rest of the run is answered by the cheapest profile (ADR-0013)
    thrifty: bool
    passages: list[dict[str, Any]]
    sources: list[dict[str, Any]]


@dataclass(frozen=True)
class Deps:
    spec: AgentSpec
    router: Router
    tools: dict[str, Tool]
    segment: Segment
    pool: Pool
    prices: Prices
    budgets: dict[str, Decimal]


def action_hash(tool: str, arguments: Any, segment: Segment, call_id: str) -> str:
    c = segment.claim
    return runs.action_hash(tool, arguments, c.tenant_id, c.conversation_id, c.run_id, call_id)


class NotApproved(Exception):
    """What is about to run is not what a person approved, or its approval was already used."""


def build(deps: Deps) -> StateGraph[State]:
    spec, segment, limits = deps.spec, deps.segment, deps.spec.limits
    granted = {name: deps.tools[name] for name in spec.tools if name in deps.tools}
    limits_now = deps.budgets | {"RUN": limits.max_run_cost}

    async def enter(node: str) -> None:
        replaying, segment.replaying = segment.replaying, False
        if replaying and node == "call_model":
            # An executor died while this step was streaming: what it showed is streamed again
            await segment.emit("message.retracted", {})
        await segment.emit("node.entered", {"node": node})
        if segment.cancel_requested:
            raise Cancelled

    async def precheck(state: State) -> State:
        await enter("precheck")
        last = state["messages"][-1]
        text = str(last.content)
        if len(text) > limits.max_input_chars:
            return {"outcome": "blocked", "answer": TOO_LONG}
        clean = SECRETS.sub("[removed]", text)
        return {"messages": [HumanMessage(content=clean, id=last.id)]} if clean != text else {}

    async def assemble_context(state: State) -> State:
        """Reads what the conversation remembers and, with one call of the cheapest model, sorts the task
        and folds messages that have left the recent window into the summary. That call can only improve
        the answer: when it fails, is refused or says something else, the run goes on without it."""
        await enter("assemble_context")
        c = segment.claim
        async with tenant_transaction(deps.pool, c.tenant_id) as conn:
            summary, older, through = await conversations.unsummarised(
                conn, c.tenant_id, c.conversation_id, limits.history_messages + 1
            )
            known = await memory.facts(conn, c.tenant_id, c.user_id, spec.memory.recall_facts)
            past = await memory.episodes(
                conn, c.tenant_id, c.user_id, spec.memory.recall_episodes, besides=c.conversation_id
            )
            over = await ledger.over_soft(conn, c.tenant_id, c.user_id)
        thrifty = bool(over) and spec.profile != spec.triage_profile
        if thrifty:
            await segment.emit("model.downgraded", {"scopes": over, "profile": spec.triage_profile})
        remembered = SECRETS.sub(
            "[removed]",
            prompts.remembered(
                [(f.key, f.value) for f in known],
                [(e.created_at.date().isoformat(), e.summary) for e in past],
            ),
        )
        if not spec.routing and not older:
            return {"summary": summary, "memory": remembered, "thrifty": thrifty}
        clean = [(role, SECRETS.sub("[removed]", text)[:1500]) for role, text in older]
        prompt = prompts.triage(spec, summary, clean, str(state["messages"][-1].content))
        # Call 0 of the run: the answering calls count from 1
        meter = Meter(segment.write, c, "assemble_context", 0, deps.prices, limits_now)

        async def unseen(_text: str) -> None:
            return None

        try:
            message, _ = await deps.router.stream(spec.triage_profile, prompt, [], 400, unseen, meter)
        except (BudgetExceeded, ModelUnavailable, Unpriced) as error:
            log.warning("triage_skipped", reason=type(error).__name__)
            return {"summary": summary, "memory": remembered, "thrifty": thrifty}
        category, rewritten = prompts.read_triage(message.text, spec)
        if older and rewritten:
            summary = SECRETS.sub("[removed]", rewritten)[:2000]
            async with segment.write() as conn:
                await conversations.summarise(conn, c.tenant_id, c.conversation_id, summary, through)
        profile = spec.routing[category].profile if category else spec.profile
        await segment.emit(
            "task.classified",
            {"category": category, "profile": profile, "summarised": len(older) if rewritten else 0},
        )
        return {"summary": summary, "profile": profile, "memory": remembered, "thrifty": thrifty}

    async def call_model(state: State) -> State:
        await enter("call_model")
        if state.get("model_calls", 0) >= limits.max_model_calls:
            return {"outcome": "limit", "reason": "model call limit", "answer": LIMIT}
        pending, flushed = "", time.monotonic()

        shown = StreamFilter(spec.link_hosts)

        async def on_text(text: str) -> None:
            nonlocal pending, flushed
            pending += shown.feed(text)  # filtered before it is streamed (ADR-0007)
            if time.monotonic() - flushed >= 0.1:  # batched, to bound the writes (ADR-0007)
                await segment.emit("message.delta", {"text": pending})
                pending, flushed = "", time.monotonic()

        call_no = state.get("model_calls", 0) + 1
        meter = Meter(segment.write, segment.claim, "call_model", call_no, deps.prices, limits_now)
        tools = [t.schema() for t in granted.values()]
        prompt, dropped = prompts.fit(
            spec,
            state.get("summary", ""),
            state.get("memory", ""),
            list(state["messages"]),
            tools,
            limits.max_context_tokens,
        )
        if dropped:
            await segment.emit("context.trimmed", {"dropped": dropped, "call": call_no})
        try:
            profile = spec.triage_profile if state.get("thrifty") else state.get("profile", spec.profile)
            message, attempts = await deps.router.stream(
                profile, prompt, tools, limits.max_output_tokens, on_text, meter
            )
        except BudgetExceeded as refused:
            metrics.REFUSED.labels(scope=refused.scope).inc()
            await segment.emit("budget.warning", {"scope": refused.scope, "hard": True})
            return {"outcome": "limit", "reason": f"budget: {refused.scope.lower()}", "answer": BUDGET}
        except (ModelUnavailable, Unpriced) as error:
            return {
                "outcome": "failed",
                "reason": "model unavailable"
                if isinstance(error, ModelUnavailable)
                else "model has no price",
            }
        for scope in sorted(meter.warned):  # over a soft limit: told, not stopped
            await segment.emit("budget.warning", {"scope": scope, "hard": False})
        pending += shown.flush()
        if pending:
            await segment.emit("message.delta", {"text": pending})
        used = (attempts[-1].usage or {}).get("total_tokens", 0)
        return {
            "messages": [message],
            "model_calls": call_no,
            "tokens": state.get("tokens", 0) + used,
            # this call went past a soft limit: the next ones of the run are the cheap ones
            "thrifty": bool(state.get("thrifty") or meter.warned),
        }

    async def tool_policy(state: State) -> State:
        """Decides every call of the model's turn; runs none. Runs again after an approval decision, and
        then takes decision and arguments from the approval rows, not from anything in the resume."""
        await enter("tool_policy")
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)  # noqa: S101
        c = segment.claim
        async with tenant_transaction(deps.pool, c.tenant_id) as conn:
            approvals = await runs.approvals_of(conn, c.tenant_id, c.run_id)
        budget = limits.max_tool_calls - state.get("tool_calls", 0)
        calls: list[dict[str, Any]] = []
        for n, call in enumerate(last.tool_calls):
            decision: dict[str, Any] = {"id": call["id"], "tool": call["name"], "arguments": call["args"]}
            tool, approval = granted.get(call["name"]), approvals.get(str(call["id"]))
            if tool is None:
                decision |= {"decision": "denied", "reason": "unknown tool"}
            elif n >= budget:
                decision |= {"decision": "denied", "reason": "tool call limit"}
            elif tool.approval != "NONE" and approval is None:
                decision |= {"decision": "pending"}
            elif tool.approval != "NONE" and approval is not None and approval["status"] != "APPROVED":
                pending = approval["status"] == "PENDING"
                decision |= (
                    {"decision": "pending"} if pending else {"decision": "denied", "reason": "not approved"}
                )
            if approval is not None and approval["status"] == "APPROVED":
                decision["arguments"] = approval["arguments"]  # the approved ones, edited or not
            if "decision" not in decision or decision["decision"] == "pending":
                try:
                    assert tool is not None  # noqa: S101
                    tool.arguments.model_validate(decision["arguments"])
                except ValueError:  # pydantic's error is one; so is a refusal by an MCP tool's schema
                    decision |= {"decision": "denied", "reason": "invalid arguments"}
            decision.setdefault("decision", "allowed")
            calls.append(decision)

        asking = [d for d in calls if d["decision"] == "pending" and str(d["id"]) not in approvals]
        if asking:
            async with segment.write() as conn:
                for d in asking:
                    digest = action_hash(d["tool"], d["arguments"], segment, str(d["id"]))
                    await runs.request_approval(
                        conn,
                        c,
                        str(d["id"]),
                        d["tool"],
                        d["arguments"],
                        digest,
                        granted[d["tool"]].approval,
                        APPROVAL_TTL,
                    )
                await runs.emit(
                    conn,
                    c.tenant_id,
                    c.conversation_id,
                    c.run_id,
                    "approval.requested",
                    {"calls": [d["id"] for d in asking]},
                )
        return {"calls": calls}

    async def await_approval(_state: State) -> State:
        interrupt("approval")  # the one interrupt; nothing else happens in this node
        return {}

    async def execute_tools(state: State) -> State:
        """The only node that emits tool results: exactly one per call, with an id derived from the call id,
        so a replay overwrites instead of adding."""
        await enter("execute_tools")
        results: list[AnyMessage] = []
        found = list(state.get("passages", []))
        for d in state["calls"]:
            if d["decision"] == "allowed":
                tool = granted[d["tool"]]
                traced = tracing.start("tool", d["tool"], given=d["arguments"])
                try:
                    given = tool.arguments.model_validate(d["arguments"])
                    if tool.transact is not None:
                        # A tool that writes: the stored result, the approval's one use, the change and
                        # its record are one transaction. Run again, this step finds the result
                        call_id = str(d["id"])
                        async with segment.write() as conn:
                            result = await runs.stored_result(conn, segment.claim, call_id)
                            if result is None:
                                digest = action_hash(d["tool"], d["arguments"], segment, call_id)
                                approved = tool.approval == "NONE" or await runs.consume(
                                    conn, segment.claim, call_id, digest
                                )
                                if not approved:
                                    raise NotApproved
                                result = await tool.transact(conn, given)
                                await runs.store_result(
                                    conn, segment.claim, call_id, d["tool"], result, d["arguments"]
                                )
                    else:
                        # ponytail: a tool that reads is simply run again on a replay, and its result
                        # is not stored. Store it too if a read ever costs money or must not repeat
                        assert tool.run is not None  # noqa: S101  a tool has one or the other
                        async with asyncio.timeout(tool.timeout):
                            result = await tool.run(given)
                    if isinstance(result, list):  # passages of the knowledge base
                        numbered = []
                        for p in result:
                            text = SECRETS.sub("[removed]", p.text)[:PASSAGE_CHARS]
                            known = next(
                                (k for k in found if (k["document_id"], k["text"]) == (p.document_id, text)),
                                None,
                            )
                            if known is None:
                                known = {"n": len(found) + 1, "text": text, **asdict(p)} | {"text": text}
                                found.append(known)
                            numbered.append((known["n"], known["document"], text))
                        result = prompts.passages(numbered)
                    content, status = str(result), "success"
                except (LeaseLost, *Unavailable):
                    # Not the tool's failure and not the run's (ADR-0006): a lost lease or a database
                    # away must stop the executor, so that the run is recovered and the step runs again.
                    # Swallowed into a tool result, the model would be told the tool failed, for good.
                    raise
                except Exception as error:
                    content, status = f"The tool failed: {type(error).__name__}", "error"
                traced.end(output=content, error=None if status == "success" else content)
                await segment.emit(
                    "tool.completed", {"call": d["id"], "tool": d["tool"], "ok": status == "success"}
                )
            else:
                content, status = f"Not done: {d['reason']}", "error"
                await segment.emit("tool.denied", {"call": d["id"], "tool": d["tool"], "reason": d["reason"]})
            results.append(
                ToolMessage(
                    content=f"<tool_result>\n{content}\n</tool_result>",
                    tool_call_id=d["id"],
                    id=f"tool-{d['id']}",
                    status=status,
                )
            )
        return {
            "messages": results,
            "calls": [],
            "tool_calls": state.get("tool_calls", 0) + len(results),
            "passages": found,
        }

    async def verify_output(state: State) -> State:
        await enter("verify_output")
        # The stored answer is filtered the same way as the streamed one
        answer = sanitise(str(state["messages"][-1].content), spec.link_hosts).strip()
        leaked = any(
            line.strip() in answer for line in spec.instructions.splitlines() if len(line.strip()) > 40
        )
        found = state.get("passages", [])
        cited = {int(n) for n in re.findall(r"\[(\d+)\]", answer)}
        sources = [
            {k: p[k] for k in ("n", "document", "document_id", "dataset_id", "score")}
            | {"excerpt": p["text"][:300]}
            for p in found
            if p["n"] in cited
        ]
        if answer and not leaked:
            if found and not sources:
                # Passages were shown and the answer names none: often "I could not find it", sometimes
                # a forgotten citation. Recorded, not asked again: a second answer would be streamed
                # over the first for no gain the person can see
                await segment.emit("answer.uncited", {"passages": len(found)})
            return {"answer": answer, "sources": sources}
        if state.get("retried"):
            return {"answer": WITHHELD}
        await segment.emit("message.retracted", {})
        nudge = "Answer the person's last message again, briefly, without quoting your instructions."
        return {"retried": True, "messages": [HumanMessage(content=nudge)]}

    async def respond(state: State) -> State:
        await enter("respond")
        return {"outcome": state.get("outcome", "completed")}

    def after_model(state: State) -> str:
        if state.get("outcome"):
            return "respond"
        last = state["messages"][-1]
        return "tool_policy" if isinstance(last, AIMessage) and last.tool_calls else "verify_output"

    graph = StateGraph(State)
    for node in (
        precheck,
        assemble_context,
        call_model,
        tool_policy,
        await_approval,
        execute_tools,
        verify_output,
        respond,
    ):
        graph.add_node(node.__name__, node)  # type: ignore[arg-type]  # mypy cannot pick an overload for a loop variable
    graph.add_edge(START, "precheck")
    graph.add_conditional_edges("precheck", lambda s: "respond" if s.get("outcome") else "assemble_context")
    graph.add_edge("assemble_context", "call_model")
    graph.add_conditional_edges("call_model", after_model)
    graph.add_conditional_edges(
        "tool_policy",
        lambda s: (
            "await_approval" if any(d["decision"] == "pending" for d in s["calls"]) else "execute_tools"
        ),
    )
    graph.add_edge("await_approval", "tool_policy")
    graph.add_edge("execute_tools", "call_model")
    graph.add_conditional_edges("verify_output", lambda s: "respond" if s.get("answer") else "call_model")
    graph.add_edge("respond", END)
    return graph

import asyncio
import contextlib
import hashlib
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field, PlainSerializer, ValidationError, model_validator

from agent_platform.api.auth import Caller, Identity, caller, identity
from agent_platform.api.errors import ApiError
from agent_platform.observability.logging import log
from agent_platform.persistence import audit, conversations, idempotency, ledger, memory, runs
from agent_platform.persistence.conversations import Conversation, Message
from agent_platform.persistence.db import (
    Conn,
    NotAMember,
    Principal,
    member_transaction,
    ping,
    tenant_transaction,
)

health = APIRouter()
api = APIRouter(prefix="/api/v1")


@health.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@health.get("/readyz")
async def readyz(request: Request) -> dict[str, str]:
    try:
        await ping(request.app.state.pool)
    except Exception:
        raise ApiError(503, "NOT_READY", "The database is not reachable") from None
    return {"status": "ready"}


@asynccontextmanager
async def inside_tenant(
    request: Request, who: Caller, permission: str
) -> AsyncIterator[tuple[Conn, Principal]]:
    """One use case is one tenant transaction. Committed before the response is built."""
    try:
        async with member_transaction(
            request.app.state.pool, who.identity.issuer, who.identity.subject, who.tenant_id
        ) as (conn, principal):
            if permission not in principal.permissions:
                raise ApiError(403, "FORBIDDEN", "Not allowed")
            yield conn, principal
    except NotAMember:
        # The same answer as a missing permission: whether a tenant exists is not revealed
        raise ApiError(403, "FORBIDDEN", "Not allowed") from None


class Me(BaseModel):
    subject: str
    platform_admin: bool


@api.get("/me")
async def me(who: Annotated[Identity, Depends(identity)]) -> Me:
    return Me(subject=who.subject, platform_admin=who.platform_admin)


class NewConversation(BaseModel):
    title: str | None = Field(default=None, max_length=200)


@api.post("/conversations", status_code=201)
async def create_conversation(
    body: NewConversation, request: Request, who: Annotated[Caller, Depends(caller)]
) -> Conversation:
    async with inside_tenant(request, who, "agent.use") as (conn, principal):
        return await conversations.create(conn, principal, body.title)


@api.get("/conversations")
async def list_conversations(request: Request, who: Annotated[Caller, Depends(caller)]) -> list[Conversation]:
    async with inside_tenant(request, who, "agent.use") as (conn, principal):
        return await conversations.list_own(conn, principal)


NOT_FOUND = ApiError(404, "NOT_FOUND", "Not found")


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)


class Started(BaseModel):
    run_id: UUID


@api.post("/conversations/{conversation_id}/messages", status_code=202)
async def send_message(
    conversation_id: UUID,
    body: NewMessage,
    request: Request,
    who: Annotated[Caller, Depends(caller)],
    idempotency_key: Annotated[str | None, Header(min_length=8, max_length=128)] = None,
) -> Started:
    """Stores the message and queues its run. The answer arrives on the event stream. Sent again with the
    same `Idempotency-Key`, it answers with the run the first one started and starts nothing."""
    settings = request.app.state.settings
    limits = (settings.rate_user_per_minute, settings.rate_tenant_per_minute)
    asked = hashlib.sha256(f"{conversation_id}\n{body.text}".encode()).hexdigest()
    try:
        async with inside_tenant(request, who, "agent.use") as (conn, principal):
            if idempotency_key and (first := await idempotency.seen(conn, principal, idempotency_key, asked)):
                return Started(run_id=first)
            run_id = await runs.start(
                conn, principal, conversation_id, body.text, settings.tenant_run_cap, per_minute=limits
            )
            if idempotency_key and run_id:
                await idempotency.record(conn, principal, idempotency_key, asked, run_id)
    except idempotency.KeyReused:
        raise ApiError(
            422, "IDEMPOTENCY_KEY_REUSED", "This Idempotency-Key was used for a different request"
        ) from None
    except runs.RateLimited:
        raise ApiError(429, "RATE_LIMITED", "Too many messages in a minute; try again shortly", 60) from None
    except runs.ConversationBusy:
        raise ApiError(409, "CONVERSATION_BUSY", "The previous message is still being answered") from None
    except runs.TooManyRuns:
        raise ApiError(
            429, "TOO_MANY_RUNS", "Too many requests are being answered; try again shortly"
        ) from None
    if run_id is None:
        raise NOT_FOUND
    # Committed above. If this instance is full, the run's work row lets any instance take it
    await request.app.state.runs.kick(principal.tenant_id, run_id)
    return Started(run_id=run_id)


@api.get("/conversations/{conversation_id}/messages")
async def list_messages(
    conversation_id: UUID, request: Request, who: Annotated[Caller, Depends(caller)]
) -> list[Message]:
    async with inside_tenant(request, who, "agent.use") as (conn, principal):
        found = await conversations.messages(conn, principal, conversation_id)
    if found is None:
        raise NOT_FOUND
    return found


@api.get("/approvals")
async def list_approvals(request: Request, who: Annotated[Caller, Depends(caller)]) -> list[runs.Approval]:
    """What waits for the caller's decision: their own confirmations, and, with the permission to
    approve, the actions other people of the tenant asked for."""
    async with inside_tenant(request, who, "agent.use") as (conn, principal):
        return await runs.pending_approvals(conn, principal)


class Decision(BaseModel):
    decision: Literal["approve", "reject"]
    # Approve a changed call instead of the one asked for. It is checked like any call of the tool
    arguments: dict[str, Any] | None = None

    @model_validator(mode="after")
    def only_an_approval_is_edited(self) -> Self:
        if self.decision == "reject" and self.arguments is not None:
            raise ValueError("a rejection takes no arguments")
        return self


class Decided(BaseModel):
    status: Literal["APPROVED", "REJECTED"]


@api.post("/approvals/{approval_id}/decision")
async def decide_approval(
    approval_id: UUID, body: Decision, request: Request, who: Annotated[Caller, Depends(caller)]
) -> Decided:
    """One decision per approval: the first one counts, a second is refused, as is one after expiry or
    after the run was cancelled."""
    status: Literal["APPROVED", "REJECTED"] = "APPROVED" if body.decision == "approve" else "REJECTED"
    try:
        async with inside_tenant(request, who, "agent.use") as (conn, principal):
            asked = await runs.approval_for(conn, principal, approval_id)
            if asked is None:
                raise NOT_FOUND
            if body.arguments is not None:
                shape = request.app.state.agent.arguments(asked.tool)
                try:
                    assert shape is not None  # noqa: S101  an approval is only made for a known tool
                    shape.model_validate(body.arguments)
                except ValidationError, AssertionError:
                    raise ApiError(
                        422, "INVALID_ARGUMENTS", "The changed values are not valid for this action"
                    ) from None
            await runs.decide_as(conn, principal, asked, status, body.arguments)
    except runs.AlreadyDecided:
        raise ApiError(
            409, "ALREADY_DECIDED", "This was already decided, has expired or was cancelled"
        ) from None
    # Committed. The run resumes when none of its approvals is left open; any instance may take it
    await request.app.state.runs.kick(principal.tenant_id, asked.run_id)
    return Decided(status=status)


class Closed(BaseModel):
    status: str
    # The run that writes what is remembered of the conversation, when there is one
    run_id: UUID | None


@api.post("/conversations/{conversation_id}/close")
async def close_conversation(
    conversation_id: UUID, request: Request, who: Annotated[Caller, Depends(caller)]
) -> Closed:
    """Ends a conversation: it takes no further message. Closing a closed one changes nothing."""
    remember = request.app.state.spec.memory.episodes
    try:
        async with inside_tenant(request, who, "agent.use") as (conn, principal):
            closed = await runs.close(conn, principal, conversation_id, remember)
    except runs.ConversationBusy:
        raise ApiError(409, "CONVERSATION_BUSY", "The previous message is still being answered") from None
    if closed is None:
        raise NOT_FOUND
    if closed[0] is not None:
        await request.app.state.runs.kick(principal.tenant_id, closed[0])
    return Closed(status="CLOSED", run_id=closed[0])


class Remembered(BaseModel):
    facts: list[memory.Fact]
    episodes: list[memory.Episode]


@api.get("/memory")
async def list_memory(request: Request, who: Annotated[Caller, Depends(caller)]) -> Remembered:
    """Everything remembered about the caller in this tenant."""
    async with inside_tenant(request, who, "agent.use") as (conn, p):
        return Remembered(
            facts=await memory.facts(conn, p.tenant_id, p.user_id),
            episodes=await memory.episodes(conn, p.tenant_id, p.user_id),
        )


@api.delete("/memory", status_code=204)
async def forget_me(request: Request, who: Annotated[Caller, Depends(caller)]) -> None:
    async with inside_tenant(request, who, "agent.use") as (conn, p):
        gone = await memory.forget(conn, p.tenant_id, p.user_id)
        await audit.record(conn, p.tenant_id, p.user_id, "memory.erased", "user", p.user_id, rows=gone)


@api.delete("/memory/facts/{fact_id}", status_code=204)
async def delete_fact(fact_id: UUID, request: Request, who: Annotated[Caller, Depends(caller)]) -> None:
    """Erases the fact and every earlier value of it."""
    async with inside_tenant(request, who, "agent.use") as (conn, p):
        found = await memory.delete_fact(conn, p.tenant_id, p.user_id, fact_id)
    if not found:
        raise NOT_FOUND


@api.delete("/memory/episodes/{episode_id}", status_code=204)
async def delete_episode(episode_id: UUID, request: Request, who: Annotated[Caller, Depends(caller)]) -> None:
    async with inside_tenant(request, who, "agent.use") as (conn, p):
        found = await memory.delete_episode(conn, p.tenant_id, p.user_id, episode_id)
    if not found:
        raise NOT_FOUND


@api.delete("/admin/users/{user_id}/memory", status_code=204)
async def forget_user(user_id: UUID, request: Request, who: Annotated[Caller, Depends(caller)]) -> None:
    """A tenant's administrator erases what is remembered about one of its people. The same answer
    whether or not there was anything: it does not say who exists."""
    async with inside_tenant(request, who, "agent.admin") as (conn, p):
        gone = await memory.forget(conn, p.tenant_id, user_id)
        await audit.record(conn, p.tenant_id, p.user_id, "memory.erased", "user", user_id, rows=gone)
    log.info("memory_erased", by=str(p.user_id), rows=gone)


@api.get("/admin/audit")
async def read_audit(
    request: Request,
    who: Annotated[Caller, Depends(caller)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[audit.Event]:
    """The tenant's latest recorded actions, newest first."""
    async with inside_tenant(request, who, "agent.admin") as (conn, p):
        return await audit.recent(conn, p.tenant_id, limit)


class RunStatus(BaseModel):
    status: str


@api.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: UUID, request: Request, who: Annotated[Caller, Depends(caller)]) -> RunStatus:
    async with inside_tenant(request, who, "agent.use") as (conn, principal):
        status = await runs.cancel(conn, principal.tenant_id, run_id, principal.user_id)
    if status is None:
        raise NOT_FOUND
    return RunStatus(status=status)


async def _owner(
    conversation_id: UUID, request: Request, who: Annotated[Caller, Depends(caller)]
) -> Principal:
    """Decided before the stream starts, so a refusal is an ordinary error response."""
    async with inside_tenant(request, who, "agent.use") as (conn, principal):
        found = await conversations.messages(conn, principal, conversation_id, limit=0)
    if found is None:
        raise NOT_FOUND
    return principal


@api.get("/conversations/{conversation_id}/events", response_class=EventSourceResponse)
async def events(
    conversation_id: UUID,
    request: Request,
    owner: Annotated[Principal, Depends(_owner)],
    last_event_id: Annotated[int, Header()] = 0,
) -> AsyncIterator[Any]:
    """Server-sent events read from stored rows (ADR-0007): any instance serves any run, and a reconnect
    with Last-Event-ID replays what was missed. The stream holds no state and no transaction."""
    after = last_event_id
    # Ends after a while so that membership is checked again when the browser reconnects by itself
    until = time.monotonic() + request.app.state.settings.stream_seconds
    with request.app.state.listener.watch(conversation_id) as changed:
        while time.monotonic() < until and not await request.is_disconnected():
            changed.clear()  # before reading: an event written during the read sets it again
            async with tenant_transaction(request.app.state.pool, owner.tenant_id) as conn:
                rows = await runs.events_after(conn, owner.tenant_id, conversation_id, after)
            for row in rows:
                after = row["id"]
                yield ServerSentEvent(data=row["payload"], event=row["type"], id=str(after))
            if not rows:
                # Woken by the writer's notification; the timeout covers a lost one
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(changed.wait(), 1)


# --- budgets (ADR-0013) -------------------------------------------------------------------------------------


class NewLimit(BaseModel):
    """US dollars per UTC day. The hard limit refuses model calls; the soft one only warns."""

    hard_limit: Decimal = Field(ge=0, max_digits=18, decimal_places=8)
    soft_limit: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=8)
    user_id: UUID | None = None

    @model_validator(mode="after")
    def _soft_below_hard(self) -> Self:
        if self.soft_limit is not None and self.soft_limit > self.hard_limit:
            raise ValueError("soft_limit must not exceed hard_limit")
        return self


# Plain digits: a stored zero would otherwise read "0E-8"
Money = Annotated[Decimal, PlainSerializer(lambda d: format(d, "f"), return_type=str)]


class LimitInEffect(BaseModel):
    soft_limit: Money | None
    hard_limit: Money
    own: bool


class Budgets(BaseModel):
    tenant: LimitInEffect
    user: LimitInEffect
    spent_today: Money
    on_hold: Money


class Used(BaseModel):
    day: date
    model: str
    status: str
    calls: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cost: Money


class UsedBy(BaseModel):
    user_id: UUID
    runs: int
    calls: int
    cost: Money


class Costs(BaseModel):
    """What the tenant's model calls cost. `projected_today` is today's spending carried to the end of the
    UTC day at the same rate: arithmetic, not a forecast."""

    days: int
    by_day: list[Used]
    by_person: list[UsedBy]
    spent_today: Money
    projected_today: Money
    hard_limit: Money
    over_limit_projected: bool


@api.get("/admin/costs")
async def read_costs(
    request: Request,
    who: Annotated[Caller, Depends(caller)],
    days: Annotated[int, Query(ge=1, le=90)] = 7,
) -> Costs:
    """Model calls of the last days, per day, model and outcome, and per person; today against the limit."""
    async with inside_tenant(request, who, "agent.admin") as (conn, p):
        by_day, by_person = await ledger.report(conn, p.tenant_id, days)
        spent, _ = await ledger.used_today(conn, p.tenant_id)
        own = await ledger.limits(conn, p.tenant_id, None)
    hard = own.get("TENANT", (None, request.app.state.settings.tenant_daily_budget))[1]
    now = datetime.now(UTC)
    # ponytail: in the first hour the rate is taken over a whole hour, or one early call projects a fortune
    elapsed = max(now.hour * 3600 + now.minute * 60 + now.second, 3600)
    projected = (spent * 86400 / elapsed).quantize(Decimal("0.00000001"))
    return Costs(
        days=days,
        by_day=[Used.model_validate(row) for row in by_day],
        by_person=[UsedBy.model_validate(row) for row in by_person],
        spent_today=spent,
        projected_today=projected,
        hard_limit=hard,
        over_limit_projected=projected > hard,
    )


@api.get("/admin/budgets")
async def read_budgets(request: Request, who: Annotated[Caller, Depends(caller)]) -> Budgets:
    """The limits in effect for the tenant and for each of its people, and what the tenant used today."""
    defaults = request.app.state.settings
    async with inside_tenant(request, who, "agent.admin") as (conn, principal):
        own = await ledger.limits(conn, principal.tenant_id, None)
        spent, held = await ledger.used_today(conn, principal.tenant_id)

    def effective(scope: str, default: Decimal) -> LimitInEffect:
        soft, hard = own.get(scope, (None, default))
        return LimitInEffect(soft_limit=soft, hard_limit=hard, own=scope in own)

    return Budgets(
        tenant=effective("TENANT", defaults.tenant_daily_budget),
        user=effective("USER", defaults.user_daily_budget),
        spent_today=spent,
        on_hold=held,
    )


@api.put("/admin/budgets/user", status_code=204)
async def set_user_budget(body: NewLimit, request: Request, who: Annotated[Caller, Depends(caller)]) -> None:
    """A tenant's administrator sets what one person, or every person, of the tenant may use per day. It
    cannot raise what the tenant as a whole may use. The service cannot see who the tenant's people are: a
    limit for an id that is nobody's is stored and never applies."""
    async with inside_tenant(request, who, "agent.admin") as (conn, principal):
        done = await ledger.set_limit(
            conn,
            principal.tenant_id,
            "USER",
            body.user_id,
            body.soft_limit,
            body.hard_limit,
            str(principal.user_id),
        )
        if done:
            await audit.record(
                conn,
                principal.tenant_id,
                principal.user_id,
                "budget.changed",
                "user" if body.user_id else "tenant",
                body.user_id,
                scope="USER",
                hard_limit=str(body.hard_limit),
            )
    if not done:
        raise NOT_FOUND
    log.info("budget_changed", scope="USER", tenant_id=str(principal.tenant_id), by=str(principal.user_id))


@api.put("/admin/tenants/{tenant_id}/budget", status_code=204)
async def set_tenant_budget(
    tenant_id: UUID, body: NewLimit, request: Request, who: Annotated[Identity, Depends(identity)]
) -> None:
    """The platform's administrator sets what a tenant may use per day. Not a tenant's own decision."""
    if not who.platform_admin or body.user_id is not None:
        raise ApiError(403, "FORBIDDEN", "Not allowed")
    async with tenant_transaction(request.app.state.pool, tenant_id) as conn:
        done = await ledger.set_limit(
            conn, tenant_id, "TENANT", None, body.soft_limit, body.hard_limit, who.subject
        )
        if done:
            # The platform's administrator need not be a person this service knows: named in the details
            await audit.record(
                conn,
                tenant_id,
                None,
                "budget.changed",
                "tenant",
                tenant_id,
                scope="TENANT",
                hard_limit=str(body.hard_limit),
                by=who.subject,
            )
    if not done:
        raise NOT_FOUND
    log.info("budget_changed", scope="TENANT", tenant_id=str(tenant_id), by=who.subject)

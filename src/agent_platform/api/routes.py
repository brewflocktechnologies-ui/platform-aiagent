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
from pydantic import BaseModel, Field, PlainSerializer, SecretStr, ValidationError, model_validator

from agent_platform.api.auth import Caller, Identity, caller, identity
from agent_platform.api.errors import ApiError
from agent_platform.models.vault import Vault, VaultUnavailable
from agent_platform.observability import tracing
from agent_platform.observability.logging import log
from agent_platform.persistence import (
    agents,
    audit,
    conversations,
    credentials,
    idempotency,
    ledger,
    memory,
    overview,
    runs,
)
from agent_platform.persistence.conversations import Conversation, Message
from agent_platform.persistence.db import (
    Conn,
    NotAMember,
    Principal,
    member_transaction,
    ping,
    tenant_transaction,
)
from agent_platform.runtime import validate
from agent_platform.spec import Definition, digest_of

health = APIRouter()


class Problem(BaseModel):
    """How every refusal is answered (RFC 9457, `application/problem+json`). `code` is stable."""

    type: str
    title: str
    status: int
    code: str
    request_id: str | None
    # Only where the request was understood and a field of it is wrong: the rule, never the value
    errors: list[dict[str, Any]] | None = None


_REFUSALS: dict[int | str, dict[str, Any]] = {
    status: {"model": Problem, "description": what, "content": {"application/problem+json": {}}}
    for status, what in {
        400: "The request is not valid",
        401: "No token, or one that is not accepted",
        403: "Not a member of the tenant, or without the permission",
        404: "Not there, for this tenant",
        409: "Not in the state the request needs",
        422: "A definition that cannot be published: `errors` says why, field by field",
        429: "Too many requests, or a budget is used up",
    }.items()
}
api = APIRouter(prefix="/api/v1", responses=_REFUSALS)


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


Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,62}$")]


class NewConversation(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    # Which agent answers: one of `GET /agents`. Left out: the agent this release ships with
    agent: Slug | None = None


@api.post("/conversations", status_code=201)
async def create_conversation(
    body: NewConversation, request: Request, who: Annotated[Caller, Depends(caller)]
) -> Conversation:
    """A conversation belongs to one agent from its first message to its last."""
    async with inside_tenant(request, who, "agent.use") as (conn, principal):
        agent_id = None
        if body.agent is not None and body.agent != request.app.state.builtin.name:
            agent_id = await agents.usable(conn, principal.tenant_id, body.agent)
            if agent_id is None:
                raise ApiError(422, "AGENT_NOT_AVAILABLE", "No such agent, or it is not published")
        return await conversations.create(conn, principal, body.title, agent_id)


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
    if not settings.runs_enabled:
        # The stop for the whole release: nothing is stored, so nothing waits to be answered later
        raise ApiError(503, "RUNS_DISABLED", "Answering is switched off for now; try again later")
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
    remember = request.app.state.builtin.memory.episodes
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


# One way to page every list (found by review: each had its own, or none). A list by time, newest first,
# takes `before` and `before_id`: the `created_at` and `id` of the last item of the page before. A list by
# name or number takes the last name (`after`) or number (`before`). `limit` everywhere.
Limit = Annotated[int, Query(ge=1, le=500)]


def _cursor(before: datetime | None, before_id: UUID | None) -> None:
    if before_id is not None and before is None:  # half a cursor would silently be page one again
        raise ApiError(400, "INVALID_REQUEST", "The request is not valid")


@api.get("/admin/audit")
async def read_audit(
    request: Request,
    who: Annotated[Caller, Depends(caller)],
    limit: Limit = 100,
    before: datetime | None = None,
    before_id: UUID | None = None,
) -> list[audit.Event]:
    """The tenant's latest recorded actions, newest first."""
    async with inside_tenant(request, who, "agent.admin") as (conn, p):
        _cursor(before, before_id)
        return await audit.recent(conn, p.tenant_id, limit, before, before_id)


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
    # True: answered with the tenant's own provider key, which the provider bills to the tenant. `cost` is
    # then what it would have cost at our prices, and it counts against the limits like any other
    own_key: bool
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


# --- agents (ADR-0020) ------------------------------------------------------------------------------------


class AgentView(BaseModel):
    """An agent a conversation can be started with."""

    slug: str
    name: str
    description: str | None
    status: str
    # The agent this release ships with: it can be cloned, not changed
    builtin: bool
    # The version that answers new messages. None: not published yet
    production_version: int | None


class AgentDetail(AgentView):
    id: UUID | None
    parent_agent_id: UUID | None
    draft: dict[str, Any] | None
    draft_updated_at: datetime | None
    aliases: dict[str, int]


class NewAgent(BaseModel):
    slug: Slug
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    # The first draft. Checked for its shape here, and against what the release offers when published
    definition: dict[str, Any] | None = None


class AgentChanges(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    definition: dict[str, Any] | None = None
    # `draft_updated_at` as it was read: the change is refused when somebody saved the draft since
    unchanged_since: datetime | None = None


class Clone(BaseModel):
    slug: Slug
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class ToCheck(BaseModel):
    definition: dict[str, Any]


class Checked(BaseModel):
    valid: bool
    problems: list[validate.Problem]


class Publication(BaseModel):
    changelog: str | None = Field(default=None, max_length=2000)


class Pointer(BaseModel):
    version: int = Field(gt=0)


Alias = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,30}$")]
BUILTIN = ApiError(409, "BUILTIN_AGENT", "The agent of the release cannot be changed: clone it")
SLUG_TAKEN = ApiError(409, "SLUG_TAKEN", "There is already an agent of that name")
# Instructions are at most 8000 characters; this bounds everything else a draft can carry
DRAFT_BYTES = 32_000


def _builtin(request: Request) -> AgentDetail:
    spec = request.app.state.builtin
    return AgentDetail(
        id=None,
        slug=spec.name,
        name=spec.name.capitalize(),
        description="The agent this release ships with",
        status="ACTIVE",
        builtin=True,
        production_version=spec.version,
        parent_agent_id=None,
        draft=None,
        draft_updated_at=None,
        aliases={agents.PRODUCTION: spec.version},
    )


def _draft(request: Request, definition: dict[str, Any]) -> dict[str, Any]:
    """A draft is kept only in the shape of a definition, so that what is stored is bounded. Whether it
    may be published is asked when it is."""
    parsed, problems = validate.check(definition, request.app.state.offer)
    if parsed is None:
        raise ApiError(
            422,
            "INVALID_DEFINITION",
            "The definition is not valid",
            errors=[p.model_dump() for p in problems],
        )
    stored = parsed.stored()
    if len(str(stored)) > DRAFT_BYTES:
        raise ApiError(422, "INVALID_DEFINITION", "The definition is too large")
    return stored


def _view(found: agents.Agent) -> AgentView:
    return AgentView(**found.model_dump(include=set(AgentView.model_fields) - {"builtin"}), builtin=False)


def _detail(found: agents.Detail) -> AgentDetail:
    return AgentDetail(**found.model_dump(), builtin=False)


@api.get("/agents")
async def list_agents(request: Request, who: Annotated[Caller, Depends(caller)]) -> list[AgentView]:
    """The agents a conversation can be started with: the one of the release, and the tenant's own that
    are published."""
    async with inside_tenant(request, who, "agent.use") as (conn, principal):
        own = await agents.list_for(conn, principal.tenant_id)
    shipped = AgentView(**_builtin(request).model_dump(include=set(AgentView.model_fields)))
    return [shipped, *(_view(a) for a in own if a.production_version is not None)]


@api.get("/admin/agents")
async def manage_agents(
    request: Request,
    who: Annotated[Caller, Depends(caller)],
    limit: Limit = 200,
    after: Slug | None = None,
) -> list[AgentView]:
    """Every agent of the tenant by name, unpublished and archived ones included. The agent of the
    release comes first, on the first page only. For the next page, `after` is the last `slug`."""
    async with inside_tenant(request, who, "agent.admin") as (conn, principal):
        own = await agents.list_for(conn, principal.tenant_id, True, limit, after)
    if after is not None:
        return [_view(a) for a in own]
    shipped = AgentView(**_builtin(request).model_dump(include=set(AgentView.model_fields)))
    return [shipped, *(_view(a) for a in own)]


@api.post("/admin/agents", status_code=201)
async def create_agent(
    body: NewAgent, request: Request, who: Annotated[Caller, Depends(caller)]
) -> AgentDetail:
    """A new agent of the tenant, as a draft. It answers nobody until it is published."""
    try:
        async with inside_tenant(request, who, "agent.admin") as (conn, principal):
            # Inside, so after the permission: a member is told only that they may not (T24), never what
            # is wrong with what they sent. Checking a definition reads nothing and calls nothing
            draft = _draft(request, body.definition) if body.definition is not None else None
            if body.slug == request.app.state.builtin.name:
                raise SLUG_TAKEN
            return _detail(
                await agents.create(conn, principal, body.slug, body.name, body.description, draft)
            )
    except agents.SlugTaken:
        raise SLUG_TAKEN from None


@api.post("/admin/agents/validate")
async def validate_agent(body: ToCheck, request: Request, who: Annotated[Caller, Depends(caller)]) -> Checked:
    """Whether a definition could be published, and everything that stops it. Nothing is stored."""
    async with inside_tenant(request, who, "agent.admin"):
        pass
    _, problems = validate.check(body.definition, request.app.state.offer)
    return Checked(valid=not problems, problems=problems)


@api.get("/admin/agents/{slug}")
async def read_agent(slug: Slug, request: Request, who: Annotated[Caller, Depends(caller)]) -> AgentDetail:
    async with inside_tenant(request, who, "agent.admin") as (conn, principal):
        found = await agents.get(conn, principal.tenant_id, slug)
    if slug == request.app.state.builtin.name:
        return _builtin(request)
    if found is None:
        raise NOT_FOUND
    return _detail(found)


@api.patch("/admin/agents/{slug}")
async def change_agent(
    slug: Slug, body: AgentChanges, request: Request, who: Annotated[Caller, Depends(caller)]
) -> AgentDetail:
    """Changes the name, the description or the draft. Nothing a person talks to changes until the draft
    is published."""
    changes = body.model_dump(exclude_unset=True, include={"name", "description"})
    try:
        async with inside_tenant(request, who, "agent.admin") as (conn, principal):
            if body.definition is not None:  # after the permission, as in create_agent
                changes["draft"] = _draft(request, body.definition)
            if slug == request.app.state.builtin.name:
                raise BUILTIN
            saved = await agents.save(conn, principal, slug, changes, body.unchanged_since)
    except agents.DraftChanged:
        raise ApiError(
            409, "DRAFT_CHANGED", "The draft was saved by somebody else since you read it"
        ) from None
    if saved is None:
        raise NOT_FOUND
    return _detail(saved)


@api.post("/admin/agents/{slug}/clone", status_code=201)
async def clone_agent(
    slug: Slug, body: Clone, request: Request, who: Annotated[Caller, Depends(caller)]
) -> AgentDetail:
    """A new agent whose draft is what the given one answers with now: the way to a specialised agent."""
    builtin = request.app.state.builtin
    try:
        async with inside_tenant(request, who, "agent.admin") as (conn, principal):
            if body.slug == builtin.name:
                raise SLUG_TAKEN
            if slug == builtin.name:
                source, parent = builtin.stored(), None
            else:
                origin = await agents.get(conn, principal.tenant_id, slug)
                number = origin.production_version if origin else None
                if origin is None or number is None:
                    raise NOT_FOUND
                frozen = await agents.version(conn, principal.tenant_id, slug, number)
                assert frozen is not None  # noqa: S101  the alias points at it
                source, parent = frozen.definition, origin.id
            made = await agents.create(
                conn, principal, body.slug, body.name, body.description, source, parent
            )
            return _detail(made)
    except agents.SlugTaken:
        raise SLUG_TAKEN from None


@api.post("/admin/agents/{slug}/publish", status_code=201)
async def publish_agent(
    slug: Slug, body: Publication, request: Request, who: Annotated[Caller, Depends(caller)]
) -> agents.Version:
    """Freezes the draft as the next version and makes it the one that answers new messages. A run already
    queued or under way keeps the version it started with."""
    try:
        async with inside_tenant(request, who, "agent.admin") as (conn, principal):
            if slug == request.app.state.builtin.name:
                raise BUILTIN
            found = await agents.get(conn, principal.tenant_id, slug, lock=True)
            if found is None:
                raise NOT_FOUND
            if found.draft is None:
                raise agents.NothingToPublish
            parsed, problems = validate.check(found.draft, request.app.state.offer)
            if parsed is None or problems:
                raise ApiError(
                    422,
                    "INVALID_DEFINITION",
                    "The draft cannot be published",
                    errors=[p.model_dump() for p in problems],
                )
            stored = parsed.stored()
            made = await agents.publish(conn, principal, slug, stored, digest_of(stored), body.changelog)
    except agents.NothingToPublish:
        raise ApiError(409, "NOTHING_TO_PUBLISH", "There is no draft, or it is already published") from None
    assert made is not None  # noqa: S101  the agent was found and locked above
    log.info("agent_published", slug=slug, version=made.version, by=str(principal.user_id))
    return made


@api.get("/admin/agents/{slug}/versions")
async def list_versions(
    slug: Slug,
    request: Request,
    who: Annotated[Caller, Depends(caller)],
    limit: Limit = 200,
    before: Annotated[int | None, Query(ge=1)] = None,
) -> list[agents.Version]:
    """An agent's published versions, newest first. For the next page, `before` is the last `version`."""
    async with inside_tenant(request, who, "agent.admin") as (conn, principal):
        found = await agents.versions(conn, principal.tenant_id, slug, limit, before)
    if slug == request.app.state.builtin.name:
        return [] if before is not None else [_shipped_version(request)]  # it has the one
    if found is None:
        raise NOT_FOUND
    return found


def _shipped_version(request: Request) -> agents.VersionDetail:
    spec = request.app.state.builtin
    return agents.VersionDetail(
        version=spec.version,
        digest=spec.digest,
        changelog=None,
        created_by="release",
        created_at=request.app.state.started,
        definition=spec.stored(),
    )


@api.get("/admin/agents/{slug}/versions/{number}")
async def read_version(
    slug: Slug, number: int, request: Request, who: Annotated[Caller, Depends(caller)]
) -> agents.VersionDetail:
    """A published definition, as the runs of that version were answered with it."""
    async with inside_tenant(request, who, "agent.admin") as (conn, principal):
        found = await agents.version(conn, principal.tenant_id, slug, number)
    shipped = request.app.state.builtin
    if slug == shipped.name and number == shipped.version:
        return _shipped_version(request)
    if found is None:
        raise NOT_FOUND
    return found


@api.put("/admin/agents/{slug}/aliases/{alias}", status_code=204)
async def point_alias(
    slug: Slug, alias: Alias, body: Pointer, request: Request, who: Annotated[Caller, Depends(caller)]
) -> None:
    """Points an alias at a version. `production` is the version that answers new messages: pointing it
    at an earlier version undoes a publication."""
    async with inside_tenant(request, who, "agent.admin") as (conn, principal):
        if slug == request.app.state.builtin.name:
            raise BUILTIN
        moved = await agents.set_alias(conn, principal, slug, alias, body.version)
    if not moved:
        raise NOT_FOUND
    log.info("agent_alias_moved", slug=slug, alias=alias, version=body.version, by=str(principal.user_id))


@api.post("/admin/agents/{slug}/archive", status_code=204)
async def archive_agent(slug: Slug, request: Request, who: Annotated[Caller, Depends(caller)]) -> None:
    """No new conversation is started with an archived agent. Conversations under way go on."""
    async with inside_tenant(request, who, "agent.admin") as (conn, principal):
        if slug == request.app.state.builtin.name:
            raise BUILTIN
        gone = await agents.archive(conn, principal, slug)
    if not gone:
        raise NOT_FOUND


class Profile(BaseModel):
    name: str
    # Tried in this order: the next answers when the one before cannot
    models: list[str]


class Catalogue(BaseModel):
    """What an agent of this release can be made of: the only values a definition may name."""

    tools: list[validate.ToolInfo]
    profiles: list[Profile]
    # The most a definition may ask for, by the name of the limit
    ceilings: dict[str, str]
    approvals: list[str]
    # The JSON Schema of a definition: what a form for one is built from, and what `definition` and
    # `draft` are in every other route, where they are described only as an object
    definition_schema: dict[str, Any]
    # Model -> what it is known to do (true, false, or null for never tried). A definition is refused
    # when a model of its profiles is not `true` for what it asks, so a form can say so before it is sent
    capabilities: dict[str, dict[str, bool | int | None]]


@api.get("/admin/catalogue")
async def read_catalogue(request: Request, who: Annotated[Caller, Depends(caller)]) -> Catalogue:
    """The tools, model profiles and upper limits a definition is checked against when it is published."""
    async with inside_tenant(request, who, "agent.admin"):
        pass
    offer: validate.Offer = request.app.state.offer
    return Catalogue(
        tools=sorted(offer.tools.values(), key=lambda tool: tool.name),
        profiles=[Profile(name=name, models=models) for name, models in sorted(offer.profiles.items())],
        ceilings={name: str(most) for name, most in validate.ceilings(offer).items()},
        approvals=list(validate.STRICTNESS),
        definition_schema=Definition.model_json_schema(),
        capabilities={
            model: dict(known)
            for model, known in sorted(offer.capabilities.items())
            if any(model in models for models in offer.profiles.values())
        },
    )


# --- a tenant's own provider keys (ADR-0024) ----------------------------------------------------------------

KEYS_OFF = ApiError(
    409, "MODEL_CREDENTIALS_OFF", "This installation does not take a tenant's own provider keys"
)
NO_PROVIDER = ApiError(404, "UNKNOWN_PROVIDER", "No model of that provider is offered")
NOT_KEPT = ApiError(
    502,
    "KEY_NOT_KEPT",
    "The model gateway did not answer. The change may be half done: send the request again",
)
Provider = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]


class ProviderKey(BaseModel):
    # Sent once and never returned: only its last four characters are kept here
    key: SecretStr = Field(min_length=8, max_length=512)


class Credentials(BaseModel):
    # False: this installation uses its own keys only, and PUT answers 409
    enabled: bool
    providers: list[str]
    credentials: list[credentials.Credential]
    # provider -> its models in this release, and -> those the gateway holds this tenant's key for. A
    # recorded provider with fewer held than offered has a model added since the key was given: send the
    # key again. A provider held and not recorded is a removal that did not finish: send the DELETE again.
    # `held` is None when the gateway did not answer
    offered: dict[str, list[str]]
    held: dict[str, list[str]] | None


def _vault(request: Request, provider: str | None = None) -> Vault:
    vault: Vault | None = request.app.state.vault
    if vault is None:
        raise KEYS_OFF
    if provider is not None and provider not in vault.providers:
        raise NO_PROVIDER
    return vault


@api.get("/admin/model-credentials")
async def list_model_credentials(request: Request, who: Annotated[Caller, Depends(caller)]) -> Credentials:
    """Which providers answer this tenant with the tenant's own key. A key itself is never returned."""
    async with inside_tenant(request, who, "agent.admin") as (conn, principal):
        kept = await credentials.list_for(conn, principal.tenant_id)
    vault: Vault | None = request.app.state.vault
    held: dict[str, list[str]] | None = None
    if vault is not None:
        try:
            held = await vault.held(principal.tenant_id)  # after the transaction: another service
        except VaultUnavailable as error:
            log.warning("model_credentials_not_read", reason=str(error))
    return Credentials(
        enabled=vault is not None,
        providers=sorted(vault.providers) if vault else [],
        credentials=kept,
        offered=vault.offered if vault else {},
        held=held,
    )


@api.put("/admin/model-credentials/{provider}")
async def set_model_credential(
    provider: Provider, body: ProviderKey, request: Request, who: Annotated[Caller, Depends(caller)]
) -> credentials.Credential:
    """The tenant's own key for a provider, replacing the one before. From the next run on, that provider's
    models answer this tenant with it and with no other. The key is not tried here: a wrong one shows as
    runs that fail."""
    async with inside_tenant(request, who, "agent.admin") as (_, principal):
        pass
    secret = body.key.get_secret_value().strip()
    if len(secret) < 8:  # as the field says, of the key itself: spaces around it are not the key
        raise ApiError(400, "INVALID_REQUEST", "The request is not valid")
    try:
        # Not inside a transaction: the gateway is another service
        await _vault(request, provider).keep(principal.tenant_id, provider, secret)
    except VaultUnavailable as error:
        log.warning("model_credential_not_kept", provider=provider, reason=str(error))
        raise NOT_KEPT from None
    async with inside_tenant(request, who, "agent.admin") as (conn, principal):
        return await credentials.keep(conn, principal, provider, secret[-4:])


@api.delete("/admin/model-credentials/{provider}", status_code=204)
async def delete_model_credential(
    provider: Provider, request: Request, who: Annotated[Caller, Depends(caller)]
) -> None:
    """Takes the key back. The record goes first, so no run asks for the key while the gateway forgets it;
    the same request again finishes a removal the gateway did not answer."""
    async with inside_tenant(request, who, "agent.admin") as (conn, principal):
        vault = _vault(request, provider)  # after the permission: a member learns nothing here
        await credentials.forget(conn, principal, provider)
    try:
        await vault.forget(principal.tenant_id, provider)
    except VaultUnavailable as error:
        log.warning("model_credential_not_removed", provider=provider, reason=str(error))
        raise NOT_KEPT from None


# --- what an administrator looks at (ADR-0026) --------------------------------------------------------------

RunState = Literal["QUEUED", "RUNNING", "WAITING_APPROVAL", "RESUMING", "COMPLETED", "FAILED", "CANCELLED"]
ApprovalState = Literal["PENDING", "APPROVED", "REJECTED", "EXPIRED", "SUPERSEDED", "CANCELLED"]


class RunView(overview.RunDetail):
    # The run's trace, where traces are kept (Langfuse or the collector). None: tracing is off
    trace_id: str | None


class KnowledgeSources(BaseModel):
    # The knowledge base this installation searches; a source of another one is kept and not searched
    provider: str
    configured: bool
    sources: list[overview.Source]


@api.get("/admin/runs")
async def list_runs(
    request: Request,
    who: Annotated[Caller, Depends(caller)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: datetime | None = None,
    before_id: UUID | None = None,
    status: RunState | None = None,
    agent: Slug | None = None,
    conversation_id: UUID | None = None,
) -> list[overview.Run]:
    """The tenant's runs, newest first, with what each cost. For the next page, `before` and `before_id`
    are the `created_at` and `id` of the last one. Not what was asked or answered: that is the
    conversation."""
    async with inside_tenant(request, who, "agent.admin") as (conn, p):
        _cursor(before, before_id)
        return await overview.runs(
            conn,
            p.tenant_id,
            request.app.state.builtin.name,
            limit,
            before,
            before_id,
            status,
            agent,
            conversation_id,
        )


@api.get("/admin/runs/{run_id}")
async def read_run(run_id: UUID, request: Request, who: Annotated[Caller, Depends(caller)]) -> RunView:
    """One run: its steps, model attempts with tokens and cost, the tools it called and the approvals it
    asked for. Names, times and figures only."""
    async with inside_tenant(request, who, "agent.admin") as (conn, p):
        found = await overview.run(conn, p.tenant_id, run_id)
    if found is None:
        raise NOT_FOUND
    return RunView(**found.model_dump(), trace_id=tracing.trace_id(run_id))


@api.get("/admin/approvals")
async def approval_history(
    request: Request,
    who: Annotated[Caller, Depends(caller)],
    limit: Limit = 50,
    status: ApprovalState | None = None,
    before: datetime | None = None,
    before_id: UUID | None = None,
) -> list[overview.Approval]:
    """Every approval that was asked for in the tenant, newest first: who asked, who decided, how. What
    is waiting for the caller's own decision is `GET /approvals`."""
    async with inside_tenant(request, who, "agent.admin") as (conn, p):
        _cursor(before, before_id)
        return await overview.approvals(conn, p.tenant_id, limit, status, None, before, before_id)


@api.get("/admin/knowledge-sources")
async def list_knowledge_sources(
    request: Request, who: Annotated[Caller, Depends(caller)]
) -> KnowledgeSources:
    """The tenant's document collections, per audience. Documents are added with `knowledge-ingest`."""
    async with inside_tenant(request, who, "agent.admin") as (conn, p):
        found = await overview.sources(conn, p.tenant_id)
    settings = request.app.state.settings
    return KnowledgeSources(
        provider=settings.knowledge_provider, configured=request.app.state.knowledge, sources=found
    )

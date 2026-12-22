"""What an administrator looks at (ADR-0026): the tenant's runs, approvals and knowledge sources. Reads
only. Names, states, counts, times and costs: never what was written, what a tool was given or what it
answered, which a person reads in the conversation itself."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from agent_platform.persistence.db import Conn

_RUN = """
SELECT r.id, r.conversation_id, r.user_id, r.kind, r.status, r.reason, r.created_at, r.finished_at,
       r.executing_ms, a.slug AS agent, v.version AS agent_version,
       coalesce(m.cost, 0) AS cost, coalesce(m.attempts, 0) AS model_attempts
FROM agent.run r
LEFT JOIN agent.agent_version v ON v.tenant_id = r.tenant_id AND v.id = r.agent_version_id
LEFT JOIN agent.agent a ON a.tenant_id = v.tenant_id AND a.id = v.agent_id
LEFT JOIN LATERAL (
    SELECT sum(i.cost) AS cost, count(*) AS attempts FROM agent.model_invocation i
    WHERE i.tenant_id = r.tenant_id AND i.run_id = r.id
) m ON true
WHERE r.tenant_id = %(tenant)s
"""


class Run(BaseModel):
    id: UUID
    conversation_id: UUID
    user_id: UUID
    # TURN: an answer to a message. CLOSE: the note written when a conversation is closed
    kind: str
    status: str
    reason: str | None
    created_at: datetime
    finished_at: datetime | None
    executing_ms: int
    # None: the agent of the release
    agent: str | None
    agent_version: int | None
    cost: Decimal
    model_attempts: int


class Step(BaseModel):
    type: str
    # The graph node, tool or check the step is about, where it has one. Never text
    about: str | None
    at: datetime


class Attempt(BaseModel):
    node: str
    model: str
    status: str
    input_tokens: int
    output_tokens: int
    cost: Decimal
    latency_ms: int | None
    error: str | None
    # Answered with the tenant's own provider key
    own_key: bool
    at: datetime


class ToolCall(BaseModel):
    tool: str
    at: datetime


class Approval(BaseModel):
    id: UUID
    run_id: UUID
    conversation_id: UUID
    tool: str
    mode: str
    status: str
    requester_id: UUID
    reviewer_id: UUID | None
    created_at: datetime
    decided_at: datetime | None
    expires_at: datetime | None


class RunDetail(Run):
    # What the run was answered with: agent version, prices, prompts
    versions: dict[str, Any]
    steps: list[Step]
    attempts: list[Attempt]
    tools: list[ToolCall]
    approvals: list[Approval]


class Source(BaseModel):
    id: UUID
    provider: str
    audience: str
    name: str
    dataset_id: str
    created_at: datetime
    created_by: str


async def runs(
    conn: Conn,
    tenant_id: UUID,
    shipped: str,
    limit: int,
    before: datetime | None = None,
    before_id: UUID | None = None,
    status: str | None = None,
    agent: str | None = None,
    conversation_id: UUID | None = None,
) -> list[Run]:
    """Newest first. `agent`: a slug; `shipped` is the name the agent of the release is asked for by."""
    cur = await conn.execute(
        # Runs made in the same instant are told apart by id, so a page never skips one
        _RUN + " AND (%(before)s::timestamptz IS NULL OR (r.created_at, r.id) < "
        "(%(before)s, coalesce(%(before_id)s::uuid, '00000000-0000-0000-0000-000000000000'))) "
        "AND (%(status)s::text IS NULL OR r.status = %(status)s) "
        "AND (%(conversation)s::uuid IS NULL OR r.conversation_id = %(conversation)s) "
        "AND (%(agent)s::text IS NULL OR coalesce(a.slug, %(shipped)s) = %(agent)s) "
        "ORDER BY r.created_at DESC, r.id DESC LIMIT %(limit)s",
        {
            "tenant": tenant_id,
            "before": before,
            "before_id": before_id,
            "status": status,
            "conversation": conversation_id,
            "agent": agent,
            "shipped": shipped,
            "limit": limit,
        },
    )
    return [Run(**row) for row in await cur.fetchall()]


async def run(conn: Conn, tenant_id: UUID, run_id: UUID) -> RunDetail | None:
    cur = await conn.execute(
        _RUN.replace("SELECT r.id,", "SELECT r.versions, r.id,") + " AND r.id = %(run)s",
        {"tenant": tenant_id, "run": run_id},
    )
    if (row := await cur.fetchone()) is None:
        return None
    of = (tenant_id, run_id)
    cur = await conn.execute(
        "SELECT type, coalesce(payload->>'node', payload->>'tool', payload->>'check') AS about, "
        "created_at AS at FROM agent.run_event WHERE tenant_id = %s AND run_id = %s "
        "AND type <> 'message.delta' ORDER BY id LIMIT 500",
        of,
    )
    steps = [Step(**e) for e in await cur.fetchall()]
    cur = await conn.execute(
        "SELECT node, model, status, input_tokens, output_tokens, cost, latency_ms, error, own_key, "
        "created_at AS at "
        "FROM agent.model_invocation WHERE tenant_id = %s AND run_id = %s ORDER BY created_at, id",
        of,
    )
    attempts = [Attempt(**a) for a in await cur.fetchall()]
    cur = await conn.execute(
        "SELECT tool, created_at AS at FROM agent.tool_execution WHERE tenant_id = %s AND run_id = %s "
        "ORDER BY created_at",
        of,
    )
    tools = [ToolCall(**t) for t in await cur.fetchall()]
    return RunDetail(
        **row,
        steps=steps,
        attempts=attempts,
        tools=tools,
        approvals=await approvals(conn, tenant_id, 100, run_id=run_id),
    )


async def approvals(
    conn: Conn,
    tenant_id: UUID,
    limit: int,
    status: str | None = None,
    run_id: UUID | None = None,
    before: datetime | None = None,
    before_id: UUID | None = None,
) -> list[Approval]:
    """Every approval that was asked for, decided or not, newest first. Not what the tool was given."""
    cur = await conn.execute(
        "SELECT id, run_id, conversation_id, tool, mode, status, requester_id, reviewer_id, created_at, "
        "decided_at, expires_at FROM agent.approval WHERE tenant_id = %s "
        "AND (%s::text IS NULL OR status = %s) AND (%s::uuid IS NULL OR run_id = %s) "
        "AND (%s::timestamptz IS NULL OR (created_at, id) < "
        "(%s, coalesce(%s::uuid, '00000000-0000-0000-0000-000000000000'))) "
        "ORDER BY created_at DESC, id DESC LIMIT %s",
        (tenant_id, status, status, run_id, run_id, before, before, before_id, limit),
    )
    return [Approval(**row) for row in await cur.fetchall()]


async def sources(conn: Conn, tenant_id: UUID) -> list[Source]:
    cur = await conn.execute(
        "SELECT id, provider, audience, name, dataset_id, created_at, created_by FROM agent.knowledge_source "
        "WHERE tenant_id = %s ORDER BY provider, audience",
        (tenant_id,),
    )
    return [Source(**row) for row in await cur.fetchall()]

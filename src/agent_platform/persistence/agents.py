"""The agents of a tenant (ADR-0020): a draft that is edited, versions that are published and never change
afterwards, and aliases that say which version answers. The service has no right to update or delete a
version, nor to delete an agent.

The agent a release ships with is not a row. A conversation without an agent is answered by it.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from agent_platform.persistence import audit
from agent_platform.persistence.db import Conn, Principal

PRODUCTION = "production"


class SlugTaken(Exception):
    """The tenant already has an agent of that name."""


class DraftChanged(Exception):
    """Somebody else saved the draft since the caller read it."""


class NothingToPublish(Exception):
    """There is no draft, or it is what the latest version already says."""


class Agent(BaseModel):
    id: UUID
    slug: str
    name: str
    description: str | None
    status: str
    parent_agent_id: UUID | None
    # The version that answers new messages; None until the first publication
    production_version: int | None
    created_at: datetime
    updated_at: datetime


class Detail(Agent):
    draft: dict[str, Any] | None
    draft_updated_at: datetime | None
    aliases: dict[str, int]


class Version(BaseModel):
    version: int
    digest: str
    changelog: str | None
    created_by: str
    created_at: datetime


class VersionDetail(Version):
    definition: dict[str, Any]


class Published(BaseModel):
    """A version as a run needs it."""

    slug: str
    version: int
    definition: dict[str, Any]
    digest: str


_AGENT = (
    "a.id, a.slug, a.name, a.description, a.status, a.parent_agent_id, a.created_at, a.updated_at, "
    "(SELECT v.version FROM agent.agent_alias l JOIN agent.agent_version v ON v.id = l.version_id "
    "WHERE l.tenant_id = a.tenant_id AND l.agent_id = a.id AND l.alias = 'production') AS production_version"
)


async def _one(conn: Conn, query: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    return await (await conn.execute(query, params)).fetchone()


async def list_for(
    conn: Conn, tenant_id: UUID, archived: bool = False, limit: int = 500, after: str | None = None
) -> list[Agent]:
    cur = await conn.execute(
        f"SELECT {_AGENT} FROM agent.agent a WHERE a.tenant_id = %s AND (a.status = 'ACTIVE' OR %s) "  # noqa: S608
        "AND (%s::text IS NULL OR a.slug > %s) ORDER BY a.slug LIMIT %s",
        (tenant_id, archived, after, after, limit),
    )
    return [Agent.model_validate(row) for row in await cur.fetchall()]


async def get(conn: Conn, tenant_id: UUID, slug: str, lock: bool = False) -> Detail | None:
    row = await _one(
        conn,
        f"SELECT {_AGENT}, a.draft, a.draft_updated_at FROM agent.agent a "  # noqa: S608
        f"WHERE a.tenant_id = %s AND a.slug = %s{' FOR UPDATE OF a' if lock else ''}",
        (tenant_id, slug),
    )
    if row is None:
        return None
    cur = await conn.execute(
        "SELECT l.alias, v.version FROM agent.agent_alias l JOIN agent.agent_version v "
        "ON v.id = l.version_id WHERE l.tenant_id = %s AND l.agent_id = %s",
        (tenant_id, row["id"]),
    )
    return Detail.model_validate(row | {"aliases": {r["alias"]: r["version"] for r in await cur.fetchall()}})


async def create(
    conn: Conn,
    who: Principal,
    slug: str,
    name: str,
    description: str | None,
    draft: dict[str, Any] | None,
    parent: UUID | None = None,
) -> Detail:
    made = await _one(
        conn,
        "INSERT INTO agent.agent (tenant_id, slug, name, description, draft, draft_updated_at, "
        "parent_agent_id, updated_by) VALUES (%s, %s, %s, %s, %s, CASE WHEN %s THEN now() END, %s, %s) "
        "ON CONFLICT (tenant_id, slug) DO NOTHING RETURNING id",
        (
            who.tenant_id,
            slug,
            name,
            description,
            Jsonb(draft) if draft is not None else None,
            draft is not None,
            parent,
            str(who.user_id),
        ),
    )
    if made is None:
        raise SlugTaken
    await audit.record(conn, who.tenant_id, who.user_id, "agent.created", "agent", made["id"], slug=slug)
    found = await get(conn, who.tenant_id, slug)
    assert found is not None  # noqa: S101  it was inserted in this transaction
    return found


async def save(
    conn: Conn,
    who: Principal,
    slug: str,
    changes: dict[str, Any],
    unchanged_since: datetime | None = None,
) -> Detail | None:
    """Changes the name, the description or the draft: the keys given, nothing else. With
    `unchanged_since`, only when nobody saved the draft after that moment."""
    found = await get(conn, who.tenant_id, slug, lock=True)
    if found is None:
        return None
    if unchanged_since is not None and found.draft_updated_at != unchanged_since:
        raise DraftChanged
    sets: list[str] = ["updated_at = now()", "updated_by = %s"]
    values: list[Any] = [str(who.user_id)]
    for column in ("name", "description"):
        if column in changes:
            sets.append(f"{column} = %s")
            values.append(changes[column])
    if "draft" in changes:
        sets += ["draft = %s", "draft_updated_at = now()"]
        values.append(Jsonb(changes["draft"]))
    await conn.execute(
        f"UPDATE agent.agent SET {', '.join(sets)} WHERE tenant_id = %s AND id = %s",  # noqa: S608  fixed names
        (*values, who.tenant_id, found.id),
    )
    return await get(conn, who.tenant_id, slug)


async def publish(
    conn: Conn, who: Principal, slug: str, stored: dict[str, Any], digest: str, changelog: str | None
) -> Version | None:
    """Freezes a definition as the agent's next version and makes it the one that answers. The caller has
    checked the definition; `stored` and `digest` are what it checked. None: no such agent."""
    found = await get(conn, who.tenant_id, slug, lock=True)  # two publications take turns
    if found is None:
        return None
    latest = await _one(
        conn,
        "SELECT version, digest FROM agent.agent_version WHERE tenant_id = %s AND agent_id = %s "
        "ORDER BY version DESC LIMIT 1",
        (who.tenant_id, found.id),
    )
    if latest is not None and latest["digest"] == digest:
        raise NothingToPublish
    number = (latest["version"] if latest else 0) + 1
    row = await _one(
        conn,
        "INSERT INTO agent.agent_version (tenant_id, agent_id, version, definition, digest, changelog, "
        "created_by) VALUES (%s, %s, %s, %s, %s, %s, %s) "
        "RETURNING id, version, digest, changelog, created_by, created_at",
        (who.tenant_id, found.id, number, Jsonb(stored), digest, changelog, str(who.user_id)),
    )
    assert row is not None  # noqa: S101  INSERT ... RETURNING always answers the row
    await _point(conn, who, found.id, PRODUCTION, row["id"])
    await audit.record(
        conn, who.tenant_id, who.user_id, "agent.published", "agent", found.id,
        slug=slug, version=number, digest=digest[:16],
    )  # fmt: skip
    return Version.model_validate(row)


async def _point(conn: Conn, who: Principal, agent_id: UUID, alias: str, version_id: UUID) -> None:
    await conn.execute(
        "INSERT INTO agent.agent_alias (tenant_id, agent_id, alias, version_id, updated_by) "
        "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tenant_id, agent_id, alias) DO UPDATE "
        "SET version_id = EXCLUDED.version_id, updated_at = now(), updated_by = EXCLUDED.updated_by",
        (who.tenant_id, agent_id, alias, version_id, str(who.user_id)),
    )


async def set_alias(conn: Conn, who: Principal, slug: str, alias: str, version: int) -> bool:
    """Points an alias at a version of the agent. Moving `production` back is how a publication is undone.
    False: no such agent or no such version of it."""
    row = await _one(
        conn,
        "SELECT a.id AS agent_id, v.id AS version_id FROM agent.agent a JOIN agent.agent_version v "
        "ON v.tenant_id = a.tenant_id AND v.agent_id = a.id WHERE a.tenant_id = %s AND a.slug = %s "
        "AND v.version = %s FOR UPDATE OF a",
        (who.tenant_id, slug, version),
    )
    if row is None:
        return False
    await _point(conn, who, row["agent_id"], alias, row["version_id"])
    await audit.record(
        conn, who.tenant_id, who.user_id, "agent.alias_moved", "agent", row["agent_id"],
        slug=slug, alias=alias, version=version,
    )  # fmt: skip
    return True


async def versions(
    conn: Conn, tenant_id: UUID, slug: str, limit: int = 500, before: int | None = None
) -> list[Version] | None:
    known = await _one(
        conn, "SELECT 1 FROM agent.agent WHERE tenant_id = %s AND slug = %s", (tenant_id, slug)
    )
    if known is None:
        return None
    cur = await conn.execute(
        "SELECT v.version, v.digest, v.changelog, v.created_by, v.created_at FROM agent.agent_version v "
        "JOIN agent.agent a ON a.tenant_id = v.tenant_id AND a.id = v.agent_id "
        "WHERE v.tenant_id = %s AND a.slug = %s AND (%s::int IS NULL OR v.version < %s) "
        "ORDER BY v.version DESC LIMIT %s",
        (tenant_id, slug, before, before, limit),
    )
    return [Version.model_validate(row) for row in await cur.fetchall()]


async def version(conn: Conn, tenant_id: UUID, slug: str, number: int) -> VersionDetail | None:
    row = await _one(
        conn,
        "SELECT v.version, v.digest, v.changelog, v.created_by, v.created_at, v.definition "
        "FROM agent.agent_version v JOIN agent.agent a ON a.tenant_id = v.tenant_id AND a.id = v.agent_id "
        "WHERE v.tenant_id = %s AND a.slug = %s AND v.version = %s",
        (tenant_id, slug, number),
    )
    return VersionDetail.model_validate(row) if row else None


async def archive(conn: Conn, who: Principal, slug: str) -> bool:
    """No new conversation is started with an archived agent. Those under way go on."""
    row = await _one(
        conn,
        "UPDATE agent.agent SET status = 'ARCHIVED', updated_at = now(), updated_by = %s "
        "WHERE tenant_id = %s AND slug = %s RETURNING id",
        (str(who.user_id), who.tenant_id, slug),
    )
    if row is None:
        return False
    await audit.record(conn, who.tenant_id, who.user_id, "agent.archived", "agent", row["id"], slug=slug)
    return True


# --- what conversations and runs ask ------------------------------------------------------------------------


async def usable(conn: Conn, tenant_id: UUID, slug: str) -> UUID | None:
    """The agent a new conversation may be started with: active, and published."""
    row = await _one(
        conn,
        "SELECT a.id FROM agent.agent a JOIN agent.agent_alias l ON l.tenant_id = a.tenant_id "
        "AND l.agent_id = a.id AND l.alias = 'production' "
        "WHERE a.tenant_id = %s AND a.slug = %s AND a.status = 'ACTIVE'",
        (tenant_id, slug),
    )
    return row["id"] if row else None


async def published(conn: Conn, tenant_id: UUID, version_id: UUID) -> Published | None:
    row = await _one(
        conn,
        "SELECT a.slug, v.version, v.definition, v.digest FROM agent.agent_version v "
        "JOIN agent.agent a ON a.tenant_id = v.tenant_id AND a.id = v.agent_id "
        "WHERE v.tenant_id = %s AND v.id = %s",
        (tenant_id, version_id),
    )
    return Published.model_validate(row) if row else None

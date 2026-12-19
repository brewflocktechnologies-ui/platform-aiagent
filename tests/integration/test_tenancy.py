"""Threats T2, T3 and T4 against the real schema."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from agent_platform.persistence.db import Pool, tenant_transaction
from tests.integration.conftest import A, B, admin, run, value

pytestmark = pytest.mark.integration


def test_ready_with_the_database(api: TestClient) -> None:
    assert api.get("/readyz").json() == {"status": "ready"}


def test_t2_the_tenant_header_is_only_a_request(call: Callable[..., Any]) -> None:
    created = call("POST", "/conversations", "alice", A, json={"title": "Alice in A"})
    assert created.status_code == 201

    # Alice is not a member of B: naming B gets her nothing, and writes nothing
    assert call("GET", "/conversations", "alice", B).status_code == 403
    assert call("POST", "/conversations", "alice", B, json={"title": "x"}).status_code == 403
    assert admin(f"SELECT count(*) FROM agent.conversation WHERE tenant_id = '{B}'") == "0"

    # A revoked member, someone the platform has never seen, and a tenant that does not exist: all the same
    assert call("GET", "/conversations", "revoked", A).status_code == 403
    assert call("GET", "/conversations", "stranger", A).status_code == 403
    assert call("GET", "/conversations", "alice", UUID(int=1)).status_code == 403

    # A tenant id in the body is ignored: the row lands in the tenant of the verified membership
    call("POST", "/conversations", "bob", B, json={"title": "Bob in B", "tenant_id": str(A)})
    assert admin("SELECT tenant_id FROM agent.conversation WHERE title = 'Bob in B'") == str(B)


def test_a_person_sees_only_their_own_conversations(call: Callable[..., Any]) -> None:
    call("POST", "/conversations", "alan", A, json={"title": "Alan in A"})

    def titles(subject: str, tenant: UUID) -> set[str]:
        return {c["title"] for c in call("GET", "/conversations", subject, tenant).json()}

    assert "Alan in A" in titles("alan", A)
    assert "Alan in A" not in titles("alice", A)
    assert titles("bob", B).isdisjoint({"Alan in A", "Alice in A"})


def test_invalid_body_is_a_problem(call: Callable[..., Any]) -> None:
    response = call("POST", "/conversations", "alice", A, json={"title": "x" * 201})
    assert (response.status_code, response.json()["code"]) == (400, "INVALID_REQUEST")


def test_t3_the_service_login_is_least_privilege(settings: Any) -> None:
    async def facts(pool: Pool) -> dict[str, Any]:
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT current_user AS login, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, "
                "has_schema_privilege('platform', 'USAGE') AS platform_usage, "
                "has_schema_privilege('agent', 'CREATE') AS agent_create, "
                "(SELECT count(*) FROM pg_class WHERE relowner = r.oid) AS owned "
                "FROM pg_roles r WHERE rolname = current_user"
            )
            row = await cur.fetchone()
            assert row is not None
            return row

    assert run(settings, facts) == {
        "login": "agent_app",
        "rolsuper": False,
        "rolbypassrls": False,
        "rolcreaterole": False,
        "rolcreatedb": False,
        "platform_usage": False,
        "agent_create": False,
        "owned": 0,
    }


def test_t3_every_agent_table_has_forced_row_level_security() -> None:
    unforced = admin(
        "SELECT string_agg(relname, ',') FROM pg_class WHERE relnamespace = 'agent'::regnamespace "
        "AND relkind = 'r' AND NOT (relrowsecurity AND relforcerowsecurity)"
    )
    assert unforced == ""


def test_t3_t4_no_tenant_no_rows_and_the_setting_does_not_outlive_its_transaction(
    settings: Any, call: Callable[..., Any]
) -> None:
    call("POST", "/conversations", "alice", A, json={"title": "pooled"})

    count = "SELECT count(*) AS v FROM agent.conversation"

    async def work(pool: Pool) -> tuple[int, int, str, int, int]:
        # The pool holds one connection, so each step runs on the connection the previous step used
        async with tenant_transaction(pool, A) as conn:
            in_a = await value(conn, count)
        async with tenant_transaction(pool, B) as conn:
            a_rows_in_b = await value(conn, count + " WHERE title IN ('pooled', 'Alice in A')")
        async with pool.connection() as conn:
            setting = await value(conn, "SELECT current_setting('app.tenant_id', true) AS v")
            without = await value(conn, count)
        async with tenant_transaction(pool, A) as conn:
            again = await value(conn, count)
        return in_a, a_rows_in_b, setting or "", without, again

    in_a, a_rows_seen_from_b, setting, without, again = run(settings, work)
    assert in_a >= 1 and again == in_a
    assert a_rows_seen_from_b == 0
    assert (setting, without) == ("", 0)


def test_t4_a_refused_request_leaves_no_tenant_on_the_connection(
    settings: Any, call: Callable[..., Any]
) -> None:
    assert call("GET", "/conversations", "alice", B).status_code == 403
    assert call("GET", "/conversations", "bob", B).status_code == 200
    # Straight after Bob's request in B, Alice still sees A only
    titles = {c["title"] for c in call("GET", "/conversations", "alice", A).json()}
    assert "Bob in B" not in titles and "Alice in A" in titles

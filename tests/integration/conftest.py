"""Shared by the integration tests: the platform stack's PostgreSQL with platform-db's
migrations and the agent_app login. Fixture tenants are created through an administrator psql command and
removed afterwards; the service under test connects as agent_app only."""

import asyncio
import os
import shlex
import subprocess
from collections.abc import Awaitable, Callable, Iterator
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from agent_platform.cost import load_prices
from agent_platform.knowledge import Knowledge
from agent_platform.models.mock import MockChatModel
from agent_platform.models.router import Router
from agent_platform.persistence import checkpoints
from agent_platform.persistence.db import Pool, create_pool
from agent_platform.runtime.agent import Agent
from agent_platform.spec import AgentSpec, load_spec
from agent_platform.tools.registry import NATIVE, Tool
from tests.conftest import ISSUER, LOOP, ROUTING, make_client, make_settings

A, B = UUID("00000000-0000-4000-8000-aaaaaaaa0001"), UUID("00000000-0000-4000-8000-aaaaaaaa0002")
ALICE, ALAN, BOB, REVOKED, OLGA = (UUID(f"10000000-0000-4000-8000-aaaaaaaa000{n}") for n in (1, 2, 3, 4, 5))

CLEANUP = f"""
DELETE FROM agent.pending_work WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM agent.budget_balance WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM agent.budget WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM agent.knowledge_source WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM agent.audit_event WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM agent.idempotency_request WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM agent.memory_fact WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM agent.conversation WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM agent.model_credential WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM agent.agent_alias WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM agent.agent_version WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM agent.agent WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM platform.tenant_membership WHERE tenant_id IN ('{A}', '{B}');
DELETE FROM platform.external_identity WHERE issuer = '{ISSUER}';
DELETE FROM platform.platform_user WHERE id IN ('{ALICE}', '{ALAN}', '{BOB}', '{REVOKED}', '{OLGA}');
DELETE FROM platform.tenant WHERE id IN ('{A}', '{B}');
"""
SEED = f"""
INSERT INTO platform.tenant (id, tenant_key, name, status) VALUES
  ('{A}', 'agent-test-a', 'A', 'ACTIVE'), ('{B}', 'agent-test-b', 'B', 'ACTIVE');
INSERT INTO platform.platform_user (id) VALUES ('{ALICE}'), ('{ALAN}'), ('{BOB}'), ('{REVOKED}'), ('{OLGA}');
INSERT INTO platform.external_identity (user_id, issuer, subject) VALUES
  ('{ALICE}', '{ISSUER}', 'alice'), ('{ALAN}', '{ISSUER}', 'alan'),
  ('{BOB}', '{ISSUER}', 'bob'), ('{REVOKED}', '{ISSUER}', 'revoked'), ('{OLGA}', '{ISSUER}', 'olga');
INSERT INTO platform.tenant_membership (tenant_id, user_id, role_code, status) VALUES
  ('{A}', '{ALICE}', 'TENANT_MEMBER', 'ACTIVE'), ('{A}', '{ALAN}', 'TENANT_MEMBER', 'ACTIVE'),
  ('{B}', '{BOB}', 'TENANT_MEMBER', 'ACTIVE'), ('{A}', '{REVOKED}', 'TENANT_OWNER', 'REVOKED'),
  ('{A}', '{OLGA}', 'TENANT_OWNER', 'ACTIVE');
"""


def admin(sql: str) -> str:
    command = os.environ.get(
        "TEST_ADMIN_PSQL", "docker exec -i platform-db-local psql -U postgres -d platform"
    )
    done = subprocess.run(  # noqa: S603  the command is the developer's own setting
        [*shlex.split(command), "-qAt", "-v", "ON_ERROR_STOP=1"], input=sql, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


@pytest.fixture(scope="session")
def settings() -> Any:
    if not os.environ.get("AGENT_DB_PASSWORD"):
        pytest.skip("AGENT_DB_PASSWORD is not set: see .env.example")
    return make_settings(
        db_host=os.environ.get("TEST_DB_HOST", "127.0.0.1"),
        db_port=5432,
        AGENT_DB_PASSWORD=os.environ["AGENT_DB_PASSWORD"],
        db_pool_max=1,
        # the API tests send more in a minute than a person may; the test of the limit sets its own
        rate_user_per_minute=10_000,
        rate_tenant_per_minute=10_000,
    )


@pytest.fixture(scope="session")
def seeded(settings: Any) -> Iterator[None]:
    admin(CLEANUP + SEED)
    yield
    admin(CLEANUP)


@pytest.fixture(scope="module")
def api(settings: Any, seeded: None, key: rsa.RSAPrivateKey) -> Iterator[TestClient]:
    # One connection in the pool: every request reuses the connection the previous tenant used (T4)
    with make_client(settings, key) as client:
        yield client


@pytest.fixture
def call(api: TestClient, token: Callable[..., str]) -> Callable[..., Any]:
    def request(method: str, path: str, subject: str, tenant: UUID, **kwargs: Any) -> Any:
        headers = {"Authorization": f"Bearer {token(sub=subject)}", "X-Tenant-ID": str(tenant)}
        return api.request(method, f"/api/v1{path}", headers=headers, **kwargs)

    return request


def run(settings: Any, work: Callable[[Pool], Any]) -> Any:
    async def go() -> Any:
        async with create_pool(settings) as pool:
            return await work(pool)

    with asyncio.Runner(**LOOP) as runner:
        return runner.run(go())


async def value(conn: Any, query: str) -> Any:
    row = await (await conn.execute(query)).fetchone()
    return row["v"]


# The shipped agent on the two profile names these tests build their routers of: which provider the
# release answers with (agents/support.yaml) is not what they are about, and every model here is the mock
SPEC = load_spec("agents/support.yaml").model_copy(
    update={"profile": "balanced", "triage_profile": "economy"}
)
ROUTED = SPEC.model_copy(update={"routing": ROUTING})
PRICES = load_prices("agents/prices.yaml")
BUDGETS = {"USER": Decimal(1000), "TENANT": Decimal(1000)}


# A tenant's own agents. Their conversations go first: a conversation points at its agent
NO_AGENTS = (
    f"DELETE FROM agent.agent_alias WHERE tenant_id IN ('{A}', '{B}'); "
    f"DELETE FROM agent.agent_version WHERE tenant_id IN ('{A}', '{B}'); "
    f"DELETE FROM agent.agent WHERE tenant_id IN ('{A}', '{B}')"
)


def wipe() -> None:
    """A sweep takes any due work of any test, so tests that sweep start with none."""
    admin(
        f"DELETE FROM agent.pending_work WHERE tenant_id IN ('{A}', '{B}'); "
        f"DELETE FROM agent.conversation WHERE tenant_id IN ('{A}', '{B}') AND title = 'lifecycle'; "
        f"DELETE FROM agent.budget_balance WHERE tenant_id = '{A}'; "
        f"DELETE FROM agent.budget WHERE tenant_id = '{A}'; "
        f"DELETE FROM agent.knowledge_source WHERE tenant_id IN ('{A}', '{B}')"
    )


type Work = Callable[[Pool, Pool, Callable[..., Agent]], Awaitable[Any]]


@pytest.fixture
def stack(settings: Any) -> Callable[[Work], Any]:
    """Both pools and a factory for the agent on the mock model."""

    def go(work: Work) -> Any:
        async def inner() -> Any:
            wide = settings.model_copy(update={"db_pool_max": 6})
            async with create_pool(wide) as pool, checkpoints.create_pool(wide, 4) as saved:

                def agent(
                    tools: dict[str, Tool] = NATIVE,
                    budgets: dict[str, Decimal] | None = None,
                    spec: AgentSpec | None = None,
                    router: Router | None = None,
                    knowledge: Knowledge | None = None,
                ) -> Agent:
                    router = router or Router({name: [("mock", MockChatModel())] for name in ROUTED.profiles})
                    return Agent(
                        pool, saved, spec or SPEC, router, tools, PRICES, budgets or BUDGETS, knowledge
                    )

                return await work(pool, saved, agent)

        with asyncio.Runner(**LOOP) as runner:
            return runner.run(inner())

    return go

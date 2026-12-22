"""The budget ledger of ADR-0013 against the real schema: the hard limit under concurrency, settle and reap
as compare-and-set, and the crash between a provider's answer and its settlement."""

import asyncio
from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from agent_platform.models.mock import MockChatModel
from agent_platform.models.router import Router
from agent_platform.persistence import ledger
from agent_platform.persistence.db import Pool, tenant_transaction
from agent_platform.persistence.ledger import EPOCH, BudgetExceeded, Invocation, Limit
from agent_platform.runtime.agent import Agent
from agent_platform.runtime.graph import BUDGET
from agent_platform.runtime.lifecycle import Runs
from agent_platform.tools.registry import NATIVE
from tests.integration.conftest import ALICE, BUDGETS, PRICES, SPEC, A, B, wipe
from tests.integration.test_agent import answers, ask
from tests.integration.test_lifecycle import events, fetch, settle, status
from tests.unit.test_router import Refused, Scripted

pytestmark = pytest.mark.integration
KEY = UUID(int=99)


@pytest.fixture(autouse=True)
def clean(seeded: None) -> None:
    wipe()


async def balances(pool: Pool, scope: str) -> list[tuple[Decimal, Decimal]]:
    rows = await fetch(pool, "SELECT spent, reserved FROM agent.budget_balance WHERE scope = %s", scope)
    return [(r["spent"], r["reserved"]) for r in rows]


async def hold(pool: Pool, run_id: UUID, amount: str, hard: str, ttl: float = 300, call_no: int = 1) -> UUID:
    async with tenant_transaction(pool, A) as conn:
        limit = [Limit("TENANT", KEY, EPOCH, Decimal(hard))]
        return (await ledger.reserve(conn, A, run_id, call_no, Decimal(amount), limit, ttl))[0]


def test_a_run_is_metered_and_nothing_stays_on_hold(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        executor = Runs(pool, "live", agent())
        run_id = await ask(pool, "what time is it?")
        await executor.kick(A, run_id)
        await executor.idle()

        made = await fetch(
            pool,
            "SELECT status, model, cost, input_tokens, price_version FROM agent.model_invocation "
            "WHERE run_id = %s ORDER BY created_at",
            run_id,
        )
        assert [(m["status"], m["model"], m["price_version"]) for m in made] == [
            ("OK", "mock", PRICES.version)
        ] * 2
        total = sum(m["cost"] for m in made)
        assert total > 0 and all(m["input_tokens"] > 0 for m in made)
        for scope in ("RUN", "USER", "TENANT"):
            assert await balances(pool, scope) == [(total, Decimal(0))], scope
        held = await fetch(pool, "SELECT status FROM agent.reservation WHERE run_id = %s", run_id)
        assert [h["status"] for h in held] == ["SETTLED", "SETTLED"]
        assert await fetch(pool, "SELECT 1 FROM agent.pending_work WHERE kind = 'RESERVATION_REAP'") == []

    stack(work)


def test_the_hard_limit_holds_when_twenty_holds_race_for_room_for_five(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, _agent: Any) -> None:
        run_id = await ask(pool, "x")

        async def one(n: int) -> bool:
            try:
                await hold(pool, run_id, "1", "5", call_no=n)
            except BudgetExceeded:
                return False
            return True

        won = await asyncio.gather(*(one(n) for n in range(20)))
        assert sum(won) == 5
        assert await balances(pool, "TENANT") == [(Decimal(0), Decimal(5))]

    stack(work)


def test_settle_and_reap_are_compare_and_set(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        run_id = await ask(pool, "x")
        charge = Invocation("call_model", "mock", "OK", "v", cost=Decimal("0.25"))

        first = await hold(pool, run_id, "1", "10", call_no=1)
        async with tenant_transaction(pool, A) as conn:
            assert await ledger.settle(conn, A, first, charge)
            assert not await ledger.settle(conn, A, first, charge)  # a second settle changes nothing
        assert await balances(pool, "TENANT") == [(Decimal("0.25"), Decimal(0))]

        # A hold nobody settles: the reaper charges it in full, and a late settle then changes nothing
        late = await hold(pool, run_id, "1", "10", ttl=0, call_no=2)
        executor = Runs(pool, "live", agent())
        async with tenant_transaction(pool, A) as conn:
            await conn.execute(
                "DELETE FROM agent.pending_work WHERE kind = 'RECOVER'"
            )  # keep the run out of this
        await settle(executor, 1)
        async with tenant_transaction(pool, A) as conn:
            assert not await ledger.settle(conn, A, late, charge)
        assert await balances(pool, "TENANT") == [(Decimal("1.25"), Decimal(0))]
        rows = await fetch(pool, "SELECT status FROM agent.reservation WHERE id = %s", late)
        assert rows == [{"status": "REAPED"}]
        unknown = await fetch(
            pool, "SELECT status, cost FROM agent.model_invocation WHERE reservation_id = %s", late
        )
        assert unknown == [{"status": "USAGE_UNKNOWN", "cost": Decimal(1)}]
        assert await fetch(pool, "SELECT 1 FROM agent.pending_work WHERE kind = 'RESERVATION_REAP'") == []

    stack(work)


def test_a_refused_hold_stops_the_run_before_any_model_is_called(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        poor = BUDGETS | {"TENANT": Decimal("0.000001")}
        executor = Runs(pool, "live", agent(NATIVE, poor))
        run_id = await ask(pool, "hello")
        await executor.kick(A, run_id)
        await executor.idle()

        assert await answers(pool, run_id) == [BUDGET]
        assert await status(pool, run_id) == "COMPLETED"
        assert "budget.warning" in await events(pool, run_id)
        assert await fetch(pool, "SELECT 1 FROM agent.model_invocation WHERE run_id = %s", run_id) == []
        # all or nothing: the scopes taken before the refusal were rolled back with it
        for scope in ("RUN", "USER", "TENANT"):
            assert all(b == (Decimal(0), Decimal(0)) for b in await balances(pool, scope)), scope

    stack(work)


def test_a_hold_left_by_a_dead_executor_is_charged_in_full_and_flagged(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        run_id = await ask(pool, "hello")
        # The first executor held for model call 1, perhaps paid the provider, and died before settling
        async with tenant_transaction(pool, A) as conn:
            limit = [Limit("RUN", run_id, EPOCH, Decimal(10))]
            await ledger.reserve(conn, A, run_id, 1, Decimal("0.01"), limit, 300)

        executor = Runs(pool, "live", agent())
        await executor.kick(A, run_id)
        await executor.idle()
        assert await status(pool, run_id) == "COMPLETED"

        held = await fetch(
            pool, "SELECT attempt, status FROM agent.reservation WHERE run_id = %s ORDER BY attempt", run_id
        )
        assert held == [{"attempt": 1, "status": "ORPHANED"}, {"attempt": 2, "status": "SETTLED"}]
        made = await fetch(
            pool,
            "SELECT status, cost FROM agent.model_invocation WHERE run_id = %s ORDER BY created_at",
            run_id,
        )
        assert [m["status"] for m in made] == ["USAGE_UNKNOWN", "OK"]
        assert made[0]["cost"] == Decimal("0.01")
        assert await balances(pool, "RUN") == [(Decimal("0.01") + made[1]["cost"], Decimal(0))]

    stack(work)


def test_failed_attempts_are_recorded_and_charged_only_when_the_provider_may_have_worked(stack: Any) -> None:
    async def work(pool: Pool, saved: Pool, _agent: Any) -> None:
        flaky = Scripted(script=[Refused(), TimeoutError()])
        router = Router({"balanced": [("mock", flaky)]}, backoff=0, retries=2)
        executor = Runs(pool, "live", Agent(pool, saved, SPEC, router, NATIVE, PRICES, BUDGETS))
        # a refusal is not retried on the same model, so the first run fails; the second meets the timeout
        first, second = await ask(pool, "hello"), await ask(pool, "hello")
        await executor.kick(A, first)
        await executor.idle()
        await executor.kick(A, second)
        await executor.idle()

        assert (await status(pool, first), await status(pool, second)) == ("FAILED", "COMPLETED")
        made = await fetch(
            pool,
            "SELECT status, cost, error FROM agent.model_invocation WHERE run_id = ANY(%s) "
            "ORDER BY created_at",
            [first, second],
        )
        assert [(m["status"], m["error"]) for m in made] == [
            ("FAILED", "Refused"),
            ("USAGE_UNKNOWN", "TimeoutError"),
            ("OK", None),
        ]
        assert made[0]["cost"] == 0 and made[1]["cost"] > made[2]["cost"] > 0
        spent, reserved = (await balances(pool, "TENANT"))[0]
        assert (spent, reserved) == (made[1]["cost"] + made[2]["cost"], Decimal(0))

    stack(work)


def test_cost_12_over_a_soft_limit_the_cheaper_model_answers(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        async with tenant_transaction(pool, A) as conn:
            assert await ledger.set_limit(conn, A, "TENANT", None, Decimal(0), Decimal(10), "test")
        two = Router(
            {
                "balanced": [("gemini-3.5-flash-lite", MockChatModel())],
                "economy": [("gemini-3.1-flash-lite", MockChatModel())],
            }
        )
        executor = Runs(pool, "live", agent(NATIVE, router=two))

        async def models(text: str) -> tuple[list[str], list[str]]:
            run_id = await ask(pool, text)
            await executor.kick(A, run_id)
            await executor.idle()
            assert await status(pool, run_id) == "COMPLETED"
            rows = await fetch(
                pool, "SELECT model FROM agent.model_invocation WHERE run_id = %s ORDER BY created_at", run_id
            )
            return [r["model"] for r in rows], await events(pool, run_id)

        # Nothing used yet: the first call is the usual model. It crosses the soft limit, so the second
        # call of the same run is already the cheap one
        used, seen = await models("what time is it?")
        assert used == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
        assert "budget.warning" in seen and "model.downgraded" not in seen
        # The next run starts over the limit: cheap from its first call, and it says so
        used, seen = await models("hello")
        assert used == ["gemini-3.1-flash-lite"] and "model.downgraded" in seen
        # With no soft limit, nothing changes
        async with tenant_transaction(pool, A) as conn:
            await ledger.set_limit(conn, A, "TENANT", None, None, Decimal(10), "test")
        assert (await models("hello"))[0] == ["gemini-3.5-flash-lite"]

    stack(work)


def test_cost_16_what_was_used_is_reported_per_tenant_and_person(stack: Any) -> None:
    async def work(pool: Pool, _saved: Pool, agent: Callable[..., Agent]) -> None:
        executor = Runs(pool, "live", agent())
        for text in ("hello", "what time is it?"):
            await executor.kick(A, await ask(pool, text))
            await executor.idle()
        async with tenant_transaction(pool, A) as conn:
            by_day, by_person = await ledger.report(conn, A, 1)
            spent, held = await ledger.used_today(conn, A)
        mine = [row for row in by_person if row["user_id"] == ALICE]
        assert held == 0 and spent > 0
        assert [(r["model"], r["status"], r["own_key"]) for r in by_day] == [("mock", "OK", False)]
        # every dollar of today's balance is a call of a named person (other tests' runs of this tenant
        # may be in the report too: it is the day's, not this test's)
        assert len(mine) == 1 and mine[0]["runs"] >= 2 and mine[0]["calls"] >= 3
        assert sum(r["cost"] for r in by_day) == sum(r["cost"] for r in by_person) >= spent
        async with tenant_transaction(pool, B) as conn:
            _, other_people = await ledger.report(conn, B, 1)
            # asked for the other tenant's rows from inside this one: none
            assert await ledger.report(conn, A, 1) == ([], [])
        assert ALICE not in [row["user_id"] for row in other_people]

    stack(work)

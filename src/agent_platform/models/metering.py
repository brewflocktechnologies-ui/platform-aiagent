"""Every attempt at a model call is held before it and settled after it (ADR-0013). One Meter serves one
model call of one run; the router asks it before and tells it after each attempt."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from agent_platform.cost import Prices, normalise
from agent_platform.observability import metrics
from agent_platform.persistence import ledger
from agent_platform.persistence.db import Conn
from agent_platform.persistence.ledger import EPOCH, Invocation, Limit
from agent_platform.persistence.runs import Claim

HOLD_SECONDS = 300.0  # longer than any attempt may take; after it the reaper charges the hold


class Meter:
    def __init__(
        self,
        write: Callable[[], AbstractAsyncContextManager[Conn]],
        claim: Claim,
        node: str,
        call_no: int,
        prices: Prices,
        limits: dict[str, Decimal],
    ) -> None:
        self._write, self._claim, self._node, self._call_no = write, claim, node, call_no
        self._prices, self._limits = prices, limits
        # Scopes found over their soft limit by a hold of this model call
        self.warned: set[str] = set()

    async def hold(self, model: str, prompt_chars: int, max_output_tokens: int) -> tuple[UUID, Decimal]:
        """Raises BudgetExceeded when any scope cannot take the worst case, and Unpriced for a model with no
        price. The write is guarded: a stale executor holds nothing."""
        mine, today = self._claim, datetime.now(UTC).date()
        amount = self._prices.worst_case(model, prompt_chars, max_output_tokens)
        async with self._write() as conn:
            # The tenant's own limits where it has any, read in the transaction that holds against them
            own = await ledger.limits(conn, mine.tenant_id, mine.user_id)
            user = own.get("USER", (None, self._limits["USER"]))
            tenant = own.get("TENANT", (None, self._limits["TENANT"]))
            scopes = [
                Limit("RUN", mine.run_id, EPOCH, self._limits["RUN"]),
                Limit("USER", mine.user_id, today, user[1], user[0]),
                Limit("TENANT", mine.tenant_id, today, tenant[1], tenant[0]),
            ]
            held, warned = await ledger.reserve(
                conn, mine.tenant_id, mine.run_id, self._call_no, amount, scopes, HOLD_SECONDS
            )
        self.warned.update(warned)
        return held, amount

    async def settle(
        self,
        held: tuple[UUID, Decimal],
        model: str,
        latency_ms: int,
        usage: dict[str, Any] | None = None,
        error: Exception | None = None,
        shown: bool = False,
        own_key: bool = False,
    ) -> Invocation:
        """What the attempt is charged:
        - answered with usage: the usage at the pinned prices;
        - answered without usage: the whole hold, recorded as USAGE_MISSING;
        - failed before anything could have been billed (refused, unreachable): nothing;
        - failed where the provider may have worked (a timeout, a break mid-answer): the whole hold.
        `shown`: something of the answer had arrived, whether or not anybody was shown it."""
        fields: dict[str, Any] = {"latency_ms": latency_ms, "own_key": own_key}
        if error is None:
            used = normalise(usage)
            if used is None:
                status, cost = "USAGE_MISSING", held[1]
            else:
                status, cost = "OK", self._prices.cost(model, used)
                fields |= {
                    "input_tokens": used.input,
                    "output_tokens": used.output,
                    "cache_read_tokens": used.cache_read,
                    "cache_write_tokens": used.cache_write,
                }
        else:
            unsure = shown or isinstance(error, TimeoutError)
            status, cost = ("USAGE_UNKNOWN", held[1]) if unsure else ("FAILED", Decimal(0))
            fields["error"] = type(error).__name__
        inv = Invocation(self._node, model, status, self._prices.version, cost=cost, **fields)
        # Guarded like every write of an executor. If the lease was lost meanwhile this raises and the hold
        # stays: the executor that took over charges it in full as ORPHANED, or the reaper does.
        async with self._write() as conn:
            await ledger.settle(conn, self._claim.tenant_id, held[0], inv)
        metrics.attempt(model, status, cost, latency_ms / 1000)
        return inv

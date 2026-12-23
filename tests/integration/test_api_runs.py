"""A message through the API: queued, executed by the instance's own workers, streamed from stored events."""

import json
import time
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from agent_platform.runtime.graph import BUDGET
from tests.conftest import make_client
from tests.integration.conftest import ALICE, A, B, admin

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def call(
    settings: Any, seeded: None, key: rsa.RSAPrivateKey, token: Callable[..., str]
) -> Iterator[Callable[..., Any]]:
    admin(f"DELETE FROM agent.pending_work WHERE tenant_id = '{A}'")
    live = settings.model_copy(update={"db_pool_max": 6, "run_workers": True, "stream_seconds": 3})
    with make_client(live, key) as client:

        def request(method: str, path: str, subject: str, tenant: UUID, **kwargs: Any) -> Any:
            claims = kwargs.pop("claims", {})
            headers = {"Authorization": f"Bearer {token(sub=subject, **claims)}", "X-Tenant-ID": str(tenant)}
            headers |= kwargs.pop("headers", {})
            return client.request(method, f"/api/v1{path}", headers=headers, **kwargs)

        yield request


def stream(
    call: Callable[..., Any], conversation: str, after: int = 0
) -> list[tuple[int, str, dict[str, Any]]]:
    """The whole stream until the server ends it (stream_seconds)."""
    body = call(
        "GET", f"/conversations/{conversation}/events", "alice", A, headers={"Last-Event-ID": str(after)}
    ).text
    out = []
    for block in body.split("\n\n"):
        fields = dict(
            line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(":")
        )
        if "id" in fields:
            out.append((int(fields["id"]), fields["event"], json.loads(fields["data"])))
    return out


def test_a_message_is_answered_and_streamed(call: Callable[..., Any]) -> None:
    conversation = call("POST", "/conversations", "alice", A, json={"title": "api"}).json()["id"]
    sent = call(
        "POST", f"/conversations/{conversation}/messages", "alice", A, json={"text": "what time is it?"}
    )
    assert sent.status_code == 202

    seen = stream(call, conversation)
    kinds = [kind for _, kind, _ in seen]
    assert kinds[0] == "run.started" and kinds[-1] == "run.completed"
    assert "tool.completed" in kinds
    assert [i for i, _, _ in seen] == sorted(i for i, _, _ in seen)
    final = next(data for _, kind, data in seen if kind == "message.completed")
    assert final["text"].startswith("The tool says: <tool_result>")

    listed = call("GET", f"/conversations/{conversation}/messages", "alice", A).json()
    assert [(m["role"], m["content"]) for m in listed] == [
        ("USER", "what time is it?"),
        ("ASSISTANT", final["text"]),
    ]

    # A reconnect replays only what came after the id it names
    middle = seen[len(seen) // 2][0]
    assert stream(call, conversation, middle) == [e for e in seen if e[0] > middle]


def test_only_the_owner_reaches_a_conversation(call: Callable[..., Any]) -> None:
    conversation = call("POST", "/conversations", "alice", A, json={"title": "api"}).json()["id"]
    for subject, tenant, expected in (("alan", A, 404), ("bob", B, 404), ("alice", B, 403)):
        assert call("GET", f"/conversations/{conversation}/messages", subject, tenant).status_code == expected
        assert call("GET", f"/conversations/{conversation}/events", subject, tenant).status_code == expected
        sent = call("POST", f"/conversations/{conversation}/messages", subject, tenant, json={"text": "x"})
        assert sent.status_code == expected
    assert call("GET", f"/conversations/{conversation}/messages", "alice", A).json() == []


def test_one_run_at_a_time_and_cancel(call: Callable[..., Any]) -> None:
    conversation = call("POST", "/conversations", "alice", A, json={"title": "api"}).json()["id"]
    # Seeded as waiting for approval: the one state a conversation stays in without an executor
    run_id = admin(
        f"INSERT INTO agent.run (tenant_id, conversation_id, user_id, status) SELECT tenant_id, id, user_id, "
        f"'WAITING_APPROVAL' FROM agent.conversation WHERE id = '{conversation}' RETURNING id"
    ).splitlines()[0]

    busy = call("POST", f"/conversations/{conversation}/messages", "alice", A, json={"text": "again"})
    assert (busy.status_code, busy.json()["code"]) == (409, "CONVERSATION_BUSY")
    assert call("POST", f"/runs/{run_id}/cancel", "alan", A).status_code == 404
    assert call("POST", f"/runs/{run_id}/cancel", "alice", A).json() == {"status": "CANCELLED"}

    # and now the conversation takes a message again
    assert (
        call(
            "POST", f"/conversations/{conversation}/messages", "alice", A, json={"text": "hello"}
        ).status_code
        == 202
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        listed = call("GET", f"/conversations/{conversation}/messages", "alice", A).json()
        if len(listed) == 2:
            break
        time.sleep(0.1)
    assert listed[-1]["content"] == "Mock answer to: hello"


# --- budgets ---------------------------------------------------------------------------------------------

PLATFORM_ADMIN = {"realm_access": {"roles": ["platform-admin"]}}


@pytest.fixture
def no_budgets(seeded: None) -> None:
    admin(
        f"DELETE FROM agent.budget WHERE tenant_id = '{A}'; "
        f"DELETE FROM agent.budget_balance WHERE tenant_id = '{A}'"
    )


def answer_to(call: Callable[..., Any], text: str) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    conversation = call("POST", "/conversations", "alice", A, json={"title": "api"}).json()["id"]
    assert (
        call("POST", f"/conversations/{conversation}/messages", "alice", A, json={"text": text}).status_code
        == 202
    )
    seen = stream(call, conversation)
    final = next(data for _, kind, data in seen if kind == "message.completed")
    return final["text"], [(kind, data) for _, kind, data in seen]


def test_a_tenant_administrator_limits_its_people(call: Callable[..., Any], no_budgets: None) -> None:
    assert call("GET", "/admin/budgets", "alice", A).status_code == 403  # a member is not an administrator
    assert call("PUT", "/admin/budgets/user", "alice", A, json={"hard_limit": "100"}).status_code == 403

    before = call("GET", "/admin/budgets", "olga", A).json()
    assert before["user"] == {"soft_limit": None, "hard_limit": "5", "own": False}
    assert before["tenant"]["own"] is False

    # Nobody of the tenant may spend anything
    assert call("PUT", "/admin/budgets/user", "olga", A, json={"hard_limit": "0"}).status_code == 204
    assert call("GET", "/admin/budgets", "olga", A).json()["user"] == {
        "soft_limit": None,
        "hard_limit": "0.00000000",
        "own": True,
    }
    text, seen = answer_to(call, "hello")
    assert text == BUDGET
    assert ("budget.warning", {"scope": "USER", "hard": True}) in seen

    # except Alice: the row for one person wins over the row for everyone
    one = {"hard_limit": "1", "user_id": str(ALICE)}
    assert call("PUT", "/admin/budgets/user", "olga", A, json=one).status_code == 204
    assert answer_to(call, "hello")[0] == "Mock answer to: hello"
    assert Decimal(call("GET", "/admin/budgets", "olga", A).json()["spent_today"]) > 0

    bad = call("PUT", "/admin/budgets/user", "olga", A, json={"hard_limit": "1", "soft_limit": "2"})
    assert (bad.status_code, bad.json()["code"]) == (400, "INVALID_REQUEST")


def test_only_the_platform_administrator_sets_a_tenants_limit(
    call: Callable[..., Any], no_budgets: None
) -> None:
    path, limit = f"/admin/tenants/{A}/budget", {"hard_limit": "10", "soft_limit": "0"}
    assert (
        call("PUT", path, "olga", A, json=limit).status_code == 403
    )  # the tenant's owner cannot raise its own
    assert call("PUT", path, "root", A, json=limit, claims=PLATFORM_ADMIN).status_code == 204
    missing = "/admin/tenants/00000000-0000-4000-8000-00000000dead/budget"
    assert call("PUT", missing, "root", A, json=limit, claims=PLATFORM_ADMIN).status_code == 404
    assert call("GET", "/admin/budgets", "olga", A).json()["tenant"] == {
        "soft_limit": "0.00000000",
        "hard_limit": "10.00000000",
        "own": True,
    }

    # Over the soft limit: answered, and told
    text, seen = answer_to(call, "hello")
    assert text == "Mock answer to: hello"
    assert ("budget.warning", {"scope": "TENANT", "hard": False}) in seen

    # At the hard limit: refused, whatever the person's own allowance
    assert call("PUT", path, "root", A, json={"hard_limit": "0"}, claims=PLATFORM_ADMIN).status_code == 204
    assert answer_to(call, "hello")[0] == BUDGET


def test_t12_a_message_sent_twice_with_one_key_starts_one_run(call: Callable[..., Any]) -> None:
    conversation = call("POST", "/conversations", "alice", A, json={"title": "api"}).json()["id"]
    path = f"/conversations/{conversation}/messages"

    def send(text: str, key: str, who: str = "alice") -> Any:
        return call("POST", path, who, A, json={"text": text}, headers={"Idempotency-Key": key})

    first = send("hello", "key-000001")
    again = send("hello", "key-000001")  # the first is still being answered: no 409, the same run
    assert first.status_code == again.status_code == 202 and first.json() == again.json()
    stream(call, conversation)
    assert send("hello", "key-000001").json() == first.json()  # and after it was answered
    assert len(call("GET", path, "alice", A).json()) == 2

    # the same key for something else is refused; a key is one person's; a bad key is a bad request
    assert send("something else", "key-000001").json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert send("hello", "key-000001", "alan").status_code == 404
    assert send("hello", "short").status_code == 400
    other = send("hello", "key-000002")
    assert other.status_code == 202 and other.json() != first.json()
    stream(call, conversation)
    admin(f"DELETE FROM agent.idempotency_request WHERE tenant_id = '{A}'")


def test_t17_a_person_and_a_tenant_may_send_only_so_many_messages_a_minute(
    settings: Any, seeded: None, key: rsa.RSAPrivateKey, token: Callable[..., str]
) -> None:
    # no workers: the runs stay queued, which is all the limit looks at
    low = settings.model_copy(update={"rate_user_per_minute": 2, "rate_tenant_per_minute": 3})
    admin(f"DELETE FROM agent.run WHERE tenant_id IN ('{A}', '{B}')")
    with make_client(low, key) as client:

        def send(subject: str, tenant: UUID = A) -> Any:
            headers = {"Authorization": f"Bearer {token(sub=subject)}", "X-Tenant-ID": str(tenant)}
            made = client.post("/api/v1/conversations", headers=headers, json={"title": "api"}).json()
            return client.post(
                f"/api/v1/conversations/{made['id']}/messages", headers=headers, json={"text": "hi"}
            )

        assert [send("alice").status_code for _ in range(3)] == [202, 202, 429]
        refused = send("alice")
        assert refused.json()["code"] == "RATE_LIMITED" and refused.headers["Retry-After"] == "60"
        assert send("alan").status_code == 202  # another person still may, until the tenant is full
        assert send("alan").status_code == 429 and send("olga").status_code == 429
        assert send("bob", B).status_code == 202  # another tenant is not affected
        # a minute later the same person may again
        admin(f"UPDATE agent.run SET created_at = now() - interval '61 seconds' WHERE tenant_id = '{A}'")
        assert send("alice").status_code == 202
    admin(
        f"DELETE FROM agent.pending_work WHERE tenant_id IN ('{A}', '{B}'); "
        f"DELETE FROM agent.conversation WHERE tenant_id IN ('{A}', '{B}') AND title = 'api'"
    )


def test_t24_every_admin_route_refuses_a_member(call: Callable[..., Any]) -> None:
    limit = {"hard_limit": "1"}
    bodies: dict[tuple[str, str], dict[str, Any] | None] = {
        ("GET", "/api/v1/admin/budgets"): None,
        ("PUT", "/api/v1/admin/budgets/user"): limit,
        ("PUT", "/api/v1/admin/tenants/{tenant_id}/budget"): limit,
        ("DELETE", "/api/v1/admin/users/{user_id}/memory"): None,
        ("GET", "/api/v1/admin/audit"): None,
        ("GET", "/api/v1/admin/costs"): None,
        ("GET", "/api/v1/admin/catalogue"): None,
        ("GET", "/api/v1/admin/runs"): None,
        ("GET", "/api/v1/admin/runs/{run_id}"): None,
        ("GET", "/api/v1/admin/approvals"): None,
        ("GET", "/api/v1/admin/knowledge-sources"): None,
        ("GET", "/api/v1/admin/model-credentials"): None,
        ("PUT", "/api/v1/admin/model-credentials/{provider}"): {"key": "not-a-real-key"},
        ("DELETE", "/api/v1/admin/model-credentials/{provider}"): None,
        ("GET", "/api/v1/admin/agents"): None,
        # with a definition that is wrong and a name that is taken: a member is told neither (found by review)
        ("POST", "/api/v1/admin/agents"): {"slug": "support", "name": "Refused", "definition": {}},
        ("POST", "/api/v1/admin/agents/validate"): {"definition": {}},
        ("GET", "/api/v1/admin/agents/{slug}"): None,
        ("PATCH", "/api/v1/admin/agents/{slug}"): {"name": "Refused", "definition": {}},
        ("POST", "/api/v1/admin/agents/{slug}/clone"): {"slug": "support", "name": "Refused"},
        ("POST", "/api/v1/admin/agents/{slug}/publish"): {"changelog": "refused"},
        ("GET", "/api/v1/admin/agents/{slug}/versions"): None,
        ("GET", "/api/v1/admin/agents/{slug}/versions/{number}"): None,
        ("PUT", "/api/v1/admin/agents/{slug}/aliases/{alias}"): {"version": 1},
        ("POST", "/api/v1/admin/agents/{slug}/archive"): None,
    }
    # the committed description of the API, which `tasks.py check` holds equal to the code
    described = json.loads(Path("docs/api/openapi.json").read_text(encoding="utf-8"))["paths"]
    found = {(m.upper(), path) for path, methods in described.items() if "/admin/" in path for m in methods}
    assert found == set(bodies), "a new admin route: add it here, with a body that is valid"
    for (method, path), body in bodies.items():
        concrete = path.removeprefix("/api/v1").format(
            tenant_id=A,
            user_id=ALICE,
            slug="support",
            alias="production",
            number=1,
            provider="anthropic",
            run_id=A,
        )
        refused = call(method, concrete, "alice", A, **({"json": body} if body else {}))
        assert (refused.status_code, refused.json()["code"]) == (403, "FORBIDDEN"), (method, path)


def test_t20_what_people_write_and_their_tokens_stay_out_of_the_logs(
    call: Callable[..., Any], no_budgets: None
) -> None:
    import structlog
    from structlog.testing import capture_logs

    before = structlog.get_config()["wrapper_class"]
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(0))  # every level, for this test
    with capture_logs() as lines:
        conversation = call("POST", "/conversations", "alice", A, json={"title": "api"}).json()["id"]
        path = f"/conversations/{conversation}/messages"
        assert call("POST", path, "alice", A, json={"text": "the code word is HERON-5518"}).status_code == 202
        seen = stream(call, conversation)
        assert "HERON-5518" in next(data for _, kind, data in seen if kind == "message.completed")["text"]
        assert call("POST", path, "alice", A, json={}).status_code == 400
        assert call("GET", "/conversations", "nobody", A).status_code == 403
    structlog.configure(wrapper_class=before)
    logged = json.dumps(lines, default=str)
    assert len(lines) >= 4  # the service did log these requests
    assert "HERON-5518" not in logged and "eyJ" not in logged and "Bearer" not in logged


def test_an_administrator_reads_what_the_tenant_spent(call: Callable[..., Any], no_budgets: None) -> None:
    assert answer_to(call, "hello")[0] == "Mock answer to: hello"
    assert call("GET", "/admin/costs", "alice", A).status_code == 403
    assert call("GET", "/admin/costs?days=0", "olga", A).status_code == 400
    costs = call("GET", "/admin/costs?days=2", "olga", A).json()
    assert costs["days"] == 2 and costs["hard_limit"] == "50"
    assert {(row["model"], row["status"]) for row in costs["by_day"]} == {("mock", "OK")}
    assert str(ALICE) in [row["user_id"] for row in costs["by_person"]]
    spent, projected = Decimal(costs["spent_today"]), Decimal(costs["projected_today"])
    assert 0 < spent <= projected and costs["over_limit_projected"] is False
    # one dollar a day allowed and a rate that ends above it: said before it happens
    limit = {"hard_limit": format(spent * 2, "f")}
    path = f"/admin/tenants/{A}/budget"
    assert call("PUT", path, "root", A, json=limit, claims=PLATFORM_ADMIN).status_code == 204
    again = call("GET", "/admin/costs", "olga", A).json()
    assert again["over_limit_projected"] is (Decimal(again["projected_today"]) > spent * 2)


# --- what an administrator looks at (ADR-0026) --------------------------------------------------------------


FRESH = f"DELETE FROM agent.conversation WHERE tenant_id = '{A}'"


@pytest.fixture
def fresh() -> Iterator[None]:
    """Before, and after whether the test passed or not: a run left waiting for an approval made the next
    file's approval test fail with it, which looked like a test that fails now and then."""
    admin(FRESH)
    yield
    admin(FRESH)


def test_an_administrator_lists_runs_and_reads_one_without_what_was_said(
    call: Callable[..., Any], no_budgets: None, fresh: None
) -> None:
    canary = "the heron flies at dusk"
    assert answer_to(call, canary)[0] == f"Mock answer to: {canary}"
    second = call("POST", "/conversations", "alice", A, json={"title": "api"}).json()["id"]
    told = {"text": "remember that my plan is Team"}  # stops for the person's confirmation
    assert call("POST", f"/conversations/{second}/messages", "alice", A, json=told).status_code == 202
    for _ in range(100):
        listed = call("GET", "/admin/runs", "olga", A)
        if listed.json()[0]["status"] == "WAITING_APPROVAL":
            break
        time.sleep(0.1)
    assert listed.status_code == 200 and canary not in listed.text
    waiting, done = listed.json()  # newest first
    assert (waiting["status"], done["status"]) == ("WAITING_APPROVAL", "COMPLETED")
    assert done["agent"] is None and done["kind"] == "TURN" and done["user_id"] == str(ALICE)
    assert Decimal(done["cost"]) > 0 and done["model_attempts"] >= 1 and done["finished_at"]

    only = call("GET", "/admin/runs?status=COMPLETED&limit=1", "olga", A).json()
    assert [r["id"] for r in only] == [done["id"]]
    older = call("GET", "/admin/runs", "olga", A, params={"before": waiting["created_at"]}).json()
    # with the id as well, a run made in the same instant as the last of a page is not skipped
    exact = {"before": waiting["created_at"], "before_id": waiting["id"]}
    assert call("GET", "/admin/runs", "olga", A, params=exact).json() == older
    assert [r["id"] for r in older] == [done["id"]]
    assert call("GET", "/admin/runs?agent=support", "olga", A).json() == listed.json()
    assert call("GET", "/admin/runs?agent=nobody", "olga", A).json() == []
    assert call("GET", "/admin/runs?status=DONE", "olga", A).status_code == 400

    one = call("GET", f"/admin/runs/{done['id']}", "olga", A)
    detail = one.json()
    assert canary not in one.text and detail["trace_id"] is None  # tracing is off in tests
    assert [s["about"] for s in detail["steps"] if s["type"] == "node.entered"][:2] == [
        "precheck",
        "assemble_context",
    ]
    assert "message.delta" not in {s["type"] for s in detail["steps"]}
    assert {(a["model"], a["status"]) for a in detail["attempts"]} == {("mock", "OK")}
    assert sum(Decimal(a["cost"]) for a in detail["attempts"]) == Decimal(detail["cost"])
    assert detail["versions"]["prices"] and detail["approvals"] == []
    paused = call("GET", f"/admin/runs/{waiting['id']}", "olga", A).json()
    assert [(a["tool"], a["mode"], a["status"]) for a in paused["approvals"]] == [
        ("memory_write", "USER_CONFIRM", "PENDING")
    ]

    history = call("GET", "/admin/approvals", "olga", A)
    assert [a["run_id"] for a in history.json()] == [waiting["id"]] and "Team" not in history.text
    assert call("GET", "/admin/approvals?status=APPROVED", "olga", A).json() == []
    # and another tenant's run is not found, whoever asks
    assert call("GET", f"/admin/runs/{done['id']}", "olga", B).status_code in (403, 404)
    assert call("GET", f"/admin/runs/{A}", "olga", A).status_code == 404
    # two runs made in the same instant: each page has one, none is lost and none comes twice
    admin(f"UPDATE agent.run SET created_at = '2026-01-01T00:00:00Z' WHERE tenant_id = '{A}'")
    first = call("GET", "/admin/runs?limit=1", "olga", A).json()
    cursor = {"before": first[0]["created_at"], "before_id": first[0]["id"]}
    second = call("GET", "/admin/runs", "olga", A, params=cursor).json()
    assert {r["id"] for r in first + second} == {waiting["id"], done["id"]} and len(first + second) == 2
    assert call("GET", "/admin/runs", "olga", A, params={"before_id": done["id"]}).status_code == 400


def test_an_administrator_sees_the_tenants_knowledge_sources(call: Callable[..., Any]) -> None:
    admin(
        f"DELETE FROM agent.knowledge_source WHERE tenant_id IN ('{A}', '{B}'); "
        "INSERT INTO agent.knowledge_source (tenant_id, audience, dataset_id, name, created_by, provider) "
        "VALUES "
        f"('{A}', 'customer', 'ds-1', 'customer', 'test', 'ragflow'), "
        f"('{A}', 'customer', 'col-1', 'customer', 'test', 'r2r'), "
        f"('{B}', 'staff', 'ds-2', 'staff', 'test', 'ragflow')"
    )
    seen = call("GET", "/admin/knowledge-sources", "olga", A).json()
    assert (seen["provider"], seen["configured"]) == ("ragflow", False)
    assert [(s["provider"], s["audience"], s["dataset_id"]) for s in seen["sources"]] == [
        ("r2r", "customer", "col-1"),
        ("ragflow", "customer", "ds-1"),
    ]
    admin(f"DELETE FROM agent.knowledge_source WHERE tenant_id IN ('{A}', '{B}')")


def test_a_stopped_release_refuses_a_new_message_and_stores_nothing(
    settings: Any, seeded: None, key: rsa.RSAPrivateKey, token: Callable[..., str]
) -> None:
    """RUNS_ENABLED=false (part of G01-10)."""
    headers = {"Authorization": f"Bearer {token(sub='alice')}", "X-Tenant-ID": str(A)}
    with make_client(settings.model_copy(update={"runs_enabled": False}), key) as client:
        made = client.post("/api/v1/conversations", headers=headers, json={"title": "api"}).json()
        refused = client.post(
            f"/api/v1/conversations/{made['id']}/messages", headers=headers, json={"text": "hi"}
        )
        assert (refused.status_code, refused.json()["code"]) == (503, "RUNS_DISABLED")
        assert client.get(f"/api/v1/conversations/{made['id']}/messages", headers=headers).json() == []
    admin(f"DELETE FROM agent.conversation WHERE tenant_id = '{A}' AND title = 'api'")

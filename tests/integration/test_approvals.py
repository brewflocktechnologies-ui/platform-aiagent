"""A tool that writes, and the person who must agree to it, through the API: every outcome of an approval
(approve, reject, edit, expire, cancel) and that only the person it belongs to decides a confirmation."""

import time
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from tests.conftest import make_client
from tests.integration.conftest import ALICE, A, B, admin, wipe

pytestmark = pytest.mark.integration
FORGET = f"DELETE FROM agent.memory_fact WHERE tenant_id IN ('{A}', '{B}')"


@pytest.fixture(autouse=True)
def clean(seeded: None) -> Iterator[None]:
    wipe()
    admin(FORGET)
    yield
    wipe()
    admin(FORGET)


@pytest.fixture(scope="module")
def call(
    settings: Any, seeded: None, key: rsa.RSAPrivateKey, token: Callable[..., str]
) -> Iterator[Callable[..., Any]]:
    live = settings.model_copy(update={"db_pool_max": 6, "run_workers": True})
    with make_client(live, key) as client:

        def request(method: str, path: str, subject: str, tenant: UUID, **kwargs: Any) -> Any:
            headers = {"Authorization": f"Bearer {token(sub=subject)}", "X-Tenant-ID": str(tenant)}
            return client.request(method, f"/api/v1{path}", headers=headers, **kwargs)

        yield request


def until(done: Callable[[], Any], what: str) -> Any:
    for _ in range(150):
        if found := done():
            return found
        time.sleep(0.1)
    raise AssertionError(f"waited in vain for {what}")


def asked_to_remember(call: Callable[..., Any]) -> tuple[str, dict[str, Any]]:
    """Alice asks the agent to remember her plan; the run stops at her confirmation."""
    conversation = call("POST", "/conversations", "alice", A, json={"title": "lifecycle"}).json()["id"]
    sent = call(
        "POST",
        f"/conversations/{conversation}/messages",
        "alice",
        A,
        json={"text": "remember that my plan is Team"},
    )
    assert sent.status_code == 202
    (approval,) = until(lambda: call("GET", "/approvals", "alice", A).json(), "the approval")
    # The approval is written one transaction before the run parks on it. Until it has, the run is RUNNING
    # and a cancel is only asked for, not done (`runs.cancel`), which is not the state these tests are about:
    # the pause racing a decision is tested in test_lifecycle.py
    until(
        lambda: admin(
            f"SELECT 1 FROM agent.run WHERE id = '{approval['run_id']}' AND status = 'WAITING_APPROVAL'"
        ),
        "the run to stop at the approval",
    )
    return conversation, approval


def answer(call: Callable[..., Any], conversation: str) -> str:
    said = until(
        lambda: call("GET", f"/conversations/{conversation}/messages", "alice", A).json()[1:],
        "the answer",
    )
    return str(said[0]["content"])


def facts(call: Callable[..., Any]) -> list[tuple[str, str]]:
    return [(f["key"], f["value"]) for f in call("GET", "/memory", "alice", A).json()["facts"]]


def decide(
    call: Callable[..., Any], approval: dict[str, Any], who: str = "alice", tenant: UUID = A, **body: Any
) -> Any:
    return call("POST", f"/approvals/{approval['id']}/decision", who, tenant, json=body)


def test_a_confirmed_fact_is_saved_once_and_only_its_owner_decides(call: Callable[..., Any]) -> None:
    conversation, approval = asked_to_remember(call)
    assert (approval["tool"], approval["arguments"], approval["mode"]) == (
        "memory_write",
        {"key": "plan", "value": "Team"},
        "USER_CONFIRM",
    )
    assert facts(call) == []  # nothing is written while it waits

    # T11: not another member, not the tenant's owner with the right to approve, not another tenant
    for who, tenant in (("alan", A), ("olga", A), ("bob", B)):
        assert call("GET", "/approvals", who, tenant).json() == []
        assert decide(call, approval, who, tenant, decision="approve").status_code == 404
    assert facts(call) == []

    assert decide(call, approval, decision="approve").json() == {"status": "APPROVED"}
    assert "Saved: plan = Team" in answer(call, conversation)
    assert facts(call) == [("plan", "Team")]
    # the first decision counts
    assert decide(call, approval, decision="reject").status_code == 409
    assert call("GET", "/approvals", "alice", A).json() == []
    assert (
        admin(
            f"SELECT count(*) FROM agent.approval WHERE id = '{approval['id']}' AND consumed_at IS NOT NULL"
        )
        == "1"
    )


def test_a_rejected_fact_is_not_saved_and_the_model_is_told(call: Callable[..., Any]) -> None:
    conversation, approval = asked_to_remember(call)
    assert decide(call, approval, decision="reject", arguments={"key": "a", "value": "b"}).status_code == 400
    assert decide(call, approval, decision="reject").json() == {"status": "REJECTED"}
    assert "Not done: not approved" in answer(call, conversation)
    assert facts(call) == []


def test_an_edited_call_is_what_runs_and_an_invalid_edit_is_refused(call: Callable[..., Any]) -> None:
    conversation, approval = asked_to_remember(call)
    for bad in (
        {"key": "Not A Key", "value": "x"},
        {"key": "plan"},
        {"key": "plan", "value": "x", "user": "y"},
    ):
        assert decide(call, approval, decision="approve", arguments=bad).status_code == 422
    assert [a["id"] for a in call("GET", "/approvals", "alice", A).json()] == [approval["id"]]

    edited = {"key": "plan", "value": "Enterprise"}
    assert decide(call, approval, decision="approve", arguments=edited).status_code == 200
    assert "Saved: plan = Enterprise" in answer(call, conversation)
    assert facts(call) == [("plan", "Enterprise")]
    rows = admin(
        "SELECT string_agg(status || ':' || (arguments->>'value'), ',' ORDER BY created_at) "
        f"FROM agent.approval WHERE run_id = '{approval['run_id']}'"
    )
    assert rows == "SUPERSEDED:Team,APPROVED:Enterprise"
    assert decide(call, approval, decision="approve").status_code == 409  # the replaced one is closed


def test_an_approval_nobody_decides_expires_and_the_run_goes_on(call: Callable[..., Any]) -> None:
    conversation, approval = asked_to_remember(call)
    admin(
        f"UPDATE agent.approval SET expires_at = now() - interval '1 second' WHERE id = '{approval['id']}'; "
        f"UPDATE agent.pending_work SET due_at = now() WHERE ref_id = '{approval['id']}'"
    )
    assert call("GET", "/approvals", "alice", A).json() == []
    assert decide(call, approval, decision="approve").status_code == 409  # too late, even before the sweep
    assert "Not done: not approved" in answer(call, conversation)
    assert facts(call) == []
    assert admin(f"SELECT status FROM agent.approval WHERE id = '{approval['id']}'") == "EXPIRED"


def test_cancelling_the_run_closes_its_approval(call: Callable[..., Any]) -> None:
    _, approval = asked_to_remember(call)
    assert call("POST", f"/runs/{approval['run_id']}/cancel", "alice", A).json() == {"status": "CANCELLED"}
    assert decide(call, approval, decision="approve").status_code == 409
    assert facts(call) == [] and call("GET", "/approvals", "alice", A).json() == []


def test_t19_what_was_decided_and_done_is_on_record_without_its_content(call: Callable[..., Any]) -> None:
    admin(f"DELETE FROM agent.audit_event WHERE tenant_id = '{A}'")
    conversation, approval = asked_to_remember(call)
    edited = {"key": "plan", "value": "Enterprise-ZEBRA"}
    assert decide(call, approval, decision="approve", arguments=edited).status_code == 200
    answer(call, conversation)
    _, refused = asked_to_remember(call)
    assert decide(call, refused, decision="reject").status_code == 200
    assert call("DELETE", "/memory", "alice", A).status_code == 204

    assert call("GET", "/admin/audit", "alice", A).status_code == 403
    assert call("GET", "/admin/audit", "olga", B).status_code == 403
    events = call("GET", "/admin/audit", "olga", A).json()
    assert sorted(e["action"] for e in events) == [
        "approval.approved",
        "approval.edited",
        "approval.rejected",
        "memory.erased",
        "tool.executed",
    ]
    by = {e["action"]: e for e in events}
    assert {e["actor_user_id"] for e in events} == {str(ALICE)}
    assert by["tool.executed"]["details"]["tool"] == "memory_write"
    assert by["tool.executed"]["resource_id"] == approval["run_id"]
    assert by["approval.edited"]["details"]["was"] != by["approval.edited"]["details"]["now"]
    assert by["memory.erased"]["details"] == {"rows": 1}
    # names and hashes only: nothing a person wrote
    assert "ZEBRA" not in str(events) and "Team" not in str(events)

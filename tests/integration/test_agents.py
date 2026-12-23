"""The agent registry (ADR-0020): a tenant's own agents beside the one of the release, in one process.
A definition is published as a version that never changes, a run keeps the version it was queued with,
and what a tenant publishes can only choose among what the release offers."""

import time
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from agent_platform.persistence import agents, conversations
from agent_platform.persistence.db import Pool, Principal, tenant_transaction
from agent_platform.spec import digest_of, load_spec
from tests.conftest import make_client
from tests.integration.conftest import ALICE, NO_AGENTS, SPEC, A, B, admin, wipe

pytestmark = pytest.mark.integration
# What the release ships, as the service itself reads it (SPEC is pinned to the profile names of the tests)
SHIPPED = load_spec("agents/support.yaml").stored()
FORGET = (
    f"DELETE FROM agent.memory_fact WHERE tenant_id IN ('{A}', '{B}'); "
    f"DELETE FROM agent.conversation WHERE tenant_id IN ('{A}', '{B}'); " + NO_AGENTS
)


def definition(**changes: Any) -> dict[str, Any]:
    return SHIPPED | changes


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


def make(call: Callable[..., Any], slug: str, **changes: Any) -> None:
    """Olga, the tenant's administrator, makes an agent and publishes it."""
    body = {"slug": slug, "name": slug.capitalize(), "definition": definition(**changes)}
    assert call("POST", "/admin/agents", "olga", A, json=body).status_code == 201
    assert call("POST", f"/admin/agents/{slug}/publish", "olga", A, json={}).status_code == 201


def ask(
    call: Callable[..., Any], text: str, agent: str | None = None, conversation: str | None = None
) -> str:
    """Alice sends a message and waits for its run to end. Answers the conversation."""
    if conversation is None:
        body = {"title": "lifecycle"} | ({"agent": agent} if agent else {})
        made = call("POST", "/conversations", "alice", A, json=body)
        assert made.status_code == 201, made.text
        conversation = made.json()["id"]
    sent = call("POST", f"/conversations/{conversation}/messages", "alice", A, json={"text": text})
    assert sent.status_code == 202, sent.text
    return conversation


def answer(call: Callable[..., Any], conversation: str, turns: int = 1) -> str:
    def last() -> str | None:
        listed = call("GET", f"/conversations/{conversation}/messages", "alice", A).json()
        said = [m["content"] for m in listed if m["role"] == "ASSISTANT"]
        return said[-1] if len(said) >= turns else None

    return str(until(last, "the answer"))


def pinned(conversation: str) -> list[str]:
    """The spec each run of a conversation was answered with, oldest first."""
    rows = admin(
        "SELECT versions->>'spec' FROM agent.run "
        f"WHERE conversation_id = '{conversation}' ORDER BY created_at"
    )
    return [row.split("+")[0] for row in rows.splitlines()]


def test_two_agents_answer_side_by_side_each_with_its_own_tools(call: Callable[..., Any]) -> None:
    # An agent with no tool at all, beside the one of the release, which has a clock
    body = {"slug": "plain", "name": "Plain", "definition": definition(tools=[], instructions="Be plain.")}
    made = call("POST", "/admin/agents", "olga", A, json=body)
    assert made.status_code == 201 and made.json()["production_version"] is None

    # A draft answers nobody: it is not offered, and no conversation starts with it
    assert [a["slug"] for a in call("GET", "/agents", "alice", A).json()] == ["support"]
    refused = call("POST", "/conversations", "alice", A, json={"agent": "plain"})
    assert (refused.status_code, refused.json()["code"]) == (422, "AGENT_NOT_AVAILABLE")

    published = call("POST", "/admin/agents/plain/publish", "olga", A, json={"changelog": "first"})
    assert published.status_code == 201 and published.json()["version"] == 1
    offered = {a["slug"]: a for a in call("GET", "/agents", "alice", A).json()}
    assert set(offered) == {"support", "plain"}
    assert offered["support"]["builtin"] and not offered["plain"]["builtin"]

    mine = ask(call, "what time is it?", agent="plain")
    shipped = ask(call, "what time is it?")
    assert answer(call, mine) == "Mock answer to: what time is it?"
    assert answer(call, shipped).startswith("The tool says: <tool_result>")
    assert pinned(mine) == ["plain@1"]
    assert pinned(shipped) == [f"support@{SPEC.version}"]


def test_a_run_keeps_the_version_it_was_queued_with_across_an_approval(call: Callable[..., Any]) -> None:
    make(call, "keeper")
    conversation = ask(call, "remember that my plan is Team", agent="keeper")
    (waiting,) = until(lambda: call("GET", "/approvals", "alice", A).json(), "the approval")

    # While the run waits for Alice, the agent loses the tool the run is about to use
    changed = call("PATCH", "/admin/agents/keeper", "olga", A, json={"definition": definition(tools=[])})
    assert changed.status_code == 200
    assert call("POST", "/admin/agents/keeper/publish", "olga", A, json={}).json()["version"] == 2

    decided = call("POST", f"/approvals/{waiting['id']}/decision", "alice", A, json={"decision": "approve"})
    assert decided.status_code == 200
    answer(call, conversation)
    facts = call("GET", "/memory", "alice", A).json()["facts"]
    assert [(f["key"], f["value"]) for f in facts] == [("plan", "Team")]

    # The next message is answered by the new version, which no longer has the tool
    ask(call, "remember that my seat is 12", conversation=conversation)
    assert answer(call, conversation, turns=2) == "Mock answer to: remember that my seat is 12"
    assert pinned(conversation) == ["keeper@1", "keeper@2"]
    assert call("GET", "/approvals", "alice", A).json() == []


def test_moving_production_back_undoes_a_publication(call: Callable[..., Any]) -> None:
    make(call, "roller")
    call("PATCH", "/admin/agents/roller", "olga", A, json={"definition": definition(tools=[])})
    assert call("POST", "/admin/agents/roller/publish", "olga", A, json={}).json()["version"] == 2
    conversation = ask(call, "what time is it?", agent="roller")
    assert answer(call, conversation) == "Mock answer to: what time is it?"

    assert (
        call("PUT", "/admin/agents/roller/aliases/production", "olga", A, json={"version": 9}).status_code
        == 404
    )
    assert (
        call("PUT", "/admin/agents/roller/aliases/production", "olga", A, json={"version": 1}).status_code
        == 204
    )
    ask(call, "what time is it?", conversation=conversation)
    assert answer(call, conversation, turns=2).startswith("The tool says: <tool_result>")
    assert pinned(conversation) == ["roller@2", "roller@1"]

    listed = call("GET", "/admin/agents/roller/versions", "olga", A).json()
    assert [v["version"] for v in listed] == [2, 1]
    first = call("GET", "/admin/agents/roller/versions/1", "olga", A).json()
    assert first["definition"] == SHIPPED and first["digest"] == digest_of(SHIPPED)
    # Newest first. The audit log is never emptied, so only what this test did is looked at
    actions = [e["action"] for e in call("GET", "/admin/audit", "olga", A).json()]
    assert actions[:4] == ["agent.alias_moved", "agent.published", "agent.published", "agent.created"]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"tools": ["clock_now", "drop_database"]}, "tools.1"),
        ({"tools": ["clock_now", "clock_now"]}, "tools.1"),
        ({"profile": "galactic"}, "profile"),
        ({"triage_profile": "galactic"}, "triage_profile"),
        ({"limits": SHIPPED["limits"] | {"max_run_cost": "500"}}, "limits.max_run_cost"),
        ({"limits": SHIPPED["limits"] | {"max_model_calls": 10_000}}, "limits.max_model_calls"),
    ],
)
def test_a_definition_can_only_choose_among_what_the_release_offers(
    call: Callable[..., Any], changes: dict[str, Any], field: str
) -> None:
    wrong = definition(**changes)
    checked = call("POST", "/admin/agents/validate", "olga", A, json={"definition": wrong}).json()
    assert not checked["valid"] and [p["field"] for p in checked["problems"]] == [field]

    # Its shape is right, so it is kept as a draft; it is never published
    made = call(
        "POST", "/admin/agents", "olga", A, json={"slug": "wrong", "name": "Wrong", "definition": wrong}
    )
    assert made.status_code == 201
    refused = call("POST", "/admin/agents/wrong/publish", "olga", A, json={})
    assert (refused.status_code, refused.json()["code"]) == (422, "INVALID_DEFINITION")
    assert [e["field"] for e in refused.json()["errors"]] == [field]
    assert call("GET", "/admin/agents/wrong/versions", "olga", A).json() == []


def test_a_draft_of_the_wrong_shape_is_not_kept_and_its_values_are_not_echoed(
    call: Callable[..., Any],
) -> None:
    secret = "HERON-5518"
    wrong = definition(surprise=secret) | {"instructions": ""}
    refused = call(
        "POST", "/admin/agents", "olga", A, json={"slug": "odd", "name": "Odd", "definition": wrong}
    )
    assert (refused.status_code, refused.json()["code"]) == (422, "INVALID_DEFINITION")
    assert {e["field"] for e in refused.json()["errors"]} == {"instructions", "surprise"}
    assert secret not in refused.text
    assert call("GET", "/admin/agents/odd", "olga", A).status_code == 404
    assert call("POST", "/admin/agents/validate", "olga", A, json={"definition": SHIPPED}).json()["valid"]


def test_the_agent_of_the_release_is_cloned_not_changed(call: Callable[..., Any]) -> None:
    shipped = call("GET", "/admin/agents/support", "olga", A).json()
    assert shipped["builtin"] and shipped["id"] is None and shipped["production_version"] == SPEC.version
    for method, path, body in (
        ("PATCH", "/admin/agents/support", {"name": "Mine"}),
        ("POST", "/admin/agents/support/publish", {}),
        ("PUT", "/admin/agents/support/aliases/production", {"version": 1}),
        ("POST", "/admin/agents/support/archive", None),
    ):
        refused = call(method, path, "olga", A, **({"json": body} if body is not None else {}))
        assert (refused.status_code, refused.json()["code"]) == (409, "BUILTIN_AGENT"), path
    taken = call("POST", "/admin/agents", "olga", A, json={"slug": "support", "name": "Mine"})
    assert (taken.status_code, taken.json()["code"]) == (409, "SLUG_TAKEN")

    clone = {"slug": "billing", "name": "Billing"}
    made = call("POST", "/admin/agents/support/clone", "olga", A, json=clone)
    assert made.status_code == 201 and made.json()["draft"] == SHIPPED
    assert call("POST", "/admin/agents/support/clone", "olga", A, json=clone).json()["code"] == "SLUG_TAKEN"
    assert call("POST", "/admin/agents/billing/publish", "olga", A, json={}).status_code == 201
    again = call("POST", "/admin/agents/billing/publish", "olga", A, json={})
    assert (again.status_code, again.json()["code"]) == (409, "NOTHING_TO_PUBLISH")

    # A clone of a clone records where it came from
    second = call(
        "POST", "/admin/agents/billing/clone", "olga", A, json={"slug": "refunds", "name": "Refunds"}
    )
    assert second.json()["parent_agent_id"] == call("GET", "/admin/agents/billing", "olga", A).json()["id"]


def test_two_people_editing_a_draft_do_not_overwrite_each_other(call: Callable[..., Any]) -> None:
    made = call(
        "POST", "/admin/agents", "olga", A, json={"slug": "shared", "name": "Shared", "definition": SHIPPED}
    ).json()
    read = made["draft_updated_at"]
    first = {"definition": definition(instructions="One."), "unchanged_since": read}
    assert call("PATCH", "/admin/agents/shared", "olga", A, json=first).status_code == 200
    late = {"definition": definition(instructions="Two."), "unchanged_since": read}
    refused = call("PATCH", "/admin/agents/shared", "olga", A, json=late)
    assert (refused.status_code, refused.json()["code"]) == (409, "DRAFT_CHANGED")
    assert call("GET", "/admin/agents/shared", "olga", A).json()["draft"]["instructions"] == "One."


def test_an_archived_agent_starts_no_new_conversation_and_finishes_its_own(call: Callable[..., Any]) -> None:
    make(call, "retiring", tools=[])
    conversation = ask(call, "hello", agent="retiring")
    answer(call, conversation)
    assert call("POST", "/admin/agents/retiring/archive", "olga", A).status_code == 204
    assert "retiring" not in [a["slug"] for a in call("GET", "/agents", "alice", A).json()]
    assert "retiring" in [a["slug"] for a in call("GET", "/admin/agents", "olga", A).json()]
    assert call("POST", "/conversations", "alice", A, json={"agent": "retiring"}).status_code == 422
    ask(call, "still there?", conversation=conversation)
    assert answer(call, conversation, turns=2) == "Mock answer to: still there?"


def test_t2_an_agent_belongs_to_its_tenant(call: Callable[..., Any], settings: Any) -> None:
    make(call, "private")
    # Bob, of another tenant, is not offered it and cannot start a conversation with it
    assert [a["slug"] for a in call("GET", "/agents", "bob", B).json()] == ["support"]
    refused = call("POST", "/conversations", "bob", B, json={"agent": "private"})
    assert (refused.status_code, refused.json()["code"]) == (422, "AGENT_NOT_AVAILABLE")
    # Alice is a member, not an administrator: she uses agents and manages none
    assert call("GET", "/admin/agents/private", "alice", A).status_code == 403

    from tests.integration.conftest import run

    async def work(pool: Pool) -> None:
        async with tenant_transaction(pool, A) as conn:
            mine = await agents.get(conn, A, "private")
        assert mine is not None
        version_id = UUID(admin(f"SELECT id FROM agent.agent_version WHERE agent_id = '{mine.id}'"))
        async with tenant_transaction(pool, B) as conn:
            assert await agents.get(conn, B, "private") is None
            assert await agents.usable(conn, B, "private") is None
            assert await agents.published(conn, B, version_id) is None
            # Tenant B cannot answer one of its conversations with tenant A's agent
            with pytest.raises(Exception, match="conversation_agent_fk"):
                await conversations.create(conn, Principal(B, ALICE, frozenset()), "stolen", mine.id)

    run(settings, work)


# --- what a definition says beyond tools and limits (ADR-0021) ----------------------------------------

TICKET: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "urgency": {"enum": ["low", "high"]},
        "tags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["reply", "urgency"],
    "additionalProperties": False,
}


def test_an_answer_of_a_fixed_shape_is_that_shape_or_the_run_fails(call: Callable[..., Any]) -> None:
    make(call, "shaped", tools=[], output={"response_schema": TICKET}, sampling={"temperature": 0.1})
    conversation = ask(call, "my invoice is wrong", agent="shaped")
    import json

    answered = json.loads(answer(call, conversation))
    assert answered == {"reply": "Mock answer to: my invoice is wrong", "urgency": "low", "tags": []}

    # The mock model follows types and nothing finer: this shape it cannot keep to
    strict = TICKET | {"properties": {"reply": {"type": "string", "maxLength": 3}}, "required": ["reply"]}
    make(call, "strict", tools=[], output={"response_schema": strict})
    failing = ask(call, "my invoice is wrong", agent="strict")

    def ended() -> str:
        return admin(
            f"SELECT status FROM agent.run WHERE conversation_id = '{failing}' AND status = 'FAILED'"
        )

    assert until(ended, "the run to fail") == "FAILED"
    # asked once more, then given up: two answering calls, and no answer of the wrong shape is stored
    again = admin(
        "SELECT string_agg(payload->>'again', ',' ORDER BY id) FROM agent.run_event "
        f"WHERE conversation_id = '{failing}' AND type = 'answer.misshapen'"
    )
    assert again == "true,false"
    listed = call("GET", f"/conversations/{failing}/messages", "alice", A).json()
    assert [m["role"] for m in listed] == ["USER"]


def test_an_agent_may_ask_for_more_agreement_about_a_tool_never_for_less(call: Callable[..., Any]) -> None:
    # The clock needs nobody's agreement by itself; this agent asks the person first
    make(call, "careful", tool_rules={"clock_now": {"approval": "USER_CONFIRM", "timeout": 3}})
    conversation = ask(call, "what time is it?", agent="careful")
    (waiting,) = until(lambda: call("GET", "/approvals", "alice", A).json(), "the approval")
    assert waiting["tool"] == "clock_now"
    agreed = call("POST", f"/approvals/{waiting['id']}/decision", "alice", A, json={"decision": "approve"})
    assert agreed.status_code == 200
    assert answer(call, conversation).startswith("The tool says: <tool_result>")

    for rules, field, problem in (
        ({"memory_write": {"approval": None}}, None, None),  # nothing changed: allowed
        ({"drop_database": {"timeout": 5}}, "tool_rules.drop_database", "not among this agent's tools"),
    ):
        checked = call(
            "POST", "/admin/agents/validate", "olga", A, json={"definition": definition(tool_rules=rules)}
        ).json()
        assert [(p["field"], p["problem"]) for p in checked["problems"]] == (
            [(field, problem)] if field else []
        )
    # "NONE" is not a value a rule can have: a tool that needs agreement cannot be given less
    lowered = definition(tool_rules={"memory_write": {"approval": "NONE"}})
    checked = call("POST", "/admin/agents/validate", "olga", A, json={"definition": lowered}).json()
    assert [p["field"] for p in checked["problems"]] == ["tool_rules.memory_write.approval"]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"output": {"response_schema": {"type": "string"}}}, "output.response_schema"),
        ({"output": {"response_schema": {"type": "object", "properties": 7}}}, "output.response_schema"),
        (
            {"output": {"response_schema": {"type": "object", "properties": {"a": {"pattern": "^(a+)+$"}}}}},
            "output.response_schema",
        ),
        ({"sampling": {"temperature": 9}}, "sampling.temperature"),
        ({"sampling": {"top_p": 0}}, "sampling.top_p"),
        ({"wording": {"budget": ""}}, "wording.budget"),
    ],
)
def test_the_finer_parts_of_a_definition_are_checked(
    call: Callable[..., Any], changes: dict[str, Any], field: str
) -> None:
    checked = call(
        "POST", "/admin/agents/validate", "olga", A, json={"definition": definition(**changes)}
    ).json()
    assert not checked["valid"] and [p["field"] for p in checked["problems"]] == [field]


def test_an_agent_refuses_in_its_own_words(call: Callable[..., Any]) -> None:
    limits = SHIPPED["limits"] | {"max_input_chars": 10}
    make(call, "terse", limits=limits, wording={"too_long": "Kurz, bitte."})
    conversation = ask(call, "this message is longer than ten characters", agent="terse")
    assert answer(call, conversation) == "Kurz, bitte."
    # Found by review: such a run read as any answered one. Its reason now says what stopped it
    stopped = call("GET", "/admin/runs?agent=terse&limit=1", "olga", A).json()[0]
    assert (stopped["status"], stopped["reason"]) == ("COMPLETED", "message too long")


def test_an_agent_that_promised_a_shape_fails_where_it_has_only_a_sentence(call: Callable[..., Any]) -> None:
    """Found by review: stopped by a limit, it ended COMPLETED with words where JSON was promised."""
    limits = SHIPPED["limits"] | {"max_input_chars": 10}
    make(call, "curt", tools=[], limits=limits, output={"response_schema": TICKET})
    ask(call, "this message is longer than ten characters", agent="curt")

    def ended() -> dict[str, Any] | None:
        listed = call("GET", "/admin/runs?agent=curt&limit=1", "olga", A).json()
        return listed[0] if listed and listed[0]["status"] in ("FAILED", "COMPLETED") else None

    run = until(ended, "the run to end")
    assert (run["status"], run["reason"]) == ("FAILED", "message too long")


def test_the_catalogue_names_what_a_definition_may_use(call: Callable[..., Any]) -> None:
    shown = call("GET", "/admin/catalogue", "olga", A).json()
    tools = {tool["name"]: tool for tool in shown["tools"]}
    assert set(SHIPPED["tools"]) <= set(tools)
    assert (tools["memory_write"]["approval"], tools["memory_write"]["writes"]) == ("USER_CONFIRM", True)
    assert (tools["clock_now"]["approval"], tools["clock_now"]["writes"]) == ("NONE", False)
    assert tools["knowledge_search"]["arguments"]["properties"]["query"]["type"] == "string"
    assert {SHIPPED["profile"], SHIPPED["triage_profile"]} <= {p["name"] for p in shown["profiles"]}
    assert shown["ceilings"]["max_model_calls"] == "20" and shown["approvals"][0] == "NONE"
    # What each model of a profile is known to do, so that a form can say what will be refused
    behind = {model for profile in shown["profiles"] for model in profile["models"]}
    assert set(shown["capabilities"]) == behind
    assert all("temperature" in known for known in shown["capabilities"].values())


def test_every_list_is_read_page_by_page_the_same_way(call: Callable[..., Any]) -> None:
    """Found by review: runs had a cursor, the other lists a limit or nothing."""
    for slug in ("alpha", "beta"):
        make(call, slug, tools=[])
    changed = {"definition": definition(tools=[], sampling={"temperature": 0.2})}
    assert call("PATCH", "/admin/agents/alpha", "olga", A, json=changed).status_code == 200
    assert call("POST", "/admin/agents/alpha/publish", "olga", A, json={}).status_code == 201

    def slugs(**params: Any) -> list[str]:
        return [a["slug"] for a in call("GET", "/admin/agents", "olga", A, params=params).json()]

    everything = slugs()
    assert everything[0] == "support" and {"alpha", "beta"} <= set(everything)
    first = slugs(limit=1)
    assert first == ["support", everything[1]]  # the agent of the release, then one of the tenant's
    assert slugs(after=first[-1]) == everything[2:]

    audit = call("GET", "/admin/audit", "olga", A).json()
    assert len(audit) >= 4
    walked: list[dict[str, Any]] = []
    cursor: dict[str, Any] = {}
    for _ in audit:
        page = call("GET", "/admin/audit", "olga", A, params={"limit": 1} | cursor).json()
        if not page:
            break
        walked += page
        cursor = {"before": page[0]["created_at"], "before_id": page[0]["id"]}
    assert [e["id"] for e in walked] == [e["id"] for e in audit]  # none twice, none lost
    assert call("GET", "/admin/audit", "olga", A, params={"before_id": audit[0]["id"]}).status_code == 400

    numbers = [v["version"] for v in call("GET", "/admin/agents/alpha/versions", "olga", A).json()]
    older = call("GET", "/admin/agents/alpha/versions", "olga", A, params={"before": numbers[0]}).json()
    assert [v["version"] for v in older] == numbers[1:]

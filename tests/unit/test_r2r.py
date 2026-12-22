"""R2R behind the knowledge port (ADR-0025), against a transport that answers as R2R's source says it does."""

import asyncio
import json
from typing import Any

import httpx
import pytest

from agent_platform.knowledge import Unavailable
from agent_platform.knowledge.providers import connect
from agent_platform.knowledge.r2r import R2RKnowledge
from agent_platform.knowledge.ragflow import RagflowKnowledge
from tests.conftest import make_settings

A, B = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"


def chunk(collections: list[str], score: float, text: str = "Annual plans are refundable.") -> dict[str, Any]:
    return {
        "id": "c-1",
        "document_id": "doc-1",
        "collection_ids": collections,
        "score": score,
        "text": text,
        "metadata": {"title": "refunds.md"},
    }


def r2r(reply: Any, seen: list[httpx.Request] | None = None, floor: float | None = None) -> R2RKnowledge:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)

    return R2RKnowledge("http://r2r:7272", "pk.the-key", floor, httpx.MockTransport(handle))


def found(chunks: list[dict[str, Any]]) -> dict[str, Any]:
    return {"results": {"chunk_search_results": chunks}}


def test_a_search_names_its_collections_and_asks_for_meaning_only() -> None:
    seen: list[httpx.Request] = []
    passages = asyncio.run(r2r(found([chunk([A], 0.8)]), seen).search("can I get a refund", {A}, 5, 0.4))
    (request,) = seen
    asked = json.loads(request.content)
    assert (request.method, request.url.path) == ("POST", "/v3/retrieval/search")
    assert request.headers["Authorization"] == "Bearer pk.the-key"
    assert asked["query"] == "can I get a refund"
    assert asked["search_settings"]["filters"] == {"collection_ids": {"$overlap": [A]}}
    assert asked["search_settings"]["limit"] == 5 and not asked["search_settings"]["use_hybrid_search"]
    (one,) = passages
    assert (one.text, one.document_id, one.document, one.dataset_id, one.score) == (
        "Annual plans are refundable.",
        "doc-1",
        "refunds.md",
        A,
        0.8,
    )


def test_without_datasets_nothing_is_asked() -> None:
    seen: list[httpx.Request] = []
    assert asyncio.run(r2r(found([chunk([A], 0.9)]), seen).search("refund", set(), 5, 0.4)) == []
    assert seen == []


def test_t4_a_passage_of_a_collection_that_was_not_asked_for_is_dropped() -> None:
    reply = found(
        [chunk([B], 0.99, "theirs"), chunk([B, A], 0.7, "shared with ours"), chunk([A], 0.9, "ours")]
    )
    passages = asyncio.run(r2r(reply).search("refund", {A}, 5, 0.4))
    assert [(p.text, p.dataset_id) for p in passages] == [("ours", A), ("shared with ours", A)]


def test_the_floor_is_the_agents_unless_this_knowledge_base_has_its_own() -> None:
    reply = found([chunk([A], 0.5), chunk([A], 0.3)])
    assert len(asyncio.run(r2r(reply).search("refund", {A}, 5, 0.4))) == 1
    assert len(asyncio.run(r2r(reply, floor=0.2).search("refund", {A}, 5, 0.4))) == 2
    assert asyncio.run(r2r(reply, floor=0.6).search("refund", {A}, 5, 0.4)) == []


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(500, json={}),
        httpx.Response(401, json={}),
        httpx.ConnectError("down"),
        httpx.Response(200, text="<html>"),
    ],
)
def test_r2r_away_or_refusing_is_unavailable_not_an_empty_answer(reply: Any) -> None:
    with pytest.raises(Unavailable):
        asyncio.run(r2r(reply).search("refund", {A}, 5, 0.4))


def test_a_document_goes_into_the_tenants_collection_and_its_passages_are_counted() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v3/collections":
            return httpx.Response(200, json={"results": {"id": A}})
        if request.url.path == "/v3/documents":
            return httpx.Response(
                202, json={"results": {"document_id": "doc-9", "message": "ok", "task_id": None}}
            )
        return httpx.Response(200, json={"results": [{}], "total_entries": 7})

    knowledge = R2RKnowledge("http://r2r:7272", "pk.the-key", None, httpx.MockTransport(handle))
    assert asyncio.run(knowledge.create_dataset("tenant-customer")) == A
    assert asyncio.run(knowledge.add_document(A, "refunds.md", b"Annual plans are refundable.")) == 7
    upload = seen[1].content.decode()
    assert f'["{A}"]' in upload and "run_with_orchestration" in upload and "refunds.md" in upload
    assert seen[2].url.path == "/v3/documents/doc-9/chunks"


def test_the_setting_chooses_the_knowledge_base() -> None:
    assert connect(make_settings()) is None
    ragflow = connect(make_settings(ragflow_url="http://ragflow", ragflow_api_key="k"))
    assert isinstance(ragflow, RagflowKnowledge) and ragflow.provider == "ragflow"
    chosen = make_settings(
        knowledge_provider="r2r",
        r2r_url="http://r2r:7272",
        r2r_api_key="pk.k",
        ragflow_url="http://ragflow",
        ragflow_api_key="k",
    )
    assert isinstance(found_ := connect(chosen), R2RKnowledge) and found_.provider == "r2r"
    assert (
        connect(make_settings(knowledge_provider="r2r", ragflow_url="http://ragflow", ragflow_api_key="k"))
        is None
    )


def test_a_floor_compose_leaves_empty_is_no_floor() -> None:
    assert make_settings(r2r_score_floor="").r2r_score_floor is None
    assert make_settings(r2r_score_floor="0.35").r2r_score_floor == 0.35

"""R2R behind the knowledge port, over its HTTP API (v3). A dataset here is an R2R collection. Only
collections, documents and chunk search are used: no answer is asked of R2R, the agent writes its own.

Read from R2R's source (SciPhi-AI/R2R, main, 2026-12-22); not yet run against a server (ADR-0025).
"""

import json
from collections.abc import Collection
from typing import Any

import httpx

from agent_platform.knowledge import Passage, Unavailable
from agent_platform.observability.logging import log


class R2RKnowledge:
    provider = "r2r"

    def __init__(
        self,
        url: str,
        key: str,
        floor: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """`floor`: this knowledge base's own evidence floor, in place of the agent's. Its scores are
        1 - cosine distance, another scale than RAGFlow's: measure it with `knowledge-eval` first."""
        self._floor = floor
        self._http = httpx.AsyncClient(
            base_url=f"{url}/v3",
            headers={"Authorization": f"Bearer {key}"},  # an R2R API key is sent as a bearer token
            timeout=httpx.Timeout(20, connect=3),
            transport=transport,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _call(self, method: str, path: str, **given: Any) -> Any:
        try:
            response = await self._http.request(method, path, **given)
            body = response.json() if response.status_code in (200, 202) else None
        except (httpx.HTTPError, ValueError) as error:
            raise Unavailable(type(error).__name__) from error
        if not isinstance(body, dict):
            raise Unavailable(f"status {response.status_code}")
        return body

    async def search(self, query: str, datasets: Collection[str], top_k: int, floor: float) -> list[Passage]:
        if not datasets:
            return []  # never a search without a scope
        floor = self._floor if self._floor is not None else floor
        body = await self._call(
            "POST",
            "/retrieval/search",
            json={
                "query": query,
                "search_mode": "custom",
                "search_settings": {
                    # Meaning only: a hybrid search scores by rank, which no floor can be set on
                    "use_semantic_search": True,
                    "use_hybrid_search": False,
                    "use_fulltext_search": False,
                    "filters": {"collection_ids": {"$overlap": sorted(datasets)}},
                    "limit": top_k,
                    "include_scores": True,
                    "graph_settings": {"enabled": False},
                },
            },
        )
        found = []
        for chunk in (body.get("results") or {}).get("chunk_search_results") or []:
            # A chunk may be in several collections: the first one that was asked for is its dataset
            mine = [str(c) for c in chunk.get("collection_ids") or [] if str(c) in datasets]
            if not mine:
                # Never expected. A passage of a collection that was not asked for is dropped and reported
                log.error(
                    "knowledge_foreign_passage",
                    dataset_ids=[str(c) for c in chunk.get("collection_ids") or []],
                )
                continue
            score = float(chunk.get("score") or 0)
            if score >= floor:
                title = (chunk.get("metadata") or {}).get("title")
                found.append(
                    Passage(
                        str(chunk.get("text") or ""),
                        str(chunk.get("document_id") or ""),
                        str(title or ""),
                        mine[0],
                        score,
                    )
                )
        return sorted(found, key=lambda p: -p.score)[:top_k]

    # --- ingestion (the `ingest` command) ---------------------------------------------------------------

    async def create_dataset(self, name: str) -> str:
        body = await self._call("POST", "/collections", json={"name": name})
        return str(body["results"]["id"])

    async def delete_dataset(self, dataset_id: str) -> None:
        await self._call("DELETE", f"/collections/{dataset_id}")

    async def add_document(self, dataset_id: str, name: str, content: bytes, wait: float = 300) -> int:
        """Uploads one document, waits while R2R parses and embeds it, and returns its number of passages."""
        body = await self._call(
            "POST",
            "/documents",
            files={"file": (name, content)},
            data={
                "collection_ids": json.dumps([dataset_id]),
                "metadata": json.dumps({"title": name}),
                "run_with_orchestration": "false",  # answered when the document is ready
            },
            timeout=wait,
        )
        results = body.get("results")
        document_id = (results if isinstance(results, dict) else body).get("document_id")
        if not document_id:
            raise Unavailable(f"document {name}: no id")
        chunks = await self._call("GET", f"/documents/{document_id}/chunks", params={"limit": 1})
        return int(chunks.get("total_entries") or 0)

"""RAGFlow behind the knowledge port, over its HTTP API (v1.1.0). Only datasets, documents and retrieval
are used. RAGFlow answers 200 with a failing `code` in the body for many errors: that is an error here.
"""

import asyncio
from collections.abc import Collection
from typing import Any

import httpx

from agent_platform.knowledge import Passage, Unavailable
from agent_platform.observability.logging import log


class RagflowKnowledge:
    provider = "ragflow"

    def __init__(self, url: str, key: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = httpx.AsyncClient(
            base_url=f"{url}/api/v1",
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(20, connect=3),
            transport=transport,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _call(self, method: str, path: str, **given: Any) -> Any:
        try:
            response = await self._http.request(method, path, **given)
            body = response.json() if response.status_code == 200 else {}
        except (httpx.HTTPError, ValueError) as error:
            raise Unavailable(type(error).__name__) from error
        if not isinstance(body, dict) or body.get("code") != 0:
            code = body.get("code") if isinstance(body, dict) else None
            raise Unavailable(f"status {response.status_code}, code {code}")
        return body.get("data")

    async def search(self, query: str, datasets: Collection[str], top_k: int, floor: float) -> list[Passage]:
        if not datasets:
            return []  # never a search without a scope
        data = await self._call(
            "POST",
            "/retrieval",
            json={
                "question": query,
                "dataset_ids": sorted(datasets),
                "page_size": top_k,
                # Order: meaning first, shared words second (questions are short). Measured on
                # evals/knowledge: the right document first for 20 of 20, against 19 with the default 0.7
                "keywords_similarity_weight": 0.3,
                "similarity_threshold": 0,  # the floor is ours, below
            },
        )
        found = []
        for chunk in (data or {}).get("chunks") or []:
            if chunk.get("dataset_id") not in datasets:
                # Never expected. A passage of a dataset that was not asked for is dropped and reported
                log.error("knowledge_foreign_passage", dataset_id=str(chunk.get("dataset_id")))
                continue
            # The floor is on closeness of meaning alone: the blended score moves with how many words a
            # question happens to share with a document, and does not tell an answer from a near miss
            score = float(chunk.get("vector_similarity") or 0)
            if score >= floor:
                found.append(
                    Passage(
                        str(chunk.get("content") or ""),
                        str(chunk.get("document_id") or ""),
                        str(chunk.get("document_keyword") or ""),
                        str(chunk["dataset_id"]),
                        score,
                    )
                )
        return found[:top_k]  # in the appliance's order

    # --- ingestion (the `ingest` command) ---------------------------------------------------------------

    async def create_dataset(self, name: str) -> str:
        data = await self._call(
            "POST",
            "/datasets",
            json={"name": name, "language": "English", "parse_type": 1, "parser_id": "general"},
        )
        return str(data["id"])

    async def delete_dataset(self, dataset_id: str) -> None:
        await self._call("DELETE", "/datasets", json={"ids": [dataset_id]})

    async def add_document(self, dataset_id: str, name: str, content: bytes, wait: float = 300) -> int:
        """Uploads one document, has it parsed and embedded, and returns its number of passages."""
        data = await self._call("POST", f"/datasets/{dataset_id}/documents", files={"file": (name, content)})
        document_id = data[0]["id"]
        await self._call("POST", f"/datasets/{dataset_id}/chunks", json={"document_ids": [document_id]})
        async with asyncio.timeout(wait):
            while True:
                listed = await self._call(
                    "GET", f"/datasets/{dataset_id}/documents", params={"id": document_id}
                )
                document = listed["docs"][0]
                status = document.get("ingestion_status")
                if status == "COMPLETED":
                    return int(document.get("chunk_count") or 0)
                if status in ("FAIL", "FAILED", "CANCEL", "CANCELLED"):
                    raise Unavailable(f"document {name}: {status}")
                await asyncio.sleep(1)

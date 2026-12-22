"""Knowledge: what the agent can look up (ADR-0008). The rest of the service knows this port, never the
appliance behind it.

Every search names the datasets it may read. They come from our own table (`agent.knowledge_source`), per
tenant: the appliance has one account for everybody and does not keep tenants apart, we do.
"""

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Passage:
    text: str
    document_id: str
    document: str
    dataset_id: str
    score: float


class Unavailable(Exception):
    """The knowledge base did not answer, or answered with an error. Nothing was found out."""


class Knowledge(Protocol):
    # Which knowledge base this is, as `agent.knowledge_source.provider` names it
    provider: str

    async def search(self, query: str, datasets: Collection[str], top_k: int, floor: float) -> list[Passage]:
        """The best passages of these datasets for the query, best first; none scoring below the floor.
        No datasets: no passages. Raises Unavailable."""
        ...


class Appliance(Knowledge, Protocol):
    """A knowledge base that documents are also put into (the `ingest` command)."""

    async def close(self) -> None: ...

    async def create_dataset(self, name: str) -> str: ...

    async def delete_dataset(self, dataset_id: str) -> None: ...

    async def add_document(self, dataset_id: str, name: str, content: bytes, wait: float = 300) -> int:
        """Returns the document's number of passages, once it can be found. Raises Unavailable."""
        ...


@dataclass
class InMemoryKnowledge:
    """For tests: the share of the query's words a document contains is its score."""

    documents: list[Passage] = field(default_factory=list)
    down: bool = False
    provider: str = "ragflow"

    async def search(self, query: str, datasets: Collection[str], top_k: int, floor: float) -> list[Passage]:
        if self.down:
            raise Unavailable
        words = set(re.findall(r"[a-z0-9]{4,}", query.lower()))
        found = [
            Passage(d.text, d.document_id, d.document, d.dataset_id, score)
            for d in self.documents
            if d.dataset_id in datasets
            and (score := len(words & set(re.findall(r"[a-z0-9]{4,}", d.text.lower()))) / max(len(words), 1))
            >= floor
        ]
        return sorted(found, key=lambda p: -p.score)[:top_k]

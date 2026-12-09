"""Persistent dense retrieval and in-memory BM25 with reciprocal rank fusion."""

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from functools import cached_property
from pathlib import Path
from typing import Literal

import chromadb
from chromadb.errors import NotFoundError
from rank_bm25 import BM25Okapi

MetadataValue = str | int | float | bool
Embedder = Callable[[list[str]], list[list[float]]]


@dataclass(frozen=True)
class Chunk:
    """A searchable text unit with application-defined metadata."""

    id: str
    text: str
    metadata: dict[str, MetadataValue]


def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


@dataclass(frozen=True)
class Ranking:
    """Control candidate selection and rank fusion."""

    depth: int = 20
    constant: int = 60
    dense_weight: float = 1
    sparse_weight: float = 1
    heading_weight: float = 0
    channel: Literal["hybrid", "dense", "sparse"] = "hybrid"


@dataclass(frozen=True)
class SearchTrace:
    """Candidate IDs and fused scores before the final output cutoff."""

    dense: list[str]
    sparse: list[str]
    fused: list[tuple[str, float]]


def reciprocal_rank_fusion(
    *rankings: Iterable[str], constant: int = 60, weights: tuple[float, ...] | None = None,
) -> list[tuple[str, float]]:
    """Combine one-based ranks without mixing incompatible channel scores."""
    scores: dict[str, float] = defaultdict(float)
    for ranking, weight in zip(rankings, weights or (1,) * len(rankings), strict=True):
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] += weight / (constant + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


class HybridRetriever:
    """Search a prebuilt Chroma collection and the matching local BM25 corpus."""

    def __init__(
        self, chunks: Iterable[Chunk], embedder: Embedder, *,
        directory: Path, embedding_key: str = "", sparse_headings: Mapping[str, str] | None = None,
    ) -> None:
        self._chunks = self._ordered_chunks(chunks)
        self._by_id = {chunk.id: chunk for chunk in self._chunks}
        self._embedder = embedder
        self._sparse_headings = dict(sparse_headings or {})
        name = self._collection_name(self._chunks, embedding_key)
        if not (directory / "chroma.sqlite3").is_file():
            raise FileNotFoundError(f"Retrieval index is missing in {directory}")
        client = chromadb.PersistentClient(path=str(directory))
        try:
            self._collection = client.get_collection(name, embedding_function=None)
        except NotFoundError as exc:
            raise FileNotFoundError(f"No matching retrieval index in {directory}") from exc
        if self._collection.count() != len(self._chunks):
            raise FileNotFoundError(f"Retrieval index is incomplete in {directory}")
        self._bm25 = BM25Okapi([_tokens(chunk.text) for chunk in self._chunks])

    @staticmethod
    def _ordered_chunks(chunks: Iterable[Chunk]) -> list[Chunk]:
        ordered = sorted(chunks, key=lambda chunk: chunk.id)
        if not ordered or len({chunk.id for chunk in ordered}) != len(ordered):
            raise ValueError("Retrieval requires a nonempty corpus with unique chunk IDs")
        return ordered

    @staticmethod
    def _collection_name(chunks: list[Chunk], embedding_key: str) -> str:
        payload = json.dumps([embedding_key, [asdict(chunk) for chunk in chunks]], sort_keys=True)
        return "hybrid-" + hashlib.sha256(payload.encode()).hexdigest()

    @classmethod
    def build(
        cls, chunks: Iterable[Chunk], embedder: Embedder, *,
        directory: Path, embedding_key: str = "",
    ) -> int:
        """Persist the dense index for a corpus and return its chunk count."""
        ordered = cls._ordered_chunks(chunks)
        client = chromadb.PersistentClient(path=str(directory))
        collection = client.get_or_create_collection(
            cls._collection_name(ordered, embedding_key),
            configuration={"hnsw": {"space": "cosine", "num_threads": 1}},
            embedding_function=None,
        )
        if collection.count() == len(ordered):
            return len(ordered)
        batch_size = client.get_max_batch_size()
        for start in range(0, len(ordered), batch_size):
            batch = ordered[start:start + batch_size]
            documents = [chunk.text for chunk in batch]
            collection.upsert(
                ids=[chunk.id for chunk in batch],
                documents=documents,
                metadatas=[chunk.metadata or None for chunk in batch],
                embeddings=embedder(documents),
            )
        return len(ordered)

    @cached_property
    def _heading_bm25(self) -> BM25Okapi:
        return BM25Okapi([_tokens(self._sparse_headings.get(chunk.id, "")) for chunk in self._chunks])

    def rank(
        self, query: str, top_k: int = 5, *, ranking: Ranking = Ranking(),
        allowed_ids: frozenset[str] | None = None,
    ) -> SearchTrace:
        """Rank the permitted candidates and expose both channel lists."""
        if top_k < 1:
            raise ValueError("top_k must be positive")
        if allowed_ids is not None:
            allowed_ids = allowed_ids.intersection(self._by_id)
        count = len(self._chunks) if allowed_ids is None else len(allowed_ids)
        depth = min(count, max(ranking.depth, top_k))
        if not depth:
            return SearchTrace([], [], [])
        dense = []
        if ranking.channel != "sparse":
            dense = self._collection.query(
                query_embeddings=self._embedder([query]), n_results=depth, include=[],
                ids=sorted(allowed_ids) if allowed_ids is not None else None,
            )["ids"][0]
        sparse = []
        if ranking.channel != "dense":
            tokens = _tokens(query)
            scores = self._bm25.get_scores(tokens)
            if ranking.heading_weight and self._sparse_headings:
                scores += ranking.heading_weight * self._heading_bm25.get_scores(tokens)
            candidates = (
                (chunk.id, score) for chunk, score in zip(self._chunks, scores)
                if score > 0 and (allowed_ids is None or chunk.id in allowed_ids)
            )
            sparse = [chunk_id for chunk_id, _ in sorted(
                candidates, key=lambda item: (-item[1], item[0]),
            )[:depth]]
        fused = reciprocal_rank_fusion(
            dense, sparse, constant=ranking.constant,
            weights=(ranking.dense_weight, ranking.sparse_weight),
        )
        return SearchTrace(dense, sparse, fused)

    def search(
        self, query: str, top_k: int = 5, *, ranking: Ranking = Ranking(),
        allowed_ids: frozenset[str] | None = None,
    ) -> list[tuple[Chunk, float]]:
        """Return the top chunks and their fused scores."""
        trace = self.rank(query, top_k, ranking=ranking, allowed_ids=allowed_ids)
        return self.resolve_hits(trace, top_k)

    def resolve_hits(self, trace: SearchTrace, top_k: int) -> list[tuple[Chunk, float]]:
        """Resolve ranked IDs to their indexed chunks."""
        return [(self._by_id[chunk_id], score) for chunk_id, score in trace.fused[:top_k]]

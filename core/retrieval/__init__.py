"""Persistent dense retrieval and in-memory BM25 with reciprocal rank fusion."""

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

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


def reciprocal_rank_fusion(*rankings: Iterable[str]) -> list[tuple[str, float]]:
    """Combine one-based ranks with a fixed RRF constant of 60."""
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] += 1 / (60 + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


class HybridRetriever:
    """Search a prebuilt Chroma collection and the matching local BM25 corpus."""

    def __init__(
        self, chunks: Iterable[Chunk], embedder: Embedder, *,
        directory: Path, embedding_key: str = "",
    ) -> None:
        self._chunks = self._ordered_chunks(chunks)
        self._by_id = {chunk.id: chunk for chunk in self._chunks}
        self._embedder = embedder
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

    def search(self, query: str, top_k: int = 5) -> list[tuple[Chunk, float]]:
        """Return the top chunks and their fused scores."""
        if top_k < 1:
            raise ValueError("top_k must be positive")
        depth = min(len(self._chunks), max(20, top_k))
        dense = self._collection.query(
            query_embeddings=self._embedder([query]), n_results=depth, include=[],
        )["ids"][0]
        scores = self._bm25.get_scores(_tokens(query))
        sparse = sorted(
            ((chunk.id, score) for chunk, score in zip(self._chunks, scores) if score > 0),
            key=lambda item: (-item[1], item[0]),
        )
        fused = reciprocal_rank_fusion(dense, (chunk_id for chunk_id, _ in sparse[:depth]))
        return [(self._by_id[chunk_id], score) for chunk_id, score in fused[:top_k]]

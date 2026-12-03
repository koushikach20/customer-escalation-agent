"""Build and query the clause-level refund policy index."""

import argparse
from functools import cached_property
from typing import TYPE_CHECKING

from core.config import Settings
from core.retrieval import Chunk, Embedder, HybridRetriever
from domain.refunds.contracts import PolicyHit, SearchPolicyIn, SearchPolicyOut
from domain.refunds.policy_loader import load_policies

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer


class MiniLMEmbedder:
    """Load the configured sentence transformer on first use."""

    def __init__(self, model_name: str) -> None:
        self._model_name = model_name

    @cached_property
    def _model(self) -> "SentenceTransformer":
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(self._model_name, device="cpu")

    def __call__(self, texts: list[str]) -> list[list[float]]:
        """Encode a batch of policy clauses or queries."""
        return self._model.encode(texts, show_progress_bar=False).tolist()


def policy_chunks() -> list[Chunk]:
    """Convert every policy clause, including retired ones, to a search chunk."""
    return [
        Chunk(
            id=clause.chunk_id,
            text=f"{doc.title}\n{clause.heading}\n{clause.text}",
            metadata={
                "doc_id": clause.doc_id,
                "section": clause.section,
                "version": clause.version,
                "status": clause.status,
                "effective_date": clause.effective_date,
            },
        )
        for doc in load_policies()
        for clause in doc.clauses
    ]


def build_index(settings: Settings, embedder: Embedder | None = None) -> int:
    """Build the configured index from the policy files."""
    return HybridRetriever.build(
        policy_chunks(), embedder if embedder is not None else MiniLMEmbedder(settings.embedding_model),
        directory=settings.chroma_dir, embedding_key=settings.embedding_model,
    )


def load_retriever(settings: Settings, embedder: Embedder | None = None) -> HybridRetriever:
    """Open the configured index without embedding any policy clauses."""
    return HybridRetriever(
        policy_chunks(), embedder if embedder is not None else MiniLMEmbedder(settings.embedding_model),
        directory=settings.chroma_dir, embedding_key=settings.embedding_model,
    )


def search_policy(retriever: HybridRetriever, query: str, top_k: int = 5) -> SearchPolicyOut:
    """Return ranked policy hits with the fields required for exact citations."""
    request = SearchPolicyIn(query=query, top_k=top_k)
    hits: list[PolicyHit] = []
    for chunk, score in retriever.search(request.query, request.top_k):
        hit = PolicyHit(
            doc_id=chunk.metadata["doc_id"],
            section=chunk.metadata["section"],
            version=chunk.metadata["version"],
            chunk_id=chunk.id,
            text=chunk.text,
            score=score,
        )
        citation = hit.citation()
        hits.append(PolicyHit(**citation.model_dump(), text=hit.text, score=hit.score))
    return SearchPolicyOut(hits=hits)


def main() -> None:
    """Build the index as an explicit command."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["build"])
    parser.parse_args()
    settings = Settings.from_env()
    count = build_index(settings)
    print(f"Indexed {count} policy clauses in {settings.chroma_dir}")


if __name__ == "__main__":
    main()

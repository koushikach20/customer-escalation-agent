"""Build and query the clause-level refund policy index."""

import argparse
from datetime import date
from functools import cache, cached_property
from typing import TYPE_CHECKING, Literal

from core.config import Settings
from core.retrieval import Chunk, Embedder, HybridRetriever, Ranking, SearchTrace, reciprocal_rank_fusion
from domain.refunds.contracts import PolicyHit, SearchPolicyIn, SearchPolicyOut
from domain.refunds.policy_loader import load_policies
from domain.refunds.search_context import VERSION_CUTOFF, applicable_clause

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
    chunks = policy_chunks()
    return HybridRetriever(
        chunks, embedder if embedder is not None else MiniLMEmbedder(settings.embedding_model),
        directory=settings.chroma_dir, embedding_key=settings.embedding_model,
        sparse_headings={chunk.id: "\n".join(chunk.text.splitlines()[:2]) for chunk in chunks},
    )


PRODUCTION_RANKING = Ranking(depth=40, constant=10)
Selection = Literal["single", "query-fusion", "complement"]
PRODUCTION_SELECTION: Selection = "query-fusion"


def rank_policy_queries(
    retriever: HybridRetriever, primary: str, focus: str | None, *, top_k: int = 5,
    placed_on: date | None = None, ranking: Ranking = PRODUCTION_RANKING,
    selection: Selection = "single",
) -> tuple[SearchTrace, ...]:
    """Run a primary search and at most one scoped follow-up search."""
    allowed = allowed_policy_ids(placed_on)
    first = retriever.rank(primary, top_k, ranking=ranking, allowed_ids=allowed)
    if selection == "single" or not focus or focus == primary:
        return (first,)
    return first, retriever.rank(focus, top_k, ranking=ranking, allowed_ids=allowed)


def select_policy_candidates(
    traces: tuple[SearchTrace, ...], selection: Selection, *, top_k: int = 5,
) -> SearchTrace:
    """Fuse one vote per query or admit the strongest distinct focused hit."""
    if len(traces) == 1:
        return traces[0]
    primary, focus = traces
    first = [chunk_id for chunk_id, _ in primary.fused]
    second = [chunk_id for chunk_id, _ in focus.fused]
    if selection == "query-fusion":
        fused = reciprocal_rank_fusion(first, second, constant=10)
    else:
        promoted = second[:1] if top_k > 1 and second[:1] != first[:1] else []
        order = list(dict.fromkeys(first[:1] + promoted + first[1:] + second))
        fused = [(chunk_id, 1 / (10 + rank)) for rank, chunk_id in enumerate(order, 1)]
    return SearchTrace(
        list(dict.fromkeys(primary.dense + focus.dense)),
        list(dict.fromkeys(primary.sparse + focus.sparse)),
        fused,
    )


def allowed_policy_ids(placed_on: date | None) -> frozenset[str] | None:
    """Return allowed clause IDs for a verified placement date."""
    if placed_on is None:
        return None
    return _allowed_policy_ids(placed_on < VERSION_CUTOFF)


@cache
def _allowed_policy_ids(historical: bool) -> frozenset[str]:
    placed_on = date.min if historical else VERSION_CUTOFF
    return frozenset(
        clause.chunk_id for doc in load_policies() for clause in doc.clauses
        if applicable_clause(doc.doc_id, clause.section, placed_on)
    )


def search_policy(
    retriever: HybridRetriever, query: str, top_k: int = 5, *, placed_on: date | None = None,
    ranking: Ranking = Ranking(), focus: str | None = None, selection: Selection = "single",
) -> SearchPolicyOut:
    """Return ranked policy hits with the fields required for exact citations."""
    request = SearchPolicyIn(query=query, top_k=top_k)
    hits: list[PolicyHit] = []
    traces = rank_policy_queries(
        retriever, request.query, focus, top_k=request.top_k, placed_on=placed_on, ranking=ranking, selection=selection,
    )
    trace = select_policy_candidates(traces, selection, top_k=request.top_k)
    for chunk, score in retriever.resolve_hits(trace, request.top_k):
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

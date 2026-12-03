"""Exercise local retrieval with deterministic fake embeddings."""

from math import cos, sin
from pathlib import Path

import pytest

from core.config import Settings
from core.contracts import PolicyCitation
from core.retrieval import Chunk, HybridRetriever, reciprocal_rank_fusion
from domain.refunds.contracts import PolicyHit, SearchPolicyOut
from domain.refunds.policy_loader import load_policies
from domain.refunds.retrieval import build_index, load_retriever, policy_chunks
from domain.refunds.tools.registry import build_toolbox


def _constant_embeddings(texts: list[str]) -> list[list[float]]:
    return [[1.0, 0.0] for _ in texts]


def _semantic_embeddings(texts: list[str]) -> list[list[float]]:
    return [[0.0, 1.0] if text in {"delivery", "parcel"} else [1.0, 0.0] for text in texts]


def test_bm25_finds_gift_card(tmp_path: Path) -> None:
    """Promote an exact keyword hit when dense vectors provide no signal."""
    chunks = [
        Chunk("a", "damaged item", {}),
        Chunk("b", "delivery guarantee", {}),
        Chunk("c", "gift card exceptions", {}),
    ]
    HybridRetriever.build(chunks, _constant_embeddings, directory=tmp_path)
    retriever = HybridRetriever(chunks, _constant_embeddings, directory=tmp_path)
    assert retriever.search("gift card", top_k=1)[0][0].id == "c"


def test_fusion_ordering() -> None:
    """Reward agreement across rankings and break score ties by chunk ID."""
    fused = reciprocal_rank_fusion(["b", "c"], ["a", "c"])
    assert [chunk_id for chunk_id, _ in fused] == ["c", "a", "b"]
    assert [score for _, score in fused] == pytest.approx([2 / 62, 1 / 61, 1 / 61])


def test_dense_search_without_keyword_matches(tmp_path: Path) -> None:
    """Use the injected vector ranking for a query absent from the corpus."""
    chunks = [Chunk("a", "refund", {}), Chunk("b", "delivery", {})]
    HybridRetriever.build(chunks, _semantic_embeddings, directory=tmp_path)
    retriever = HybridRetriever(chunks, _semantic_embeddings, directory=tmp_path)
    assert retriever.search("parcel", top_k=1)[0][0].id == "b"


def test_build_is_deterministic(tmp_path: Path) -> None:
    """Reuse a completed index for the same corpus in either input order."""
    chunks = [Chunk("b", "delivery", {}), Chunk("a", "refund", {})]
    directory = tmp_path / "first"
    other = tmp_path / "second"

    def unexpected_embedding(texts: list[str]) -> list[list[float]]:
        pytest.fail(f"Rebuild embedded {len(texts)} unchanged chunks")

    assert HybridRetriever.build(chunks, _semantic_embeddings, directory=directory) == 2
    assert HybridRetriever.build(reversed(chunks), unexpected_embedding, directory=directory) == 2
    assert HybridRetriever.build(reversed(chunks), _semantic_embeddings, directory=other) == 2
    first = HybridRetriever(chunks, _semantic_embeddings, directory=directory)
    second = HybridRetriever(chunks, _semantic_embeddings, directory=other)
    assert first.search("parcel") == second.search("parcel")


def test_policy_chunk_ids_and_metadata() -> None:
    """Preserve the exact citation coordinates and metadata for all versions."""
    chunks = {chunk.id: chunk for chunk in policy_chunks()}
    for doc in load_policies():
        for clause in doc.clauses:
            chunk = chunks[f"{doc.doc_id}#{clause.section}"]
            assert chunk.text == f"{doc.title}\n{clause.heading}\n{clause.text}"
            assert chunk.metadata["effective_date"] == doc.effective_date
            assert chunk.metadata["status"] == doc.status
    assert chunks["refund-policy-v2#2.2"].metadata["status"] == "retired"


def test_policy_tool_cites_retired_clause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Load the persisted index through the toolbox and return a v2 citation."""
    target = "refund-policy-v2#2.2"
    chunks = policy_chunks()
    target_text = next(chunk.text for chunk in chunks if chunk.id == target)
    angles = {chunk.text: (index + 1) / len(chunks) for index, chunk in enumerate(chunks)}

    def embed(texts: list[str]) -> list[list[float]]:
        return [
            [1.0, 0.0] if text in {target_text, "retroactive"}
            else [cos(angles[text]), sin(angles[text])]
            for text in texts
        ]

    settings = Settings(chroma_dir=tmp_path)
    assert build_index(settings, embed) == len(chunks)
    chunk, score = load_retriever(settings, embed).search("retroactive", 1)[0]
    assert chunk.id == target
    original_citation = PolicyHit.citation
    cited_chunks: list[str] = []

    def citation_with_marker(hit: PolicyHit) -> PolicyCitation:
        cited_chunks.append(hit.chunk_id)
        return original_citation(hit).model_copy(update={"version": "citation-marker"})

    monkeypatch.setattr(PolicyHit, "citation", citation_with_marker)
    output = build_toolbox(settings, embedder=embed)["search_policy"](query="retroactive", top_k=1)
    hit = SearchPolicyOut.model_validate(output).hits[0]
    assert cited_chunks == [target]
    assert original_citation(hit) == PolicyCitation(
        doc_id="refund-policy-v2", section="2.2", chunk_id=target, version="citation-marker",
    )
    assert (hit.text, hit.score) == (target_text, score)

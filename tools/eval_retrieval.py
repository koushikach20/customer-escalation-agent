"""Evaluate exact policy clause retrieval on the golden requests."""

from collections import defaultdict
from statistics import mean

from core.config import Settings
from core.retrieval import HybridRetriever
from domain.refunds.golden import Category, load_golden
from domain.refunds.retrieval import load_retriever, search_policy

TARGET_RECALL = 0.90


def _report(label: str, scores: list[tuple[float, float]]) -> None:
    if not scores:
        print(f"{label}: no cases with expected citations")
        return
    print(
        f"{label}: cases={len(scores)} "
        f"recall@5={mean(recall for recall, _ in scores):.4f} "
        f"MRR@5={mean(rr for _, rr in scores):.4f}"
    )


def evaluate(retriever: HybridRetriever) -> bool:
    """Report mean per-case recall and reciprocal rank at five, plus each miss."""
    by_category: dict[Category, list[tuple[float, float]]] = defaultdict(list)
    overall: list[tuple[float, float]] = []
    misses: list[str] = []
    for case in load_golden():
        expected = {(citation.doc_id, citation.section) for citation in case.expected.citations}
        if not expected:
            continue
        hits = search_policy(retriever, case.request_text, top_k=5).hits
        retrieved = [(citation.doc_id, citation.section) for citation in (h.citation() for h in hits)]
        missing = expected.difference(retrieved)
        recall = (len(expected) - len(missing)) / len(expected)
        rr = next((1 / rank for rank, cite in enumerate(retrieved, 1) if cite in expected), 0.0)
        overall.append((recall, rr))
        by_category[case.category].append((recall, rr))
        for doc_id, section in sorted(missing):
            misses.append(f"MISS {case.id} ({case.category.value}): {doc_id}#{section}")

    _report("overall", overall)
    for category in Category:
        _report(category.value, by_category[category])
    for miss in misses:
        print(miss)
    passed = bool(overall) and mean(recall for recall, _ in overall) >= TARGET_RECALL
    print(f"{'PASS' if passed else 'FAIL'} (recall@5 target {TARGET_RECALL:.2f})")
    return passed


def main() -> int:
    """Run evaluation against the configured prebuilt index."""
    return 0 if evaluate(load_retriever(Settings.from_env())) else 1


if __name__ == "__main__":
    raise SystemExit(main())

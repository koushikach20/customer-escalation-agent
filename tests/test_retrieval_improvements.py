"""Offline regression checks for retrieval ranking, context, and applicability."""

from datetime import date, timedelta
from pathlib import Path

import pytest

from agent.resolution import applicable_policy_hits, check_grounding
from core.config import Settings
from core.llm.fake import FakeLLM
from core.retrieval import Chunk, HybridRetriever, Ranking, SearchTrace, reciprocal_rank_fusion
from domain.refunds.contracts import EscalationReason, GetPaymentsOut, Order, ParsedIntent, PolicyHit, Shipment
from domain.refunds.golden import load_golden
from domain.refunds.mock_backend.seed import REF
from domain.refunds.retrieval import (
    allowed_policy_ids, build_index, load_retriever, rank_policy_queries, select_policy_candidates,
)
from domain.refunds.search_context import SearchEvidence, evidence_query, focused_policy_query, strip_identifiers
from tools.eval_retrieval import HOLDOUT, offline_intent, score, select_cases, summarize


def _embed(texts: list[str]) -> list[list[float]]:
    return [[1.0, 0.0] for _ in texts]


def test_ranking_depth_channels_and_fusion(tmp_path: Path) -> None:
    chunks = [Chunk(f"{n:02d}", "match" if n < 22 else "other", {}) for n in range(50)]
    HybridRetriever.build(chunks, _embed, directory=tmp_path)
    retriever = HybridRetriever(chunks, _embed, directory=tmp_path)
    baseline = retriever.rank("match")
    assert len(baseline.dense) == 20
    assert baseline == retriever.rank("match", ranking=Ranking())
    assert baseline.sparse == [f"{n:02d}" for n in range(20)]
    deeper = retriever.rank("match", ranking=Ranking(depth=24))
    assert len(deeper.dense) == 24
    assert deeper.sparse == [f"{n:02d}" for n in range(22)]
    assert not retriever.rank("match", ranking=Ranking(channel="sparse")).dense
    assert not retriever.rank("match", ranking=Ranking(channel="dense")).sparse
    assert reciprocal_rank_fusion(["b"], ["a"], constant=10) == [("a", 1 / 11), ("b", 1 / 11)]
    assert reciprocal_rank_fusion(["b"], ["a"], constant=10, weights=(2, 1))[0] == ("b", 2 / 11)


@pytest.mark.parametrize(("placed_on", "version"), [(date(2026, 10, 14), "v2"), (date(2026, 10, 15), "v3")])
def test_date_scope_applies_before_channel_cutoffs(tmp_path: Path, placed_on: date, version: str) -> None:
    settings = Settings(chroma_dir=tmp_path)
    build_index(settings, _embed)
    retriever = load_retriever(settings, _embed)
    allowed = allowed_policy_ids(placed_on)
    assert allowed is not None
    wrong = "v3" if version == "v2" else "v2"
    assert f"refund-policy-{version}#2.1" in allowed
    assert f"refund-policy-{wrong}#2.1" not in allowed
    assert "refund-policy-v3#1.2" in allowed
    assert "gift-card-policy#1.1" in allowed
    trace = retriever.rank("refund policy damaged", ranking=Ranking(depth=5), allowed_ids=allowed)
    assert len(trace.dense) == len(trace.sparse) == 5
    assert set(trace.dense + trace.sparse) <= allowed
    assert allowed_policy_ids(None) is None


def _order() -> Order:
    return Order(
        order_id="1234", customer_id="C001", placed_at=REF.replace(month=9),
        items=[], total_amount=500, status="delivered",
    )


def test_enrichment_distinguishes_claims_and_verified_evidence() -> None:
    order = _order()
    intent = ParsedIntent(request_type="refund", reason_code="not_received", order_id="1234", confidence=1)
    shipment = Shipment(order_id="1234", status="delivered")
    query = evidence_query(
        "Order #1234 never arrived, ₹500, 14 days", intent,
        SearchEvidence(order, shipment, escalation_reasons=(EscalationReason.REPEAT_REFUNDER,)),
        REF, strip_ids=True,
    )
    claim, verified = query.split(" | Verified evidence: ")
    assert "never arrived" in claim and "₹500, 14 days" in claim and "1234" not in claim
    assert "missing order claim conflicts with delivery record" in verified
    assert "repeat refunder refund history" in verified
    assert "Verified evidence" not in evidence_query(claim, intent, SearchEvidence(), REF)
    assert strip_identifiers("customer C001 paid 10000 after 48 hours") == "customer paid 10000 after 48 hours"


def test_duplicate_payment_enrichment_uses_verified_statuses() -> None:
    order = _order()
    intent = ParsedIntent(request_type="refund", reason_code="duplicate_charge", order_id="1234", confidence=1)
    common = {"order_id": "1234", "amount": 500, "method": "card"}
    two = [
        dict(common, payment_id="p1", paid_at=REF - timedelta(hours=1), status="succeeded"),
        dict(common, payment_id="p2", paid_at=REF, status="succeeded"),
    ]
    def query() -> str:
        payments = GetPaymentsOut.model_validate({"payments": two})
        return evidence_query("Charged twice", intent, SearchEvidence(order, payments=payments), REF)

    assert "two succeeded payments" in query()
    two[0]["status"] = "failed"
    assert "failed payment followed by succeeded payment" in query()
    assert "two succeeded payments" not in query()


def test_transition_is_citable_but_cannot_authorize_refund() -> None:
    from core.contracts import ToolEvidence, ToolResult, VerifierReport
    from domain.refunds.contracts import Resolution, ResolveRequest

    def hit(doc_id: str, section: str) -> PolicyHit:
        return PolicyHit(doc_id=doc_id, section=section, chunk_id=f"{doc_id}#{section}",
                         version=doc_id[-1], text="Test policy", score=1)

    historical = hit("refund-policy-v2", "2.2")
    transition = hit("refund-policy-v3", "1.2")
    wrong = hit("refund-policy-v3", "2.2")
    order = _order()
    result = ToolResult(tool="get_order", ok=True, data=order.model_dump(mode="json"))
    state = {
        "request": ResolveRequest(text="I changed my mind about order 1234"),
        "parsed_intent": ParsedIntent(
            request_type="refund", reason_code="changed_mind", order_id=order.order_id, confidence=1,
        ),
        "tool_results": {result.call_id: result}, "policy_hits": [wrong, transition, historical],
    }
    assert applicable_policy_hits(state) == [transition, historical]

    def verify(citations: list[PolicyHit], judge: FakeLLM) -> bool:
        state["resolution"] = Resolution(
            request_id="req-test", intent="refund", decision="eligible", amount=500,
            reasoning="Test", confidence=1, requires_approval=False,
            policy_citations=[item.citation() for item in citations],
            tool_evidence=[ToolEvidence(tool="get_order", call_id=result.call_id)],
        )
        return check_grounding(state, judge, REF)[0].passed

    assert not verify([transition], FakeLLM([]))
    assert not verify([transition, wrong], FakeLLM([]))
    assert not verify([historical.model_copy(update={"version": "bad"})], FakeLLM([]))
    assert verify([transition, historical], FakeLLM([VerifierReport(passed=True, groundedness_score=1)]))


def test_fixed_split_and_scoring_keep_labels_out_of_input() -> None:
    all_cases = load_golden()
    development = select_cases(all_cases, "development", [])
    holdout = select_cases(all_cases, "holdout", [])
    assert len(development) == 26
    assert {case.id for case in holdout} == HOLDOUT and len(HOLDOUT) == 11
    assert not {case.id for case in development} & HOLDOUT
    case = next(row for row in development if row.id == "S4")
    intent = offline_intent(case.request_text, case.order_id, case.customer_id)
    assert intent.reason_code.value == "duplicate_charge"
    query = evidence_query(case.request_text, intent, SearchEvidence(), REF)
    assert all(cite.doc_id not in query for cite in case.expected.citations)
    target = case.expected.citations[0]
    match = f"{target.doc_id}#{target.section}"
    row = score(case, SearchTrace([match], [], [("other#1", 1), (match, .5)]), SearchEvidence(), 1.0)
    stats = summarize([row])
    assert stats["required"] == 2 and stats["matched"] == stats["missed"] == 1
    assert stats["macro_recall_at_5"] == stats["micro_recall_at_5"] == stats["mrr_at_5"] == .5


def test_focus_requires_relevant_intent_or_evidence() -> None:
    intent = ParsedIntent(request_type="refund", reason_code="changed_mind", confidence=1)
    assert focused_policy_query(intent, SearchEvidence()) is None
    assert "return window" in focused_policy_query(intent, SearchEvidence(order=_order()))
    risk = SearchEvidence(escalation_reasons=(EscalationReason.REPEAT_REFUNDER,))
    assert "repeat refunder" in focused_policy_query(intent, risk)


def test_follow_up_uses_same_scope_and_complement_keeps_primary_leader() -> None:
    calls = []
    primary = SearchTrace(["a"], ["b"], [("a", 1), ("b", .5)])
    focused = SearchTrace(["c"], ["a"], [("c", 1), ("a", .5)])

    class StubRetriever:
        def rank(self, query: str, top_k: int, *, ranking: Ranking, allowed_ids: frozenset[str]) -> SearchTrace:
            calls.append((query, top_k, allowed_ids))
            return primary if query == "claim" else focused

    placed_on = date(2026, 10, 14)
    traces = rank_policy_queries(
        StubRetriever(), "claim", "focused need", placed_on=placed_on, selection="complement",
    )
    allowed = allowed_policy_ids(placed_on)
    assert calls == [("claim", 5, allowed), ("focused need", 5, allowed)]
    assert [chunk for chunk, _ in select_policy_candidates(traces, "complement").fused] == ["a", "c", "b"]
    assert [chunk for chunk, _ in select_policy_candidates(traces, "query-fusion").fused] == ["a", "c", "b"]
    assert rank_policy_queries(StubRetriever(), "claim", None, placed_on=placed_on) == (primary,)

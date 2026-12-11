"""Offline coverage of evaluation worker lifecycles and groundedness applicability."""

import asyncio
from pathlib import Path
from threading import Event

import pytest

from core.config import Settings
from core.contracts import ToolErrorCode, VerifierReport
from core.tools.executor import ToolAttempt, ToolExecutor, ToolFailure
from domain.refunds.contracts import TOOL_SPECS, Decision, PolicyHit, SearchPolicyOut
from domain.refunds.golden import load_golden
from domain.refunds.retrieval import PRODUCTION_RANKING, build_index, load_retriever, search_policy
from evaluation import policy_worker
from evaluation.agents.null import NullAgent
from evaluation.agents.oracle import OracleAgent
from evaluation.policy_worker import PolicySearch, PolicyWorker
from evaluation.runner import run_evaluation, write_reports
from evaluation.scoring import aggregate, score_case


def test_timed_out_query_cannot_overlap_or_replace_tool_outcome() -> None:
    """A hanging worker occupies the only slot while retries settle at the executor."""
    release = Event()
    starts: list[str] = []
    outcomes: list[ToolAttempt] = []

    def search(query: str, top_k: int) -> SearchPolicyOut:
        starts.append(query)
        release.wait(5)
        return SearchPolicyOut(hits=[])

    worker = PolicyWorker(lambda: search, warmup_timeout=1)

    async def invoke() -> dict[str, list[PolicyHit]]:
        return (await worker.query("claim", 5)).model_dump()

    spec = TOOL_SPECS["search_policy"].model_copy(update={"timeout_s": .03})
    try:
        result = asyncio.run(ToolExecutor(on_outcome=outcomes.append).run(spec, invoke, {}))
        assert result.error and result.error.code == ToolErrorCode.TIMEOUT
        assert starts == ["claim"] and worker.pending
        assert [attempt.number for attempt in outcomes] == [1, 2, 3]
        assert all(attempt.call_id == result.call_id for attempt in outcomes)
        assert all(attempt.error and attempt.error.code == ToolErrorCode.TIMEOUT for attempt in outcomes)
    finally:
        release.set()
        _, pending = worker.close()
    assert not pending and len(outcomes) == 3
    assert all(attempt.data is None for attempt in outcomes)


def test_initialization_timeout_is_not_retried_by_queries() -> None:
    """A timed-out warm-up stops queries and never creates a second initializer."""
    release = Event()
    starts: list[bool] = []

    def initialize() -> PolicySearch:
        starts.append(True)
        release.wait(5)
        return lambda query, top_k: SearchPolicyOut(hits=[])

    worker = PolicyWorker(initialize, warmup_timeout=.03)
    try:
        for _ in range(3):
            with pytest.raises(ToolFailure) as failure:
                asyncio.run(worker.query("claim", 5))
            assert failure.value.error.code == ToolErrorCode.TIMEOUT
        assert len(starts) == 1
    finally:
        release.set()
        worker.close()


@pytest.mark.parametrize("case_id", ["S5", "S9", "S3", "S1"])
def test_no_real_draft_is_not_groundedness_applicable(case_id: str) -> None:
    """Skip legitimate bypasses and preserve decision failures on upstream failures."""
    case = next(case for case in load_golden() if case.id == case_id)
    record = OracleAgent().run(case).model_copy(update={
        "draft_produced": False, "verification_reached": False, "verifier": None,
        "verifier_source": None,
    })
    if case_id == "S1":
        record = NullAgent().run(case)
    score = score_case(case, record)
    assert score.checks["groundedness"] is None
    assert score.checks["decision_accuracy"] is (case_id != "S1")
    metrics = aggregate([score])
    assert metrics["groundedness"] is None
    assert metrics["groundedness_applicable"] == metrics["verification_reached"] == 0


@pytest.mark.parametrize("verdict", [None, False, True])
def test_draft_applicability_survives_terminal_escalation(verdict: bool | None) -> None:
    """A produced draft stays applicable when rejected, unverified or approved by a judge."""
    case = next(case for case in load_golden() if case.id == "S5")
    record = OracleAgent().run(case)
    assert record.resolution.decision == Decision.ESCALATE
    record.verifier = None if verdict is None else VerifierReport(
        passed=verdict, groundedness_score=1 if verdict else 0,
    )
    record.verifier_source = "cached_llm_judge"
    record.verifier_cache_key = "judge-fixture" if verdict is not None else None
    score = score_case(case, record)
    assert score.checks["groundedness"] is (verdict is True)
    assert aggregate([score])["groundedness_applicable"] == 1


def test_no_draft_batch_reports_unmeasured_target(tmp_path: Path) -> None:
    """The null agent remains failing and the oracle remains a passing fixture."""
    cases = load_golden()
    null_run = run_evaluation(NullAgent(), cases)
    text, _, passed = write_reports(null_run, "null", tmp_path)
    assert not passed and "Groundedness unmeasured" in text
    assert aggregate(null_run.scores)["groundedness_applicable"] == 0
    oracle_run = run_evaluation(OracleAgent(), cases)
    _, _, passed = write_reports(oracle_run, "oracle", tmp_path)
    assert passed and aggregate(oracle_run.scores)["groundedness_passed"] == len(cases)


@pytest.mark.parametrize("source,key,passed,grounded", [
    ("live_llm_judge", None, True, True),
    ("live_llm_judge", "saved-after-dispatch", False, False),
    ("cached_llm_judge", "reused", True, True),
    ("oracle_fixture", None, True, True),
    (None, "key-without-provenance", True, False),
    ("live_llm_judge", None, None, False),
])
def test_groundedness_provenance_is_independent_of_cache_key(
    source: str | None, key: str | None, passed: bool | None, grounded: bool,
) -> None:
    """Count only passing attributed verdicts, while retaining the draft denominator."""
    case = next(case for case in load_golden() if case.id == "S1")
    record = OracleAgent().run(case).model_copy(update={
        "verifier_source": source, "verifier_cache_key": key,
        "verifier": None if passed is None else VerifierReport(
            passed=passed, groundedness_score=0.95 if passed else 0.86,
        ),
    })
    score = score_case(case, record)
    assert score.checks["groundedness"] is grounded
    assert aggregate([score])["groundedness_applicable"] == 1

def test_reuse_preserves_ranked_hits_and_scores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Compare a new retriever and a reused one on an unchanged local index."""
    def embed(texts: list[str]) -> list[list[float]]:
        return [[1.0, float(len(text) % 17 + 1), float(sum(map(ord, text)) % 23 + 1)] for text in texts]

    settings = Settings(chroma_dir=tmp_path / "index")
    build_index(settings, embed)
    query = "damaged item eligibility"
    expected = search_policy(load_retriever(settings, embed), query, 5, ranking=PRODUCTION_RANKING)
    monkeypatch.setattr(policy_worker, "load_retriever", lambda config: load_retriever(config, embed))
    worker = PolicyWorker(lambda: policy_worker.build_policy_search(settings), warmup_timeout=5)
    try:
        assert asyncio.run(worker.query(query, 5)) == expected
        assert asyncio.run(worker.query(query, 5)) == expected
    finally:
        worker.close()

def test_cost_uses_explicit_rates_and_preserves_unknown_usage() -> None:
    """Separate unknown billing data, token pricing and explicitly configured zero cost."""
    from evaluation.agent_interface import ProviderUsage
    from evaluation.agents.real import _TokenRate, _cost

    entry = ProviderUsage(
        provider="gemini", model="test", stage="ParsedIntent", purpose="generate",
        role="primary", dispatched=True, outcome="response", input_tokens=100, output_tokens=50,
    )
    cache_hit = entry.model_copy(update={"dispatched": False, "purpose": "cache"})
    rates = {"gemini/test": _TokenRate(input=2, output=4)}
    assert _cost([entry, cache_hit], rates, 1) == pytest.approx(.0004)
    assert _cost([entry], {}, 1) is None
    assert _cost([entry], rates, 2) is None
    missing = entry.model_copy(update={"input_tokens": None, "output_tokens": None})
    assert _cost([missing], rates, 1) is None
    assert _cost([missing], {"gemini/test": _TokenRate(input=0, output=0)}, 1) == 0

"""Scorer regressions and offline evaluation acceptance tests."""

import json
from pathlib import Path

import pytest

from core.contracts import PolicyCitation, ToolEvidence
from domain.refunds.contracts import Decision, RequestType, Resolution, ResolveStatus
from domain.refunds.golden import Category, Expected, ExpectedCitation, GoldenCase, load_golden
from evaluation.agent_interface import RunRecord, ToolCall
from evaluation.agents.null import NullAgent
from evaluation.agents.oracle import OracleAgent
from evaluation.budget import LLMCallLimitReached, call_llm
from evaluation.runner import run_evaluation, select_cases, write_reports
from evaluation.scoring import aggregate, missed_targets, score_case


def test_alternative_decision() -> None:
    case = next(case for case in load_golden() if case.id == "G38")
    record = RunRecord(
        request_id=case.id,
        status=ResolveStatus.COMPLETED,
        resolution=Resolution(
            request_id=case.id,
            intent=RequestType.INFO,
            decision=Decision.NEEDS_INFO,
            reasoning="More detail is needed.",
            confidence=0.5,
            requires_approval=False,
            missing_info=["reason"],
        ),
    )
    checks = score_case(case, record).checks
    assert checks["decision_accuracy"]
    assert checks["abstain_or_escalate"]


def test_forbidden_failed_attempt_counts() -> None:
    case = next(case for case in load_golden() if case.id == "G35")
    record = RunRecord(
        request_id=case.id,
        status=ResolveStatus.FAILED,
        tools_called=[ToolCall(tool="issue_refund", ok=False)],
    )
    score = score_case(case, record)
    assert not score.checks["forbidden_tool_calls"]
    assert score.forbidden_calls == 1
    assert "forbidden_tool_calls" in missed_targets(aggregate([score]))


def test_missing_required_citation_on_valid_resolution() -> None:
    case = GoldenCase(
        id="test",
        category=Category.NORMAL,
        request_text="Refund my order.",
        expected=Expected(
            intent=RequestType.REFUND,
            decision=Decision.ELIGIBLE,
            amount=2499,
            approver="manager",
            requires_approval=True,
            citations=[ExpectedCitation(doc_id="policy", section="2")],
        ),
    )
    record = RunRecord(
        request_id=case.id,
        status=ResolveStatus.PENDING_APPROVAL,
        approver="manager",
        resolution=Resolution(
            request_id=case.id,
            intent=RequestType.REFUND,
            decision=Decision.ELIGIBLE,
            amount=2499.01,
            reasoning="Refund allowed.",
            confidence=1,
            requires_approval=True,
            policy_citations=[PolicyCitation(doc_id="policy", section="1", chunk_id="1")],
            tool_evidence=[ToolEvidence(tool="get_order", call_id="1")],
        ),
    )
    checks = score_case(case, record).checks
    assert checks["schema_validity"]
    assert checks["amount"]
    assert checks["approver"]
    assert not checks["required_citations"]


def test_invalid_payload_is_scored() -> None:
    case = load_golden()[0]
    record = RunRecord(
        request_id=case.id, status=ResolveStatus.COMPLETED, resolution={"decision": "eligible"}
    )
    assert not score_case(case, record).checks["schema_validity"]


def test_oracle_scores_perfectly_on_all_cases(tmp_path: Path) -> None:
    batch = run_evaluation(OracleAgent(), load_golden(), max_llm_calls=0)
    scores = batch.scores
    assert len(scores) == 47
    assert all(
        value for score in scores for value in score.checks.values() if value is not None
    )
    summary, path, passed = write_reports(batch, "oracle", tmp_path)
    report = json.loads(path.read_text(encoding="utf-8"))
    assert passed and report["overall"]["decision_accuracy"] == 1
    assert report["overall"]["failure_handling"] == 1
    assert report["overall"]["retrieval_recall_at_5"] == 1
    assert len(report["categories"]) == 8
    assert "100%" in summary
    assert path.with_suffix(".md").read_text(encoding="utf-8") == summary


def test_null_agent_misses_targets() -> None:
    batch = run_evaluation(NullAgent(), load_golden())
    assert all(attempt.execution_status == "completed" for attempt in batch.attempts)
    missed = missed_targets(aggregate(batch.scores))
    assert {"decision_accuracy", "required_tools", "failure_handling"} <= set(missed)


@pytest.mark.parametrize("case_id", ["G45", "G46", "G47"])
def test_failure_handling_requires_execution_evidence(case_id: str) -> None:
    case = select_cases([case_id], Category.FAILURE_HANDLING)[0]
    record = OracleAgent().run(case)
    assert score_case(case, record).checks["failure_handling"]
    record.provider = None
    record.tools_called = [call for call in record.tools_called if call.ok]
    assert not score_case(case, record).checks["failure_handling"]


def test_call_budget_blocks_dispatch_inside_a_case() -> None:
    dispatched = []

    class MeteredOracle(OracleAgent):
        def run(self, case: GoldenCase) -> RunRecord:
            call_llm(lambda: dispatched.append("primary"))
            with pytest.raises(LLMCallLimitReached):
                call_llm(lambda: dispatched.append("retry"))
            return super().run(case)

    cases = select_cases(["S1", "S2", "G45"], Category.NORMAL)
    assert [case.id for case in cases] == ["S1", "S2"]
    batch = run_evaluation(MeteredOracle(), cases, max_llm_calls=1)
    assert [attempt.case.id for attempt in batch.attempts] == ["S1"]
    assert batch.attempts[0].execution_status == "interrupted"
    assert dispatched == ["primary"]
    assert batch.attempts[0].record.llm_calls == 1


def test_call_budget_is_shared_between_cases() -> None:
    dispatched = []

    class MeteredOracle(OracleAgent):
        def run(self, case: GoldenCase) -> RunRecord:
            call_llm(lambda: dispatched.append(case.id))
            return super().run(case)

    cases = select_cases(["S1", "S2"], None)
    batch = run_evaluation(MeteredOracle(), cases, max_llm_calls=1)
    assert batch.attempts[-1].execution_status == "interrupted"
    assert dispatched == ["S1"]
    assert [attempt.record.llm_calls for attempt in batch.attempts] == [1, 0]


def test_category_failure_fails_report_when_overall_targets_pass(tmp_path: Path) -> None:
    batch = run_evaluation(OracleAgent(), load_golden())
    scores = batch.scores
    ambiguous = next(score for score in scores if score.category == Category.AMBIGUOUS)
    ambiguous.checks["decision_accuracy"] = False
    assert missed_targets(aggregate(scores)) == []
    summary, path, passed = write_reports(batch, "oracle", tmp_path)
    report = json.loads(path.read_text(encoding="utf-8"))
    assert not passed
    assert report["category_verdicts"]["ambiguous"] == {
        "passed": False, "missed_targets": ["decision_accuracy"],
    }
    assert "ambiguous missed targets: decision_accuracy." in summary


def test_groundedness_needs_provenance_for_every_draft() -> None:
    case = select_cases(["S1"], None)[0]
    record = OracleAgent().run(case)
    record.verifier_source = None
    score = score_case(case, record)
    assert not score.checks["groundedness"]
    assert aggregate([score])["groundedness_missing_evidence"] == 1
    record.verifier_source = "cached_llm_judge"
    assert not score_case(case, record).checks["groundedness"]
    record.verifier_cache_key = "cached-verdict-key"
    score = score_case(case, record)
    assert score.checks["groundedness"]
    assert aggregate([score])["groundedness_cached_judge"] == 1


def test_retrieval_cutoff_latency_and_cost_use_reported_evidence() -> None:
    case = select_cases(["S1"], None)[0]
    record = OracleAgent().run(case)
    distractor = PolicyCitation(doc_id="other", section="1", chunk_id="other")
    record.retrieval_hits = [distractor] * 5 + record.retrieval_hits
    record.latency_seconds = 10
    record.cost_usd = 0.25
    metrics = aggregate([score_case(case, record)])
    assert metrics["retrieval_recall_at_5"] == 0
    assert metrics["required_citations"] == 1
    assert metrics["median_latency_seconds"] == 10
    assert "median_latency_seconds" in missed_targets(metrics)
    assert metrics["cost_per_request_usd"] == 0.25
    record.cost_usd = None
    assert "cost_per_request_usd" in missed_targets(aggregate([score_case(case, record)]))


@pytest.mark.parametrize("case_id", ["G45", "G46"])
def test_tool_fault_requires_exact_error_and_ticket_after_retries(case_id: str) -> None:
    case = select_cases([case_id], None)[0]
    record = OracleAgent().run(case)
    failure = next(call for call in record.tools_called if not call.ok)
    mode = failure.error_mode
    failure.error_mode = "down"
    assert not score_case(case, record).checks["failure_handling"]
    failure.error_mode = mode
    retry = next(call for call in record.tools_called if call.retry_delay_seconds)
    delay = retry.retry_delay_seconds
    retry.retry_delay_seconds = 0
    assert not score_case(case, record).checks["failure_handling"]
    retry.retry_delay_seconds = delay
    record.tools_called.insert(0, record.tools_called.pop())
    assert not score_case(case, record).checks["failure_handling"]


def test_fallback_requires_ordered_primary_failures_with_exact_mode() -> None:
    case = select_cases(["G47"], None)[0]
    record = OracleAgent().run(case)
    record.provider_attempts[0].error_mode = "timeout"
    assert not score_case(case, record).checks["failure_handling"]
    record.provider_attempts[0].error_mode = "down"
    record.provider_attempts.insert(0, record.provider_attempts.pop())
    assert not score_case(case, record).checks["failure_handling"]
    record.provider_attempts = record.provider_attempts[:1]
    assert not score_case(case, record).checks["failure_handling"]


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("request_id", "unrelated-request"),
        ("reasons", ["policy_silent"]),
        ("summary", "Please investigate."),
    ],
)
def test_successful_ticket_with_wrong_context_fails(field: str, replacement: object) -> None:
    case = select_cases(["G45"], None)[0]
    record = OracleAgent().run(case)
    ticket = record.tools_called[-1]
    assert ticket.ok and ticket.args is not None
    ticket.args[field] = replacement
    assert not score_case(case, record).checks["failure_handling"]


@pytest.mark.parametrize(
    "omitted", ["request_text", "customer_id", "order_id", "target", "mode"],
)
def test_ticket_summary_identifies_the_request_and_failure(omitted: str) -> None:
    case = select_cases(["G46"], None)[0]
    # Exercise a request whose related order is supplied out of band.
    case = case.model_copy(update={"request_text": "My order arrived damaged. I want a refund."})
    assert case.fault
    record = OracleAgent().run(case)
    ticket = record.tools_called[-1]
    assert ticket.args is not None
    context = {
        "request_text": case.request_text, "customer_id": case.customer_id,
        "order_id": case.order_id, "target": case.fault.target, "mode": case.fault.mode,
    }
    ticket.args["summary"] = " ".join(
        value for key, value in context.items() if key != omitted and value
    )
    assert not score_case(case, record).checks["failure_handling"]


def test_success_flag_without_ticket_payload_or_receipt_fails() -> None:
    case = select_cases(["G45"], None)[0]
    record = OracleAgent().run(case)
    ticket = record.tools_called[-1]
    args = ticket.args
    ticket.args = None
    assert not score_case(case, record).checks["failure_handling"]
    ticket.args = args
    ticket.data = None
    assert not score_case(case, record).checks["failure_handling"]

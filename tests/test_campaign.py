"""Offline dispatch pacing and saved-report regression tests."""

import json
from pathlib import Path

import httpx
import pytest

from evaluation import budget
from core.llm.telemetry import RequestTelemetry, current_request
from evaluation.agents.oracle import OracleAgent
from evaluation.combine import combine, source_digest
from evaluation.guarded_transport import GuardedTransport
from evaluation.runner import BatchRun, run_evaluation, select_cases, write_reports
from evaluation.scoring import aggregate
from evaluation.scoring import score_case


def test_dispatch_spacing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Space actual forwards independently and never sleep for a blocked request."""
    clock = [0.0]
    monkeypatch.setattr(budget, "monotonic", lambda: clock[0])
    monkeypatch.setattr(budget, "sleep", lambda delay: clock.append(clock.pop() + delay))
    guard = budget.LLMCallBudget(3, {"a": 5, "b": 60})
    times = []

    def forward(request: httpx.Request) -> httpx.Response:
        times.append(clock[0])
        return httpx.Response(200)

    transport = httpx.MockTransport(forward)
    request = httpx.Request("GET", "https://example.invalid")
    for name in ("a", "b", "a"):
        attempt = RequestTelemetry()
        token = current_request.set(attempt)
        try:
            GuardedTransport(guard, transport, name).handle_request(request)
            clock[0] += 1
        finally:
            current_request.reset(token)
    assert guard.wait_by_attempt == {attempt.attempt_id: 3}
    with pytest.raises(budget.LLMCallLimitReached):
        GuardedTransport(guard, transport, "b").handle_request(request)
    assert times == [0, 1, 5] and guard.calls == 3 and guard.wait_seconds == {"a": 3}
    with pytest.raises(ValueError):
        budget.LLMCallBudget(1, {"a": float("nan")})


def _save(directory: Path, batch: BatchRun, diagnostic: bool = False) -> Path:
    batch.configuration.update(source=source_digest(), diagnostic=diagnostic)
    return write_reports(batch, "oracle", directory)[1]


def test_combined_metrics_and_duplicates(tmp_path: Path) -> None:
    """Use individual records for medians, failures, coverage and denominators."""
    cases = select_cases(None, None)
    first = run_evaluation(OracleAgent(), cases[:1])
    rest = run_evaluation(OracleAgent(), cases[1:])
    first.attempts[0].record.latency_seconds = 99
    for a in rest.attempts:
        a.record.latency_seconds = 1
    original = _save(tmp_path, first)
    before = original.read_bytes()
    _save(tmp_path, rest)
    _save(tmp_path, first, diagnostic=True)
    batch, name = combine(tmp_path)
    _, path, _ = write_reports(batch, name, tmp_path / "summary")
    data = json.loads(path.read_text())
    assert data["full_set_scored"] and data["scored_case_count"] == 47
    assert data["overall"] == aggregate(first.scores + rest.scores)
    assert data["overall"]["median_latency_seconds"] == 1
    assert data["macro_recall_at_5"] == 1 and original.read_bytes() == before
    _save(tmp_path, first)
    with pytest.raises(ValueError, match="Duplicate"):
        combine(tmp_path)


def test_interruption_and_incompatible_config(tmp_path: Path) -> None:
    """Preserve unscored coverage and allow only a compatible continuation."""
    cases = select_cases(["S1", "S4"], None)
    batch = run_evaluation(OracleAgent(), cases, 1)
    batch.attempts = batch.attempts[:1]
    attempt = batch.attempts[0]
    attempt.execution_status, attempt.score = "interrupted", None
    attempt.interruption_reason = "LLMRateLimited"
    batch.provider_calls = attempt.record.llm_calls = 1
    _save(tmp_path, batch)
    partial, name = combine(tmp_path)
    _, path, _ = write_reports(partial, name, tmp_path / "summary")
    data = json.loads(path.read_text())
    assert data["interrupted_case_ids"] == ["S1"] and data["scored_case_ids"] == []
    assert len(data["unattempted_case_ids"]) == 46
    _save(tmp_path, run_evaluation(OracleAgent(), cases))
    resumed, _ = combine(tmp_path)
    assert resumed.provider_calls == 1 and len(resumed.scores) == 2
    assert resumed.sources[-1]["excluded_records"][0]["request_id"] == "S1"
    _save(tmp_path, run_evaluation(OracleAgent(), cases, intervals={"a": 2}))
    with pytest.raises(ValueError, match="Incompatible"):
        combine(tmp_path)


def test_execution_failure_cannot_be_replaced(tmp_path: Path) -> None:
    """Count failed executions even when a successful diagnostic exists."""
    cases = select_cases(["S1"], None)
    failed = run_evaluation(OracleAgent(), cases)
    attempt = failed.attempts[0]
    attempt.execution_status = "failed"
    attempt.record.error = "FixtureError"
    attempt.record.resolution = None
    attempt.score = score_case(attempt.case, attempt.record)
    _save(tmp_path, failed)
    _save(tmp_path, run_evaluation(OracleAgent(), cases), diagnostic=True)
    combined, _ = combine(tmp_path)
    assert combined.attempts[0].execution_status == "failed"
    assert aggregate(combined.scores)["decision_accuracy"] == 0
    _save(tmp_path, run_evaluation(OracleAgent(), cases))
    with pytest.raises(ValueError, match="Duplicate"):
        combine(tmp_path)

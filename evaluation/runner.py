"""Select golden cases, run an agent, and write timestamped reports."""

import json
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any, Literal

from core.llm.errors import LLMRateLimited
from domain.refunds.contracts import Decision, ResolveStatus
from domain.refunds.golden import Category, GoldenCase, load_golden
from evaluation.agent_interface import Agent, RunRecord
from evaluation.budget import LLMCallBudget, LLMCallLimitReached, active_budget
from evaluation.scoring import TARGETS, CaseScore, aggregate, missed_targets, score_case


def select_cases(ids: list[str] | None, category: Category | None) -> list[GoldenCase]:
    """Load cases matching both filters and reject unknown IDs or empty selections."""
    cases = load_golden()
    unknown = set(ids or ()) - {case.id for case in cases}
    if unknown:
        raise ValueError(f"Unknown case IDs: {', '.join(sorted(unknown))}")
    selected = [
        case for case in cases
        if (ids is None or case.id in ids) and (category is None or case.category == category)
    ]
    if not selected:
        raise ValueError("No matching evaluation cases.")
    return selected


@dataclass
class CaseRun:
    """Execution outcome and raw agent record, separate from evaluation checks."""

    case: GoldenCase
    record: RunRecord
    execution_status: Literal["completed", "failed", "interrupted"]
    interruption_reason: str | None
    score: CaseScore | None


@dataclass
class BatchRun:
    """Planned work, attempted results, and the shared provider budget."""

    planned: list[GoldenCase]
    attempts: list[CaseRun]
    provider_calls: int
    max_llm_calls: int | None
    timing: dict[str, Any] = field(default_factory=dict)
    configuration: dict[str, Any] = field(default_factory=dict)
    sources: list[dict[str, Any]] = field(default_factory=list)

    @property
    def scores(self) -> list[CaseScore]:
        """Return scored records, excluding cases interrupted during execution."""
        return [attempt.score for attempt in self.attempts if attempt.score is not None]


def run_evaluation(
    agent: Agent, cases: list[GoldenCase], max_llm_calls: int | None = None,
    *, intervals: dict[str, float] | None = None,
) -> BatchRun:
    """Run cases with one shared budget and stop on quota or a blocked call."""
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("Duplicate evaluation case")
    budget = LLMCallBudget(max_llm_calls, intervals)
    started = perf_counter()
    lifecycle = getattr(agent, "evaluation_batch", nullcontext)
    with lifecycle() as timing:
        if timing and timing.get("startup_failure_phase"):
            batch = BatchRun(list(cases), [], 0, max_llm_calls)
        else:
            batch = _run_cases(agent, cases, budget)
    batch.timing = {**(timing or {}), "batch_wall_seconds": perf_counter() - started}
    batch.timing["provider_wait_seconds"] = budget.wait_seconds
    batch.timing["pacing_seconds_by_attempt_id"] = budget.wait_by_attempt
    batch.configuration["intervals"] = budget.intervals
    return batch


def _run_cases(
    agent: Agent, cases: list[GoldenCase], budget: LLMCallBudget,
) -> BatchRun:
    attempts = []
    token = active_budget.set(budget)
    try:
        for case in cases:
            calls_before = budget.calls
            start = perf_counter()
            try:
                record = agent.run(case)
            except Exception as error:
                record = RunRecord(
                    request_id=case.id, status=ResolveStatus.FAILED,
                    latency_seconds=perf_counter() - start, error=type(error).__name__,
                )
            record = record.model_copy(update={"llm_calls": budget.calls - calls_before})
            if budget.blocked or record.error == LLMCallLimitReached.__name__:
                reason = LLMCallLimitReached.__name__
            elif record.error == LLMRateLimited.__name__:
                reason = LLMRateLimited.__name__
            else:
                reason = None
            if reason:
                attempts.append(CaseRun(case, record, "interrupted", reason, None))
                break
            status = "failed" if record.error else "completed"
            attempts.append(CaseRun(case, record, status, None, score_case(case, record)))
    finally:
        active_budget.reset(token)
    return BatchRun(list(cases), attempts, budget.calls, budget.limit)


def _format(name: str, value: float | int | None) -> str:
    if value is None:
        return "N/A"
    if name in {
        "forbidden_tool_calls", "cases", "groundedness_cached_judge", "groundedness_oracle_fixture",
        "groundedness_missing_evidence", "groundedness_passed", "groundedness_applicable",
        "verification_reached", "latency_records", "cost_records",
    }:
        return str(value)
    if name == "median_latency_seconds":
        return f"{value:.3f} s"
    if name == "cost_per_request_usd":
        return f"USD {value:.6f}"
    return f"{value:.2%}".replace(".00%", "%")


def _batch_details(batch: BatchRun) -> dict[str, Any]:
    planned = [case.id for case in batch.planned]
    attempted = [attempt.case.id for attempt in batch.attempts]
    completed = [attempt.case.id for attempt in batch.attempts if attempt.execution_status == "completed"]
    failed = [attempt.case.id for attempt in batch.attempts if attempt.execution_status == "failed"]
    interrupted = {attempt.case.id: attempt.interruption_reason for attempt in batch.attempts
                   if attempt.execution_status == "interrupted"}
    unattempted = [case_id for case_id in planned if case_id not in attempted]
    resume = [case_id for case_id in planned if case_id not in completed]
    expected_verification = [
        case.id for case in batch.planned if case.expected.decision in {Decision.ELIGIBLE, Decision.NOT_ELIGIBLE}
    ]
    reached = {attempt.case.id for attempt in batch.attempts if attempt.record.verification_reached}
    return {
        "verification_expected_case_ids": expected_verification,
        "verification_expected_unreached_case_ids": [case_id for case_id in expected_verification
                                                    if case_id not in reached],
        "report_status": (
            "infrastructure_blocked" if batch.timing.get("startup_failure_phase")
            else ("complete" if not resume else "partial")
        ),
        "planned_case_count": len(planned), "planned_case_ids": planned,
        "attempted_case_count": len(attempted), "attempted_case_ids": attempted,
        "completed_case_count": len(completed), "completed_case_ids": completed,
        "failed_case_ids": failed,
        "interrupted_case_ids": list(interrupted), "interruption_reasons": interrupted,
        "unattempted_case_count": len(unattempted), "unattempted_case_ids": unattempted,
        "completed_coverage": len(completed) / len(planned) if planned else 0,
        "scored_case_count": len(batch.scores), "provider_calls_consumed": batch.provider_calls,
        "max_llm_calls": batch.max_llm_calls, "resume_case_ids": resume,
    }


def _case_payload(batch: BatchRun) -> list[dict[str, Any]]:
    cases = []
    for attempt in batch.attempts:
        payload = asdict(attempt.score) if attempt.score else {
            "case_id": attempt.case.id, "category": attempt.case.category.value, "checks": None,
        }
        payload.update(
            execution_status=attempt.execution_status, interruption_reason=attempt.interruption_reason,
            business_status=(
                None if attempt.record.status is ResolveStatus.FAILED
                and attempt.execution_status != "completed" else attempt.record.status.value
            ),
            record=attempt.record.model_dump(mode="json"),
        )
        cases.append(payload)
    cases.extend({
        "case_id": case.id, "category": case.category.value, "execution_status": "unattempted",
        "business_status": None, "interruption_reason": None, "checks": None, "record": None,
    } for case in batch.planned if case.id not in {a.case.id for a in batch.attempts})
    return cases


def _metric_table(
    groups: dict[str, list[CaseScore]], planned_counts: dict[str, int], partial: bool,
) -> tuple[list[str], dict[str, Any], dict[str, list[str]], dict[str, dict[str, int]]]:
    metrics = {name: aggregate(scores) if scores else {} for name, scores in groups.items()}
    misses = {name: missed_targets(values) if values else [] for name, values in metrics.items()}
    # Reuse the scorer's applicability rules, including escalation categories.
    denominators = {}
    for name, scores in groups.items():
        single_cases = [aggregate([score]) for score in scores]
        counts = {metric: sum(values.get(metric) is not None for values in single_cases)
                  for metric in TARGETS}
        counts["retrieval_recall_at_5"] = sum(score.expected_citations for score in scores)
        denominators[name] = counts
    headers = [
        f"{name} ({len(scores)}/{planned_counts[name]} scored)" if partial else name
        for name, scores in groups.items()
    ]
    header = ["Metric", "Target", *headers]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * len(header)) + " |",
    ]
    for metric in [
        "cases", *TARGETS, "groundedness_cached_judge", "groundedness_oracle_fixture",
        "groundedness_missing_evidence", "groundedness_passed", "groundedness_applicable",
        "verification_reached", "latency_records", "cost_records",
    ]:
        target = TARGETS.get(metric)
        target_label = f"{target[0]} {_format(metric, target[1])}" if target else "-"
        cells = []
        for name, values in metrics.items():
            value = values.get(metric)
            denominator = denominators[name].get(metric, 0)
            if metric == "failure_handling" and denominator:
                cells.append(f'{values["failure_cases_passed"]}/{denominator}')
            else:
                cell = _format(metric, value)
                if partial and metric in TARGETS and value is not None:
                    unit = "citations" if metric == "retrieval_recall_at_5" else "cases"
                    cell += f" (n={denominator} {unit})"
                cells.append(cell)
        lines.append("| " + " | ".join([metric, target_label, *cells]) + " |")
    verdicts = []
    for name, values in metrics.items():
        if partial:
            verdicts.append("PARTIAL")
        elif misses[name]:
            verdicts.append("FAIL")
        else:
            verdicts.append("UNMEASURED" if values.get("groundedness") is None else "PASS")
    lines.append("| " + " | ".join(["Target verdict", "-", *verdicts]) + " |")
    return lines, metrics, misses, denominators


def write_reports(batch: BatchRun, agent_name: str, output_dir: Path) -> tuple[str, Path, bool]:
    """Write complete or partial reports with coverage, execution, and score data."""
    details = _batch_details(batch)
    blocked = details["report_status"] == "infrastructure_blocked"
    partial = details["report_status"] == "partial"
    scores = batch.scores
    groups = {"Overall": scores}
    planned_counts = {"Overall": len(batch.planned)}
    for category in Category:
        count = sum(case.category == category for case in batch.planned)
        if count:
            groups[category.value] = [score for score in scores if score.category == category]
            planned_counts[category.value] = count
    table, metrics, misses, denominators = _metric_table(groups, planned_counts, partial)
    unmeasured = [name for name, values in metrics.items() if values.get("groundedness") is None]
    passed = bool(scores) and not partial and not any(misses.values()) and "Overall" not in unmeasured
    budget_exceeded = LLMCallLimitReached.__name__ in details["interruption_reasons"].values()
    report_label = details["report_status"].replace("_", "-").title()
    lines = [f"# Evaluation report ({agent_name})", "", f"**{report_label} report**", ""]
    for label in ("Planned", "Attempted", "Completed", "Unattempted"):
        name = label.lower()
        ids = ", ".join(details[f"{name}_case_ids"]) or "none"
        lines.append(f"- {label} ({details[f'{name}_case_count']}) - {ids}")
    interrupted = ", ".join(f"{case_id} ({reason})"
                            for case_id, reason in details["interruption_reasons"].items())
    lines.extend([
        f"- Interrupted - {interrupted or 'none'}",
        f"- Execution failures - {', '.join(details['failed_case_ids']) or 'none'}",
        f"- Scored cases - {details['scored_case_count']}",
        f"- Completed evaluation coverage - {details['completed_coverage']:.2%}",
        f"- Provider calls - {batch.provider_calls} used / "
        f"{batch.max_llm_calls if batch.max_llm_calls is not None else 'unlimited'} budget",
    ])
    expected_verification = details["verification_expected_case_ids"]
    unreached = details["verification_expected_unreached_case_ids"]
    if expected_verification:
        lines.append(f"- Verification reached on expected decision paths - "
                     f"{len(expected_verification) - len(unreached)}/{len(expected_verification)}"
                     f" (unreached: {', '.join(unreached) or 'none'})")
    lines.append(f"- Batch wall time - {batch.timing.get('batch_wall_seconds', 0):.3f} s")
    lines.append(f"- Provider pacing seconds (included in latency) - {batch.timing.get('provider_wait_seconds', {})}")
    cited = [s for s in scores if s.expected_citations]
    macro = sum(s.retrieved_citations / s.expected_citations for s in cited) / len(cited) if cited else None
    lines.append(f"- Diagnostic macro Recall@5 - {_format('macro', macro)} ({len(cited)} cited cases)")
    lines.append("- USD figures estimate configured API-equivalent cost. Actual billing unknown.")
    for source in batch.sources:
        lines.append(f"- {source['kind']} {source['file']} - {source['ids']} ({source['calls']} calls)")
    if blocked:
        lines.append(f"- Failed startup phase - {batch.timing['startup_failure_phase']}")
        lines.append(f"- Startup error - {batch.timing['startup_error']}")
    if "dependency_preparation_seconds" in batch.timing:
        lines.append(f"- Retrieval dependency preparation - {batch.timing['dependency_preparation_seconds']:.3f} s")
        lines.append(f"- Total retrieval startup - {batch.timing['retrieval_startup_seconds']:.3f} s")
    if "retrieval_initialization_seconds" in batch.timing:
        lines.append(f"- Retrieval initialization and warm-up - {batch.timing['retrieval_initialization_seconds']:.3f} s")
    if "retrieval_cleanup_seconds" in batch.timing:
        lines.extend([
            f"- Retrieval worker cleanup wait - {batch.timing['retrieval_cleanup_seconds']:.3f} s",
            f"- Retrieval worker pending at report - {batch.timing['retrieval_worker_pending']}",
            f"- Retrieval initialization error - {batch.timing['retrieval_initialization_error'] or 'none'}",
            "- Latency target uses case execution including case cleanup, with batch warm-up and worker drain reported separately.",
        ])
    if details["resume_case_ids"]:
        lines.append(f"- Resume with `--cases {','.join(details['resume_case_ids'])}`")
    lines.extend(["", *table, ""])
    if blocked:
        lines.append("Infrastructure blocked before case execution. Quality metrics are unmeasured.")
    elif partial:
        lines.append("Partial metrics exclude interrupted and unattempted cases. Execution failures are scored.")
    else:
        lines.append("Targets passed." if passed else "Evaluation failed.")
    if unmeasured:
        lines.append(f"Groundedness unmeasured in {', '.join(unmeasured)} (no applicable drafts).")
    if any(attempt.record.graph_latency_seconds is not None for attempt in batch.attempts):
        lines.extend(["", "| Case | Execution | Graph response | Post-graph cleanup |",
                      "| --- | --- | --- | --- |"])
        for attempt in batch.attempts:
            values = [attempt.record.case_execution_seconds, attempt.record.graph_latency_seconds,
                      attempt.record.post_response_cleanup_seconds]
            cells = [_format("median_latency_seconds", value) for value in values]
            lines.append("| " + " | ".join([attempt.case.id, *cells]) + " |")
    for name, failures in misses.items():
        if failures:
            lines.append(f"{name} missed targets: {', '.join(failures)}.")
    if LLMRateLimited.__name__ in details["interruption_reasons"].values():
        lines.append("A provider returned HTTP 429. No quota retry was attempted.")
    if budget_exceeded:
        lines.append("The LLM budget blocked a provider attempt.")
    diagnostics = []
    for attempt in batch.attempts:
        findings = [name for name, result in attempt.score.checks.items() if result is False] if attempt.score else []
        if attempt.record.error:
            findings.append(attempt.record.error)
        if findings:
            diagnostics.append(f"- {attempt.case.id} ({attempt.case.category.value}) - {', '.join(findings)}")
    if diagnostics:
        lines.extend(["", "## Case diagnostics", "", *diagnostics])
    if blocked:
        metrics = {name: dict.fromkeys(TARGETS) for name in groups}
    summary = "\n".join(lines) + "\n"
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{timestamp}.json"
    report = {
        "configuration": batch.configuration, "sources": batch.sources,
        "macro_recall_at_5": macro, "actual_billed_usd": None,
        "cost_basis": "configured USD per million tokens, unavailable if unattributed",
        "scored_case_ids": [s.case_id for s in scores],
        "full_set_scored": {s.case_id for s in scores} == {c.id for c in load_golden()},
        **details, "agent": agent_name, "passed": passed, "budget_exceeded": budget_exceeded,
        "targets": TARGETS, "missed_targets": misses["Overall"], "overall": metrics["Overall"],
        "categories": {name: values for name, values in metrics.items() if name != "Overall"},
        "category_verdicts": {
            name: {"passed": not partial and not failures and name not in unmeasured, "missed_targets": failures}
            for name, failures in misses.items() if name != "Overall"
        },
        "metric_denominators": denominators,
        "batch_timing": batch.timing,
        "groundedness_unmeasured_groups": unmeasured,
        "cases": _case_payload(batch),
    }
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    path.with_suffix(".md").write_text(summary, encoding="utf-8")
    return summary, path, passed

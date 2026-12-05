"""Select golden cases, run an agent, and write timestamped reports."""

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

from domain.refunds.contracts import ResolveStatus
from domain.refunds.golden import Category, GoldenCase, load_golden
from evaluation.agent_interface import Agent, RunRecord
from evaluation.budget import LLMCallBudget, active_budget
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


def run_evaluation(
    agent: Agent, cases: list[GoldenCase], max_llm_calls: int | None = None,
) -> tuple[list[CaseScore], bool]:
    """Run cases with one shared budget and report any blocked provider attempt."""
    scores = []
    budget = LLMCallBudget(max_llm_calls)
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
            scores.append(score_case(case, record))
            if budget.blocked:
                break
    finally:
        active_budget.reset(token)
    return scores, budget.blocked


def _format(name: str, value: float | int | None) -> str:
    if value is None:
        return "N/A"
    if name in {
        "forbidden_tool_calls", "cases", "groundedness_cached_judge", "groundedness_oracle_fixture",
        "groundedness_missing_evidence", "latency_records", "cost_records",
    }:
        return str(value)
    if name == "median_latency_seconds":
        return f"{value:.3f} s"
    if name == "cost_per_request_usd":
        return f"USD {value:.6f}"
    return f"{value:.2%}".replace(".00%", "%")


def write_reports(
    scores: list[CaseScore], agent_name: str, output_dir: Path, budget_exceeded: bool,
) -> tuple[str, Path, bool]:
    """Write JSON and Markdown reports and return the summary and target verdict."""
    overall = aggregate(scores)
    categories = {
        category.value: aggregate([score for score in scores if score.category == category])
        for category in Category if any(score.category == category for score in scores)
    }
    missed = missed_targets(overall)
    category_misses = {name: missed_targets(metrics) for name, metrics in categories.items()}
    passed = not missed and not any(category_misses.values()) and not budget_exceeded
    groups = {"Overall": overall, **categories}
    header = ["Metric", "Target", *groups]
    lines = [
        f"# Evaluation report ({agent_name})",
        "",
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * len(header)) + " |",
    ]
    for name in [
        "cases", *TARGETS, "groundedness_cached_judge", "groundedness_oracle_fixture",
        "groundedness_missing_evidence", "latency_records", "cost_records",
    ]:
        target = TARGETS.get(name)
        target_label = f"{target[0]} {_format(name, target[1])}" if target else "-"
        if name == "failure_handling":
            cells = [
                f'{metrics["failure_cases_passed"]}/{metrics["failure_cases_total"]}'
                if metrics["failure_cases_total"] else "N/A"
                for metrics in groups.values()
            ]
        else:
            cells = [_format(name, metrics[name]) for metrics in groups.values()]
        lines.append("| " + " | ".join([name, target_label, *cells]) + " |")
    verdicts = ["FAIL" if failures else "PASS" for failures in [missed, *category_misses.values()]]
    lines.append("| " + " | ".join(["Target verdict", "-", *verdicts]) + " |")
    lines.extend(["", "Targets passed." if passed else "Evaluation failed."])
    if missed:
        lines.append(f"Missed targets: {', '.join(missed)}.")
    for name, failures in category_misses.items():
        if failures:
            lines.append(f"{name} missed targets: {', '.join(failures)}.")
    if budget_exceeded:
        lines.append("The LLM budget blocked a provider attempt.")
    summary = "\n".join(lines) + "\n"
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{timestamp}.json"
    report = {
        "agent": agent_name,
        "passed": passed,
        "budget_exceeded": budget_exceeded,
        "targets": TARGETS,
        "missed_targets": missed,
        "overall": overall,
        "categories": categories,
        "category_verdicts": {
            name: {"passed": not failures, "missed_targets": failures}
            for name, failures in category_misses.items()
        },
        "cases": [
            dict(asdict(score), record=score.record.model_dump(mode="json")) for score in scores
        ],
    }
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    path.with_suffix(".md").write_text(summary, encoding="utf-8")
    return summary, path, passed

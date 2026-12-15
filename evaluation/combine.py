"""Combine a campaign directory of original CLI reports in timestamp order."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any

from domain.refunds.golden import load_golden
from evaluation.agent_interface import RunRecord
from evaluation.runner import BatchRun, CaseRun, write_reports
from evaluation.scoring import score_case


def source_digest() -> str:
    """Fingerprint executable sources, prompts, policies, fixtures and pins."""
    root = Path(__file__).resolve().parents[1]
    digest = sha256()
    files = list(root.glob("requirements*.txt"))
    for folder in ("agent", "core", "domain", "evaluation", "tools"):
        files.extend(p for p in (root / folder).rglob("*")
                     if p.suffix in {".py", ".md", ".sql", ".json"})
    for path in sorted(files):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _attempts(report: dict[str, Any], cases: dict) -> list[CaseRun]:
    rows = report["cases"]
    ids = [row["case_id"] for row in rows]
    if ids != report["planned_case_ids"] or len(set(ids)) != len(ids) or not set(ids) <= cases.keys():
        raise ValueError("Invalid case inventory")
    attempts = []
    for row in rows:
        case = cases[row["case_id"]]
        status = row["execution_status"]
        if status == "unattempted" and row["record"] is None:
            continue
        record = RunRecord.model_validate(row["record"])
        if record.request_id != case.id or status not in {"completed", "failed", "interrupted"}:
            raise ValueError("Invalid attempt")
        score = None if status == "interrupted" else score_case(case, record)
        if row["checks"] != (score.checks if score else None):
            raise ValueError("Saved checks disagree with rescoring")
        attempts.append(CaseRun(case, record, status, row["interruption_reason"], score))
    if ([a.case.id for a in attempts] != report["attempted_case_ids"]
            or sum(a.record.llm_calls for a in attempts) != report["provider_calls_consumed"]):
        raise ValueError("Inconsistent dispatch or coverage totals")
    return attempts


def combine(directory: Path) -> tuple[BatchRun, str]:
    """Retain every score, permitting continuation only after an interruption."""
    cases = {case.id: case for case in load_golden()}
    batch = BatchRun(list(cases.values()), [], 0, 0)
    selected: dict[str, CaseRun] = {}
    waits: Counter[str] = Counter()
    version = source_digest()
    agent = ""
    for path in sorted(directory.glob("*.json")):
        report = json.loads(path.read_text(encoding="utf-8"))
        config = report.get("configuration", {})
        if config.get("source") != version or report.get("sources"):
            raise ValueError(f"Missing or incompatible source version or nested summary: {path.name}")
        attempts = _attempts(report, cases)
        diagnostic = config["diagnostic"]
        calls = report["provider_calls_consumed"]
        batch.sources.append({
            "file": path.name, "kind": "diagnostic" if diagnostic else "benchmark",
            "ids": report["attempted_case_ids"], "calls": calls,
            "interrupted": report["interruption_reasons"], "unattempted": report["unattempted_case_ids"],
            "timing": report["batch_timing"], "budget": report["max_llm_calls"],
            "configuration": config, "agent": report["agent"],
            "excluded_records": [],
        })
        if diagnostic:
            continue
        if agent and (config != batch.configuration or agent != report["agent"]):
            raise ValueError("Incompatible campaign settings")
        agent, batch.configuration = report["agent"], config
        batch.provider_calls += calls
        limit = report["max_llm_calls"]
        batch.max_llm_calls = None if limit is None or batch.max_llm_calls is None else batch.max_llm_calls + limit
        timing = report["batch_timing"]
        waits.update(timing["provider_wait_seconds"])
        batch.timing["batch_wall_seconds"] = batch.timing.get("batch_wall_seconds", 0) + timing["batch_wall_seconds"]
        for attempt in attempts:
            key = attempt.case.id
            if prior := selected.get(key):
                if prior.score is not None:
                    raise ValueError(f"Duplicate scored case {key}")
                batch.sources[-1]["excluded_records"].append(prior.record.model_dump(mode="json"))
                batch.sources[-1]["kind"] = "benchmark with interrupted continuation"
            selected[key] = attempt
    if not agent:
        raise ValueError("No benchmark reports")
    batch.timing["provider_wait_seconds"] = dict(waits)
    batch.attempts = [selected[key] for key in cases if key in selected]
    return batch, agent


def main() -> None:
    """Write summaries outside the immutable input directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    directory = parser.parse_args().directory
    batch, agent = combine(directory)
    summary, path, passed = write_reports(batch, agent, directory / "summary")
    print(summary, path)
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()

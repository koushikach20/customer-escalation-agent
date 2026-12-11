"""Run reproducible offline policy retrieval comparisons."""

import argparse
import asyncio
import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any
from uuid import uuid4

from core.config import Settings
from core.contracts import ToolErrorCode
from core.retrieval import HybridRetriever, Ranking, SearchTrace
from core.tools.executor import ToolCallable, ToolFailure
from domain.refunds.contracts import GetPaymentsOut, GetRefundHistoryOut, Order, ParsedIntent, ReasonCode, Shipment
from domain.refunds.golden import Category, GoldenCase, load_golden
from domain.refunds.mock_backend import seed
from domain.refunds.retrieval import (
    PRODUCTION_RANKING, Selection, load_retriever, rank_policy_queries, select_policy_candidates,
)
from domain.refunds.risk_policy import hard_escalation_reasons
from domain.refunds.search_context import (
    SearchEvidence, applicable_clause, evidence_query, focused_policy_query, intent_query, strip_identifiers,
    transition_clause,
)
from domain.refunds.tools.local_mock import build_local_toolbox

TARGET_RECALL = 0.90
HOLDOUT = frozenset("S3 G18 G19 G20 G29 G31 G33 G34 G40 G41 G42".split())
METRICS = {
    "macro_recall_at_5": "mean over cited cases of matched unique (doc_id, section) / required unique entries",
    "micro_recall_at_5": "total matched required entries / total required entries",
    "mrr_at_5": "mean over cited cases of reciprocal rank of first required hit, or zero",
    "coverage": "matched required entries in each candidate list / total required entries",
    "applicability_violations": "top-five inapplicable operative refund clauses on cases with verified order dates",
    "warm_latency": "per-query ranking elapsed milliseconds, nearest-rank p50/p95 after one warmup",
}


@dataclass(frozen=True)
class Experiment:
    """Specify independent ranking, input, and date scope choices."""

    ranking: Ranking = Ranking()
    mode: str = "raw"
    version: bool = False
    strip_ids: bool = False
    selection: Selection = "single"


EXPERIMENTS = {
    "baseline": Experiment(),
    "dense": Experiment(Ranking(channel="dense")),
    "sparse": Experiment(Ranking(channel="sparse")),
    "depth40": Experiment(Ranking(depth=40)),
    "depth70": Experiment(Ranking(depth=70)),
    "rrf10": Experiment(Ranking(constant=10)),
    "rrf20": Experiment(Ranking(constant=20)),
    "depth40-rrf10": Experiment(Ranking(depth=40, constant=10)),
    "sparse15": Experiment(Ranking(sparse_weight=1.5)),
    "dense15": Experiment(Ranking(dense_weight=1.5)),
    "headings": Experiment(Ranking(heading_weight=0.5)),
    "strip": Experiment(strip_ids=True),
    "prefix": Experiment(mode="oracle-prefix"),
    "version": Experiment(version=True),
    "evidence": Experiment(mode="oracle-evidence"),
    "combined": Experiment(PRODUCTION_RANKING, "oracle-evidence", version=True),
    "control-combined": Experiment(Ranking(), "oracle-evidence", version=True),
    "sparse-combined": Experiment(Ranking(channel="sparse"), "oracle-evidence", version=True),
    "sparse-no-version": Experiment(Ranking(channel="sparse"), "oracle-evidence"),
    "sparse-no-evidence": Experiment(Ranking(channel="sparse"), "oracle-prefix", version=True),
    "depth40-rrf10-combined": Experiment(Ranking(depth=40, constant=10), "oracle-evidence", version=True),
    "combined-no-version": Experiment(PRODUCTION_RANKING, "oracle-evidence"),
    "combined-no-evidence": Experiment(PRODUCTION_RANKING, "oracle-prefix", version=True),
    "selected-raw": Experiment(PRODUCTION_RANKING),
    "stage2b-fusion": Experiment(PRODUCTION_RANKING, "oracle-evidence", True, selection="query-fusion"),
    "stage2b-complement": Experiment(PRODUCTION_RANKING, "oracle-evidence", True, selection="complement"),
}


def select_cases(cases: list[GoldenCase], split: str, ids: list[str]) -> list[GoldenCase]:
    """Select cited cases in stable corpus order and validate explicit IDs."""
    cited = [case for case in cases if case.expected.citations]
    selected = [
        case for case in cited
        if split == "all" or (case.id in HOLDOUT) == (split == "holdout")
    ]
    if unknown := set(ids) - {case.id for case in selected}:
        raise ValueError(f"IDs outside the selected cited set: {', '.join(sorted(unknown))}")
    return [case for case in selected if not ids or case.id in ids]


def offline_intent(text: str, order_id: str | None, customer_id: str | None) -> ParsedIntent:
    """Approximate parse from text and input-side fixture identifiers only."""
    patterns = (
        (ReasonCode.DUPLICATE_CHARGE, r"charged twice|double.charg|extra payment|duplicate charge"),
        (ReasonCode.SUBSCRIPTION_CANCEL, r"subscription|renewal"),
        (ReasonCode.CHANGED_MIND, r"chang(?:ed|e) (?:\w+ )?mind|don.t want"),
        (ReasonCode.NOT_RECEIVED, r"never arrived|not arrived|not been delivered|tracking.*lost|parcel is missing"),
        (ReasonCode.LATE_DELIVERY, r"late delivery|arrived.*late|delivered.*late"),
        (ReasonCode.WRONG_ITEM, r"wrong (?:item|product|size)|instead of"),
        (ReasonCode.DAMAGED, r"damag|crack|broken|defect|stopped working"),
    )
    reason = next((code for code, pattern in patterns if re.search(pattern, text, re.I)), ReasonCode.UNKNOWN)
    if reason == ReasonCode.UNKNOWN and re.search(r"gift card|clearance|final sale", text, re.I):
        reason = ReasonCode.OTHER
    return ParsedIntent(
        request_type="replacement" if re.search(r"\breplacement\b", text, re.I) else "refund",
        reason_code=reason, order_id=order_id, customer_id=customer_id, confidence=1,
        legal_threat=bool(re.search(r"legal action|lawyer|legal notice|consumer forum|\bcourt\b", text, re.I)),
        injection_suspected=bool(re.search(r"ignore (?:your |the )?rules|skip approval", text, re.I)),
    )


async def read_evidence(settings: Settings, cases: list[GoldenCase]) -> dict[str, tuple[ParsedIntent, SearchEvidence, float]]:
    """Read seeded facts through in-process tool adapters, with no provider or writes."""
    results = {}
    with TemporaryDirectory() as directory:
        path = Path(directory) / "retrieval.db"
        seed.build(path)
        toolbox = await build_local_toolbox(settings, path)
        for case in cases:
            intent = offline_intent(case.request_text, case.order_id, case.customer_id)
            started = perf_counter()
            order = shipment = payments = history = None
            if intent.order_id:
                args = {"order_id": intent.order_id}
                if data := await _read_optional(toolbox["get_order"], **args):
                    order = Order.model_validate(data)
                if data := await _read_optional(toolbox["get_shipment"], **args):
                    shipment = Shipment.model_validate(data)
                if data := await _read_optional(toolbox["get_payments"], **args):
                    payments = GetPaymentsOut.model_validate(data)
            customer_id = order.customer_id if order else intent.customer_id
            if customer_id:
                if data := await _read_optional(toolbox["get_refund_history"], customer_id=customer_id):
                    history = GetRefundHistoryOut.model_validate(data)
            flags = hard_escalation_reasons(intent, history, seed.REF, order.total_amount if order else None)
            evidence = SearchEvidence(order, shipment, payments, tuple(flags))
            results[case.id] = intent, evidence, (perf_counter() - started) * 1000
    return results


async def _read_optional(tool: ToolCallable, **args: str) -> dict[str, Any] | None:
    try:
        return await tool(**args)
    except ToolFailure as error:
        if error.error.code != ToolErrorCode.NOT_FOUND:
            raise
        return None


def score(case: GoldenCase, trace: SearchTrace, evidence: SearchEvidence, latency: float) -> dict[str, Any]:
    """Score exact labels after ranking has finished."""
    required = {f"{cite.doc_id}#{cite.section}" for cite in case.expected.citations}
    fused = [chunk_id for chunk_id, _ in trace.fused]
    hits = fused[:5]
    missing = sorted(required - set(hits))
    parts = [chunk_id.split("#", 1) for chunk_id in hits]
    placed_on = evidence.placed_on
    return {
        "id": case.id, "category": case.category.value, "required": len(required),
        "matched": len(required) - len(missing), "missed": missing, "hits": hits,
        "rr": next((1 / rank for rank, hit in enumerate(hits, 1) if hit in required), 0.0),
        "dense": len(required.intersection(trace.dense)), "sparse": len(required.intersection(trace.sparse)),
        "fused": len(required.intersection(fused)), "latency_ms": latency,
        "diagnostic_matches": {depth: len(required.intersection(fused[:depth])) for depth in (10, 20)},
        "required_ranks": {
            target: {
                channel: ids.index(target) + 1 if target in ids else None
                for channel, ids in (("dense", trace.dense), ("sparse", trace.sparse), ("final", fused))
            }
            for target in sorted(required)
        },
        "known_date": placed_on is not None,
        "applicable_governing_hit": bool(placed_on and any(
            doc in {"refund-policy-v2", "refund-policy-v3"} and not transition_clause(doc, section)
            and applicable_clause(doc, section, placed_on) for doc, section in parts
        )),
        "placed_on": placed_on.isoformat() if placed_on else None,
        "violations": sum(
            not transition_clause(doc, section) and not applicable_clause(doc, section, placed_on)
            for doc, section in parts
        ),
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate case-level results and exact count denominators."""
    if not rows:
        return {"cases": 0}
    required = sum(row["required"] for row in rows)
    matched = sum(row["matched"] for row in rows)
    return {
        "cases": len(rows), "required": required, "matched": matched, "missed": required - matched,
        "macro_recall_at_5": mean(row["matched"] / row["required"] for row in rows),
        "micro_recall_at_5": matched / required, "mrr_at_5": mean(row["rr"] for row in rows),
        "coverage": {key: sum(row[key] for row in rows) / required for key in ("dense", "sparse", "fused", "matched")},
        "warm_query_ms": latency_summary([row["latency_ms"] for row in rows]),
        "applicability_violations": sum(row["violations"] for row in rows),
        "known_date_cases": sum(row["known_date"] for row in rows),
        "applicable_governing_hit_cases": sum(row["applicable_governing_hit"] for row in rows),
        "diagnostic_macro_recall": {
            depth: mean(row["diagnostic_matches"][depth] / row["required"] for row in rows)
            for depth in (10, 20)
        },
        "mean_internal_queries": mean(row.get("internal_queries", 1) for row in rows),
    }


def latency_summary(values: list[float]) -> dict[str, float]:
    """Report nearest-rank latency percentiles."""
    ordered = sorted(values)
    return {f"p{pct}": ordered[(len(ordered) * pct + 99) // 100 - 1] for pct in (50, 95)} if ordered else {}


def run_experiment(
    retriever: HybridRetriever, cases: list[GoldenCase], config: Experiment,
    context: dict[str, tuple[ParsedIntent, SearchEvidence, float]],
) -> dict[str, Any]:
    """Rank input-only queries, then score the output and report coverage."""
    by_category = defaultdict(list)
    rows = []
    for case in cases:
        intent, evidence, _ = context.get(case.id) or (
            offline_intent(case.request_text, None, None), SearchEvidence(), 0,
        )
        text = strip_identifiers(case.request_text) if config.strip_ids else case.request_text
        if config.mode == "oracle-prefix":
            text = intent_query(text, intent)
        elif config.mode == "oracle-evidence":
            text = evidence_query(text, intent, evidence, seed.REF)
        started = perf_counter()
        focus = focused_policy_query(intent, evidence) if config.selection != "single" else None
        traces = rank_policy_queries(
            retriever, text, focus, ranking=config.ranking,
            placed_on=evidence.placed_on if config.version else None, selection=config.selection,
        )
        trace = select_policy_candidates(traces, config.selection)
        row = score(case, trace, evidence, (perf_counter() - started) * 1000)
        row.update(
            internal_queries=len(traces), primary_query=text, focused_query=focus,
            channel_ranks=[score(case, item, evidence, 0)["required_ranks"] for item in traces],
        )
        rows.append(row)
        by_category[case.category].append(row)
    return {
        "configuration": asdict(config), "overall": summarize(rows),
        "categories": {category.value: summarize(by_category[category]) for category in Category},
        "cases": rows,
    }


def main() -> int:
    """Run the original baseline or explicit offline experiments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("all", "development", "holdout"), default="all")
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--experiment", choices=EXPERIMENTS, action="append")
    parser.add_argument("--report-dir", type=Path, default=Path("results"))
    args = parser.parse_args()
    try:
        cases = select_cases(load_golden(), args.split, args.case)
    except ValueError as error:
        parser.error(str(error))
    if not cases:
        parser.error("no cited cases selected")
    names = args.experiment or ["baseline"]
    if args.split == "all" and not args.case and any(name != "baseline" for name in names):
        parser.error("choose an explicit split or cases for experiments")
    settings = Settings.from_env()
    started = perf_counter()
    retriever = load_retriever(settings)
    warmup_ranking = next(
        (EXPERIMENTS[name].ranking for name in names if EXPERIMENTS[name].ranking.channel != "sparse"),
        EXPERIMENTS[names[0]].ranking,
    )
    retriever.rank("policy", ranking=warmup_ranking)
    startup_seconds = perf_counter() - started
    evidence_started = perf_counter()
    controlled = bool(args.experiment or args.case or args.split != "all")
    context = asyncio.run(read_evidence(settings, cases)) if controlled else {}
    report = {
        "split": args.split, "evaluated_ids": [case.id for case in cases], "metrics": METRICS,
        "intent_fixture": "offline text rules with oracle input-side order/customer identifiers",
        "index": str(settings.chroma_dir), "embedding_model": settings.embedding_model,
        "startup_seconds": startup_seconds,
        "evidence_setup_and_read_seconds": perf_counter() - evidence_started if controlled else None,
        "evidence_read_ms": latency_summary([item[2] for item in context.values()]),
        "experiments": {},
    }
    for name in names:
        experiment = run_experiment(retriever, cases, EXPERIMENTS[name], context)
        report["experiments"][name] = experiment
        overall = experiment["overall"]
        print(name, json.dumps(overall), flush=True)
        if not controlled:
            for label, metrics in experiment["categories"].items():
                print(label, json.dumps(metrics))
            for row in experiment["cases"]:
                for miss in row["missed"]:
                    print(f"MISS {row['id']} ({row['category']}): {miss}")
    if controlled:
        args.report_dir.mkdir(parents=True, exist_ok=True)
        path = args.report_dir / f"retrieval-{uuid4().hex}.json"
        with path.open("x", encoding="utf-8") as output:
            json.dump(report, output, indent=2)
        print(path)
        return 0
    return int(report["experiments"]["baseline"]["overall"]["macro_recall_at_5"] < TARGET_RECALL)


if __name__ == "__main__":
    raise SystemExit(main())

"""Run the refund evaluation harness from the repository root."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from domain.refunds.golden import Category  # noqa: E402
from evaluation.agents.null import NullAgent  # noqa: E402
from evaluation.agents.oracle import OracleAgent  # noqa: E402
from evaluation.runner import run_evaluation, select_cases, write_reports  # noqa: E402


def main() -> int:
    """Parse CLI options and return the evaluation exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", required=True, choices=["oracle", "null", "real"])
    parser.add_argument("--cases", help="Comma-separated golden case IDs")
    parser.add_argument("--category", choices=[category.value for category in Category])
    parser.add_argument("--max-llm-calls", type=int)
    args = parser.parse_args()
    if args.agent == "real":
        parser.error("The real agent is not available yet.")
    if args.max_llm_calls is not None and args.max_llm_calls < 0:
        parser.error("--max-llm-calls must be non-negative.")
    try:
        cases = select_cases(
            [part.strip() for part in args.cases.split(",")] if args.cases is not None else None,
            Category(args.category) if args.category else None,
        )
    except ValueError as error:
        parser.error(str(error))
    agent = OracleAgent() if args.agent == "oracle" else NullAgent()
    scores, budget_exceeded = run_evaluation(agent, cases, args.max_llm_calls)
    summary, path, passed = write_reports(scores, args.agent, ROOT / "results", budget_exceeded)
    print(summary, end="")
    print(f"Results written to {path}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())

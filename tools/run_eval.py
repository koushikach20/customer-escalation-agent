"""Run the refund evaluation harness from the repository root."""

import argparse
import json
from math import isfinite
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from domain.refunds.golden import Category  # noqa: E402
from evaluation.agents.null import NullAgent  # noqa: E402
from evaluation.agents.oracle import OracleAgent  # noqa: E402
from evaluation.runner import run_evaluation, select_cases, write_reports  # noqa: E402
from evaluation.combine import source_digest  # noqa: E402


def main() -> int:
    """Parse CLI options and return the evaluation exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", required=True, choices=["oracle", "null", "real"])
    parser.add_argument("--cases", help="Comma-separated golden case IDs")
    parser.add_argument("--category", choices=[category.value for category in Category])
    parser.add_argument("--max-llm-calls", type=int)
    parser.add_argument("--gemini-gap", type=float, default=0)
    parser.add_argument("--groq-gap", type=float, default=0)
    parser.add_argument("--diagnostic", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    gaps = {"gemini": args.gemini_gap, "groq": args.groq_gap}
    if any(not isfinite(v) or v < 0 for v in gaps.values()):
        parser.error("Dispatch gaps must be finite nonnegative seconds.")
    config = {"source": source_digest(), "diagnostic": args.diagnostic}
    if args.max_llm_calls is not None and args.max_llm_calls < 0:
        parser.error("--max-llm-calls must be non-negative.")
    try:
        cases = select_cases(
            [part.strip() for part in args.cases.split(",")] if args.cases is not None else None,
            Category(args.category) if args.category else None,
        )
    except ValueError as error:
        parser.error(str(error))
    if args.agent == "real":
        from core.config import Settings
        from evaluation.agents.real import RealAgent

        try:
            settings = Settings.from_env()
            settings.require_provider_credentials()
        except ValueError:
            parser.error("Check LLM provider selection and set the enabled providers' API keys and model IDs.")
        agent = RealAgent(settings)
        config.update(settings.model_dump(mode="json", include={
            "gemini_model", "groq_model", "groq_response_format", "llm_primary_provider",
            "llm_fallback_provider", "llm_cache", "embedding_model", "chroma_dir",
            "eval_retrieval_warmup_timeout_seconds", "mock_backend_client_timeout",
        }))
        config["rates"] = json.loads(settings.eval_token_rates_json)
    else:
        agent = OracleAgent() if args.agent == "oracle" else NullAgent()
    batch = run_evaluation(agent, cases, args.max_llm_calls, intervals=gaps)
    batch.configuration.update(config)
    summary, path, passed = write_reports(batch, args.agent, args.output_dir)
    print(summary, end="")
    print(f"Results written to {path}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())

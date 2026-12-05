"""Print a deterministic, network-free P6 graph trace for the S9 demo."""

import argparse
import asyncio
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

# Support both python tools/run_graph.py and python -m tools.run_graph.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.graph import GraphDeps, build_graph  # noqa: E402
from core.contracts import Contract, ToolErrorCode  # noqa: E402
from core.llm.fake import FakeLLM  # noqa: E402
from core.llm.router import FallbackLLM  # noqa: E402
from core.tools.executor import ToolFailure  # noqa: E402
from domain.refunds.contracts import (  # noqa: E402
    ParsedIntent, PolicyHit, ReasonCode, RequestType, ResolveRequest, SearchPolicyOut,
)
from domain.refunds.golden import load_golden  # noqa: E402
from domain.refunds.mock_backend import repository, seed  # noqa: E402
from domain.refunds.retrieval import policy_chunks  # noqa: E402
from domain.refunds.risk_policy import hard_escalation_reasons  # noqa: E402


async def run_case(case_id: str) -> int:
    """Run the scripted parser with seeded reads and a simulated ticket receipt."""
    case = next(case for case in load_golden() if case.id == case_id)
    intent = ParsedIntent(request_type=RequestType.REFUND, order_id=case.order_id,
                          reason_code=ReasonCode.DAMAGED, confidence=0.99)
    citation = next(
        chunk for chunk in policy_chunks()
        if chunk.metadata["doc_id"] == "fraud-and-abuse-guidelines"
        and chunk.metadata["section"] == "1.1"
    )
    hit = PolicyHit(doc_id=citation.metadata["doc_id"], section=citation.metadata["section"],
                    version=citation.metadata["version"], text=citation.text,
                    chunk_id=citation.id, score=1)

    with TemporaryDirectory() as directory:
        path = str(Path(directory) / "demo.db")
        seed.build(path)

        def read(operation: Callable[..., Contract | None], **kwargs: Any) -> dict[str, Any]:
            with closing(repository.connect(path)) as connection:
                result = operation(connection, **kwargs)
            if result is None:
                raise ToolFailure(ToolErrorCode.NOT_FOUND, "Seeded record not found")
            return result.model_dump(mode="json")

        deps = GraphDeps(
            llm=FallbackLLM(FakeLLM([intent]), FakeLLM([])),
            toolbox={
                "get_order": lambda **args: read(repository.get_order, **args),
                "get_shipment": lambda **args: read(repository.get_shipment, **args),
                "get_payments": lambda **args: read(repository.get_payments, **args),
                "get_refund_history": lambda **args: read(repository.get_refund_history, **args),
                "create_escalation_ticket": lambda **args: {
                    "ticket_id": f"demo-{args['request_id']}", "status": "open",
                },
            },
            retriever=lambda query, top_k: SearchPolicyOut(hits=[hit]),
            hard_escalation_reasons=hard_escalation_reasons,
            now=lambda: seed.REF,
        )
        state = await build_graph(deps).ainvoke({"request": ResolveRequest(
            request_id=case.id, text=case.request_text,
        )})

    print(f"{case_id} trace (scripted parser, seeded reads, simulated ticket)")
    for event in state["audit_events"]:
        print(event.model_dump_json())
    print(state["resolution"].model_dump_json(indent=2))
    return int(state["resolution"].escalation_reasons != case.expected.escalation_reasons)


def main() -> int:
    """Run the selected P6 demo."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, choices=["S9"])
    return asyncio.run(run_case(parser.parse_args().case))


if __name__ == "__main__":
    raise SystemExit(main())

"""Fetch seeded order 4821 from the running mock backend."""

import asyncio

from core.config import Settings
from core.tools.executor import ToolExecutor
from domain.refunds.contracts import TOOL_SPECS
from domain.refunds.tools.registry import build_toolbox


async def main() -> int:
    """Print the structured order result and return an appropriate exit code."""
    toolbox = build_toolbox(Settings.from_env())
    name = "get_order"
    result = await ToolExecutor().run(TOOL_SPECS[name], toolbox[name], {"order_id": "4821"})
    print(result.model_dump_json(indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

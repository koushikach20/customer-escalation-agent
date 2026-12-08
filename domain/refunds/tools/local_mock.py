"""Bind the real tool adapters to an isolated mock backend for evaluation."""

from pathlib import Path
from secrets import token_urlsafe

import httpx
from pydantic import SecretStr

from core.config import Settings
from core.tools.executor import ToolCallable
from domain.refunds.golden import Fault
from domain.refunds.mock_backend.api import create_app
from domain.refunds.tools.registry import build_toolbox

_FAULT_ROUTES = {
    "get_order": "orders",
    "get_shipment": "shipments",
    "get_payments": "payments",
    "get_refund_history": "refund_history",
    "create_escalation_ticket": "tickets",
}


async def build_local_toolbox(
    settings: Settings, db_path: Path, fault: Fault | None = None,
) -> dict[str, ToolCallable]:
    """Use a seeded database and configure a case's fault through the mock admin API."""
    key = token_urlsafe(32)
    local = settings.model_copy(update={
        "mock_backend_api_key": SecretStr(key),
        "mock_backend_faults": "[]",
    })
    transport = httpx.ASGITransport(app=create_app(db_path, local))
    if fault and fault.target != "llm_primary":
        async with httpx.AsyncClient(
            base_url=local.mock_backend_url, transport=transport, trust_env=False,
            headers={"X-API-Key": key},
        ) as client:
            response = await client.post("/admin/faults", json={
                "target": _FAULT_ROUTES[fault.target], "mode": fault.mode,
            })
            response.raise_for_status()
    return {name: tool for name, tool in build_toolbox(local, transport=transport).items()
            if name in _FAULT_ROUTES or name == "search_policy"}

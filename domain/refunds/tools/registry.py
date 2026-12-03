"""Bind refund tool names to their implementations."""

from functools import cache, partial
from typing import Any

import httpx

from core.config import Settings
from core.retrieval import Embedder
from core.tools.executor import ToolCallable
from domain.refunds.retrieval import load_retriever, search_policy
from domain.refunds.tools.backend_tools import BackendTools


def build_toolbox(
    settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None,
    embedder: Embedder | None = None,
) -> dict[str, ToolCallable]:
    """Build adapters for use through ToolExecutor."""
    call = BackendTools(settings, transport).call
    get_retriever = cache(partial(load_retriever, settings, embedder))

    def policy_tool(query: str, top_k: int = 5) -> dict[str, Any]:
        return search_policy(get_retriever(), query, top_k).model_dump(mode="json")

    return {
        "search_policy": policy_tool,
        "get_order": partial(call, "get_order", "GET", "/orders/{id}", "order_id"),
        "get_shipment": partial(call, "get_shipment", "GET", "/shipments/{id}", "order_id"),
        "get_payments": partial(call, "get_payments", "GET", "/payments"),
        "get_refund_history": partial(
            call, "get_refund_history", "GET", "/customers/{id}/refunds", "customer_id",
        ),
        "issue_refund": partial(call, "issue_refund", "POST", "/refunds"),
        "send_customer_email": partial(call, "send_customer_email", "POST", "/emails"),
        "create_escalation_ticket": partial(call, "create_escalation_ticket", "POST", "/tickets"),
    }

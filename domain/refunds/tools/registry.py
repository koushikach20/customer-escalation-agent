"""Bind refund tool names to their implementations."""

from functools import partial

import httpx

from core.config import Settings
from core.tools.executor import ToolCallable
from domain.refunds.tools.backend_tools import BackendTools


def search_policy(query: str, top_k: int = 5) -> dict:
    """Reserve the policy search interface for P4."""
    raise NotImplementedError("Policy search is scheduled for P4")


def build_toolbox(
    settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, ToolCallable]:
    """Build adapters for use through ToolExecutor."""
    call = BackendTools(settings, transport).call
    return {
        "search_policy": search_policy,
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

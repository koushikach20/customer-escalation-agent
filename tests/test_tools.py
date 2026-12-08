"""Exercise tool execution against the real mock API in process."""

import asyncio
from pathlib import Path
from typing import Any, Protocol

import httpx
import pytest

from core.config import Settings
from core.contracts import ToolResult
from core.tools.authorization import WriteAuthorization
from core.tools.executor import ToolExecutor, ToolFailure
from domain.refunds.contracts import TOOL_IO, TOOL_SPECS
from domain.refunds.mock_backend.api import create_app
from domain.refunds.mock_backend.seed import build
from domain.refunds.tools.backend_tools import BackendTools
from domain.refunds.tools.registry import build_toolbox

REFUND = {
    "order_id": "4821", "amount": 100, "reason_code": "damaged",
    "idempotency_key": "test-refund",
}


class RecordingTransport(httpx.ASGITransport):
    """Record attempts and optionally lose the first committed refund response."""

    requests: list[httpx.Request]
    lose_refund_response = False
    refund_id: str | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Route to the ASGI app and record the attempt before fault injection."""
        self.requests.append(request)
        response = await super().handle_async_request(request)
        if request.url.path == "/refunds" and self.lose_refund_response:
            self.lose_refund_response = False
            assert response.status_code == 200
            await response.aread()
            self.refund_id = response.json()["refund_id"]
            await response.aclose()
            raise httpx.ReadTimeout("Lost response after commit")
        return response


class BackendFactory(Protocol):
    """Build settings and an in-process transport with optional mock faults."""

    def __call__(self, faults: str = "[]") -> tuple[Settings, RecordingTransport]:
        """Build a backend transport with the given fault configuration."""
        ...


@pytest.fixture
def backend(tmp_path: Path) -> BackendFactory:
    """Build isolated databases and recording transports for each test."""
    db_path = tmp_path / "mock.db"
    build(db_path)

    def setup(faults: str = "[]") -> tuple[Settings, RecordingTransport]:
        settings = Settings(
            mock_backend_api_key="test-mock-key",
            mock_backend_client_timeout=0.05,
            mock_backend_faults=faults,
        )
        transport = RecordingTransport(app=create_app(db_path, settings))
        transport.requests = []
        return settings, transport

    return setup


async def run_tool(
    backend: tuple[Settings, RecordingTransport],
    name: str,
    arguments: dict[str, Any],
    *,
    approved: bool = False,
    timeout: float = 2,
) -> ToolResult:
    """Execute a registered tool against the in-process backend."""
    settings, transport = backend
    toolbox = build_toolbox(settings, transport=transport)
    spec = TOOL_SPECS[name].model_copy(update={"timeout_s": timeout})
    authorization = WriteAuthorization.bind(name, arguments, human=spec.requires_approval) if approved else None
    return await ToolExecutor().run(spec, toolbox[name], arguments, approved=approved, authorization=authorization)


@pytest.mark.parametrize("name, arguments, field, expected", [
    ("get_order", {"order_id": "4821"}, "order_id", "4821"),
    ("get_shipment", {"order_id": "4821"}, "order_id", "4821"),
    ("get_payments", {"order_id": "3310"}, "payments", 2),
    ("get_refund_history", {"customer_id": "C012"}, "refunds", 3),
    ("issue_refund", REFUND, "status", "succeeded"),
    ("send_customer_email", {
        "customer_id": "C001", "subject": "Refund", "body": "Refund issued",
        "idempotency_key": "test-email",
    }, "status", "queued"),
    ("create_escalation_ticket", {
        "request_id": "req-1", "summary": "Review", "reasons": ["legal_threat"],
        "idempotency_key": "test-ticket",
    }, "status", "open"),
])
def test_backend_tools(
    backend: BackendFactory, name: str, arguments: dict[str, Any], field: str, expected: str | int,
) -> None:
    """Check the validated output of each backend adapter."""
    result = asyncio.run(run_tool(backend(), name, arguments, approved=True))
    assert result.ok, result.error
    assert result.latency_ms is not None and result.latency_ms > 0
    output = TOOL_IO[name][1].model_validate(result.data)
    value = getattr(output, field)
    assert (len(value) if isinstance(value, list) else value) == expected


@pytest.mark.parametrize("mode, order_id, timeout, code, attempts", [
    ("off", "missing", 2, "not_found", 1),
    ("timeout", "4821", 0.05, "timeout", 3),
    ("unavailable", "4821", 2, "unavailable", 3),
    ("error500", "4821", 2, "internal", 3),
])
def test_faults(
    backend: BackendFactory, mode: str, order_id: str, timeout: float, code: str, attempts: int,
) -> None:
    """Check each failure code and the number of backend attempts."""
    configured = backend(f'[{{"target":"orders","mode":"{mode}"}}]')
    result = asyncio.run(run_tool(configured, "get_order", {"order_id": order_id}, timeout=timeout))
    assert not result.ok
    assert result.error.code == code
    assert len(configured[1].requests) == attempts


def test_retried_refund_after_commit(backend: BackendFactory) -> None:
    """Verify a retry after a lost response replays the committed refund."""
    configured = backend()
    transport = configured[1]
    transport.lose_refund_response = True

    async def exercise() -> None:
        result = await run_tool(configured, "issue_refund", REFUND, approved=True)
        assert result.ok, result.error
        assert result.data["refund_id"] == transport.refund_id
        assert [req.headers["Idempotency-Key"] for req in transport.requests] == ["test-refund"] * 2
        history = await run_tool(configured, "get_refund_history", {"customer_id": "C001"})
        assert history.ok, history.error
        assert [item["refund_id"] for item in history.data["refunds"]] == [transport.refund_id]

    asyncio.run(exercise())


@pytest.mark.parametrize("approved, key", [(False, "test-refund"), (True, "")])
def test_rejected_write_never_reaches_backend(
    backend: BackendFactory, approved: bool, key: str,
) -> None:
    """Reject writes without approval or a key before making a request."""
    configured = backend()
    result = asyncio.run(run_tool(
        configured, "issue_refund", {**REFUND, "idempotency_key": key}, approved=approved,
    ))
    assert not result.ok
    assert result.error.code == "invalid_input"
    assert not configured[1].requests


@pytest.mark.parametrize("name, arguments", [
    ("issue_refund", REFUND),
    ("send_customer_email", {
        "customer_id": "C001", "subject": "Refund", "body": "Refund issued",
        "idempotency_key": "test-email",
    }),
    ("create_escalation_ticket", {
        "request_id": "req-1", "summary": "Review", "reasons": ["legal_threat"],
        "idempotency_key": "test-ticket",
    }),
])
def test_direct_write_requires_approval(
    backend: BackendFactory, name: str, arguments: dict[str, Any],
) -> None:
    """Require explicit approval even when calling a toolbox adapter directly."""
    settings, transport = backend()
    write = build_toolbox(settings, transport=transport)[name]

    async def exercise() -> None:
        with pytest.raises(ToolFailure, match="Write requires approval"):
            await write(**arguments)
        assert not transport.requests

        with pytest.raises(ToolFailure, match="Write requires approval"):
            await write(**arguments, approved=True)
        assert not transport.requests

    asyncio.run(exercise())


def test_lowercase_post_requires_approval(backend: BackendFactory) -> None:
    """Reject an unapproved lowercase POST before sending any request."""
    settings, transport = backend()
    adapter = BackendTools(settings, transport)
    with pytest.raises(ToolFailure, match="Write requires approval"):
        asyncio.run(adapter.call("issue_refund", "post", "/refunds", **REFUND))
    assert not transport.requests


def test_policy_requires_prebuilt_index(tmp_path: Path) -> None:
    """Register policy search without creating an index on a read."""
    index = tmp_path / "index"
    toolbox = build_toolbox(Settings(chroma_dir=index))
    assert set(toolbox) == set(TOOL_SPECS)
    with pytest.raises(FileNotFoundError):
        toolbox["search_policy"](query="refund")
    assert not index.exists()

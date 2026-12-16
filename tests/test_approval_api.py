"""Exercise the persistent approval API using FakeLLM and the in-process backend."""

import asyncio
import json
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from time import monotonic, sleep
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from agent.nodes import GraphDeps
from core.audit import AuditStore, AuditUnavailable
from core.config import Settings
from core.contracts import ToolErrorCode
from core.llm import gemini, groq_client
from core.llm.errors import LLMUnavailable
from core.llm.fake import FakeLLM
from core.tools.authorization import WriteAuthorization
from core.tools.executor import ToolExecutor, ToolFailure
from domain.refunds.contracts import TOOL_SPECS, ReasonCode, SearchPolicyOut
from domain.refunds.mock_backend import seed
from domain.refunds.mock_backend.api import create_app as create_backend
from domain.refunds.risk_policy import hard_escalation_reasons
from domain.refunds.tools.registry import build_toolbox
from service import main, storage
from service.main import create_app
from tests.test_p7 import DRAFT, FAIL, HIT, INTENT, NOW, PASS


class Scenario:
    """Provide isolated dependencies and inspect actual write effects."""

    def __init__(self, tmp_path: Path) -> None:
        from pydantic import SecretStr

        self.settings = Settings(checkpoint_db=tmp_path / "checkpoints.db", audit_db=tmp_path / "audit.db",
                                 mock_backend_db=tmp_path / "backend.db", mock_backend_api_key=SecretStr("fake"))
        seed.build(self.settings.mock_backend_db)
        transport = httpx.ASGITransport(app=create_backend(self.settings.mock_backend_db, self.settings))
        self.tools = build_toolbox(self.settings, transport=transport)
        self.now = NOW
        self.deps = GraphDeps(
            FakeLLM([INTENT, DRAFT, PASS]), self.tools, lambda q, k: SearchPolicyOut(hits=[HIT]),
            hard_escalation_reasons, now=lambda: self.now, judge=FakeLLM([PASS, PASS]),
        )

    def client(self, **kwargs: Any) -> TestClient:
        """Recreate the service over the same persistent databases."""
        return TestClient(create_app(self.settings, deps=self.deps), **kwargs)

    def writes(self) -> tuple[int, int, int]:
        """Count refund effects for S1, emails and tickets."""
        with closing(sqlite3.connect(self.settings.mock_backend_db)) as db:
            return (
                db.execute("SELECT count(*) FROM refunds WHERE order_id='4821'").fetchone()[0],
                db.execute("SELECT count(*) FROM emails").fetchone()[0],
                db.execute("SELECT count(*) FROM tickets").fetchone()[0],
            )


@pytest.fixture
def scenario(tmp_path: Path) -> Scenario:
    return Scenario(tmp_path)


def submit(client: TestClient, *, pending: bool = True) -> dict[str, Any]:
    """Submit the planted damage case."""
    result = client.post("/resolve", json={"request_id": "S1", "text": "Order #4821 arrived damaged."})
    assert result.status_code == 200, result.text
    assert (result.json()["status"] == "pending_approval") is pending
    return result.json()


def decide(client: TestClient, decision: str = "approve", *, role: str = "manager",
           request_id: str = "S1", **fields: Any) -> httpx.Response:
    """Submit a decision through the demo role boundary."""
    approval_id = f"appr_{request_id}"
    return client.post(f"/approvals/{approval_id}/decision", headers={"X-Role": role}, json={
        "approval_id": approval_id, "approver": "reviewer", "decision": decision, **fields,
    })


def trace(client: TestClient) -> list[dict[str, Any]]:
    """Fetch the durable event stream for S1."""
    result = client.get("/requests/S1/trace")
    assert result.status_code == 200
    return result.json()


def test_verified_messages_match_approved_dispatch(scenario: Scenario) -> None:
    """Discard invented model claims before judging and preserve the bound payload."""
    draft = json.loads(DRAFT)
    draft["customer_message_draft"] = "Already initiated and paid."
    draft["proposed_actions"][1]["args"].update(
        subject="Refund issued", body="Pending approval. Original payment method in 5 days.",
    )
    scenario.deps = replace(scenario.deps, llm=FakeLLM([INTENT, json.dumps(draft)]))
    with scenario.client() as client:
        resolution = submit(client)["resolution"]
        judged = json.loads(scenario.deps.judge.calls[0][1])["resolution"]
        preview = resolution["customer_message_draft"]
        assert preview == judged["customer_message_draft"]
        assert "2,499" in preview and "approval" in preview
        email = resolution["proposed_actions"][1]["args"]
        assert judged["proposed_actions"][1]["args"] == {
            key: value for key, value in email.items() if key != "idempotency_key"
        }
        copy = (preview + email["subject"] + email["body"]).lower()
        assert all(term not in copy for term in (
            "initiated", "issued", "processed", "completed", "paid", "days", "payment method",
        ))
        assert "approval" not in email["body"].lower()
        assert scenario.writes() == (0, 0, 0)
        assert decide(client).status_code == 200
        with closing(sqlite3.connect(scenario.settings.mock_backend_db)) as db:
            assert db.execute("SELECT subject, body FROM emails").fetchall() == [
                (email["subject"], email["body"])
            ]
        receipts = [e["payload"]["receipt"] for e in trace(client) if e["type"] == "action_executed"]
        assert [r["status"] for r in receipts] == ["succeeded", "queued"]


def test_pause_recreate_approve_and_replay(scenario: Scenario) -> None:
    with scenario.client() as client:
        pending = submit(client)
        assert pending["approval"]["required_role"] == "manager"
        assert scenario.writes() == (0, 0, 0)
        assert client.get("/approvals?status=pending").json() == [pending["approval"]]
        events = trace(client)
    with scenario.client() as client:
        assert client.get("/requests/S1").json() == pending
        assert trace(client) == events
        assert decide(client, role="support_agent").status_code == 403
        assert scenario.writes() == (0, 0, 0)
        approved = decide(client)
        assert approved.status_code == 200, approved.text
        assert approved.json()["approval"]["status"] == "approved"
        assert approved.json()["status"] == "completed"
        assert scenario.writes() == (1, 1, 0)
        events = trace(client)
        assert [e["actor"] for e in events if e["type"] == "action_executed"] == [
            "tool:issue_refund", "tool:send_customer_email",
        ]
        assert decide(client).json() == approved.json()
        assert decide(client, "reject").status_code == 409
        assert client.get("/approvals").json() == []
        assert trace(client) == events
    with scenario.client() as client:
        assert decide(client).json() == approved.json()
        assert trace(client) == events
        assert scenario.writes() == (1, 1, 0)


@pytest.mark.parametrize("second", ["approve", "reject"])
def test_concurrent_service_instances(scenario: Scenario, second: str) -> None:
    with scenario.client() as left, scenario.client() as right:
        submit(left)
        with ThreadPoolExecutor(max_workers=2) as pool:
            approve = pool.submit(decide, left)
            other = pool.submit(decide, right, second)
            statuses = sorted([approve.result().status_code, other.result().status_code])
        if second == "approve":
            assert statuses == [200, 200]
            assert scenario.writes() == (1, 1, 0)
        else:
            assert statuses == [200, 409]
            assert scenario.writes() in {(1, 1, 0), (0, 0, 0)}


def test_rejection_is_terminal(scenario: Scenario) -> None:
    with scenario.client() as client:
        submit(client)
        rejected = decide(client, "reject", comment="Insufficient documentation")
        assert rejected.json()["approval"]["status"] == "rejected"
        assert rejected.json()["resolution"]["proposed_actions"] == []
        assert decide(client).status_code == 409
        assert scenario.writes() == (0, 0, 0)
        assert any(e["payload"].get("comment_provided") is True for e in trace(client))


def test_edit_is_verified_and_bound(scenario: Scenario) -> None:
    item_rule = HIT.model_copy(update={
        "doc_id": "refund-amount-calculation", "section": "1.1", "version": "1",
        "chunk_id": "refund-amount-calculation:1.1",
        "text": "The refund amount is the price paid for the affected items after discounts.",
    })
    order = scenario.tools["get_order"]

    async def with_item_evidence(**args: Any) -> dict[str, Any]:
        return {**await order(**args), "items": [
            {"sku": "damaged", "name": "Damaged item", "category": "home", "quantity": 1, "unit_price": 1500},
            {"sku": "intact", "name": "Intact item", "category": "home", "quantity": 1, "unit_price": 999},
        ]}

    draft = json.loads(DRAFT)
    draft["policy_citations"].append(item_rule.citation().model_dump())
    scenario.tools["get_order"] = with_item_evidence
    scenario.deps = replace(
        scenario.deps, llm=FakeLLM([INTENT, json.dumps(draft)]),
        retriever=lambda q, k: SearchPolicyOut(hits=[HIT, item_rule]),
    )
    with scenario.client() as client:
        submit(client)
        edited = decide(client, "edit", edited_args={"amount": 1500, "customer_message": "Refund of INR 1500."})
        assert edited.status_code == 200, edited.text
        body = edited.json()
        assert body["approval"]["status"] == "edited"
        assert body["approval"]["required_role"] == "support_agent"
        assert body["resolution"]["amount"] == 1500
        reviewed = json.loads(scenario.deps.judge.calls[-1][1])["resolution"]
        assert "1,500" in reviewed["customer_message_draft"]
        assert reviewed["proposed_actions"][1]["args"]["body"] == "Refund of INR 1500."
        assert body["resolution"]["proposed_actions"][0]["args"]["amount"] == 1500
        with closing(sqlite3.connect(scenario.settings.mock_backend_db)) as db:
            assert db.execute("SELECT body FROM emails").fetchone() == ("Refund of INR 1500.",)
            assert db.execute("SELECT amount FROM refunds WHERE order_id='4821'").fetchone() == (1500,)
        assert len(scenario.deps.judge.calls) == 2
        assert any(e["payload"].get("content_source") == "human" for e in trace(client))


@pytest.mark.parametrize("fields", [
    {"amount": 2500}, {"amount": -1}, {"amount": 0}, {"amount": True}, {"amount": 1.001}, {"order_id": "3310"},
    {"customer_message": ""}, {"customer_message": "x" * 4001},
])
def test_invalid_edits_do_not_execute(scenario: Scenario, fields: dict[str, Any]) -> None:
    with scenario.client() as client:
        submit(client)
        assert decide(client, "edit", edited_args=fields).status_code == 422
        assert client.get("/requests/S1").json()["status"] == "pending_approval"
        assert scenario.writes() == (0, 0, 0)


def test_judge_rejects_human_edit(scenario: Scenario) -> None:
    scenario.deps = replace(scenario.deps, judge=FakeLLM([PASS, FAIL]))
    with scenario.client() as client:
        submit(client)
        assert decide(client, "edit", edited_args={"customer_message": "Unsupported claim"}).status_code == 422
        assert scenario.writes() == (0, 0, 0)


@pytest.mark.parametrize("role", ["manager", "support_agent"])
def test_support_level_approval_hierarchy(scenario: Scenario, role: str) -> None:
    hit = HIT.model_copy(update={
        "doc_id": "duplicate-charge-policy", "section": "1.1", "version": "1",
        "chunk_id": "duplicate-charge-policy:1.1", "text": "Verified duplicate charges are refundable.",
    })
    draft = json.loads(DRAFT)
    draft.update(amount=1799, reasoning="Two captured payments of INR 1799 occurred within 24 hours.",
                 policy_citations=[hit.citation().model_dump()])
    draft["proposed_actions"][0]["args"].update(order_id="3310", amount=1799, reason_code="duplicate_charge")
    draft["proposed_actions"][1]["args"].update(customer_id="C004")
    intent = INTENT.model_copy(update={"order_id": "3310", "reason_code": ReasonCode.DUPLICATE_CHARGE})
    order, payments = scenario.tools["get_order"], scenario.tools["get_payments"]

    async def larger_order(**args: Any) -> dict[str, Any]:
        return {**await order(**args), "total_amount": 3000}

    async def two_duplicate_pairs(**args: Any) -> dict[str, Any]:
        original = (await payments(**args))["payments"]
        extra = [
            {**payment, "payment_id": f"additional-{index}", "amount": 2499}
            for index, payment in enumerate(original)
        ]
        return {"payments": [*original, *extra]}

    scenario.tools.update(get_order=larger_order, get_payments=two_duplicate_pairs)
    scenario.deps = replace(
        scenario.deps, llm=FakeLLM([intent, json.dumps(draft)]),
        retriever=lambda q, k: SearchPolicyOut(hits=[hit]),
    )
    with scenario.client() as client:
        result = client.post("/resolve", json={
            "request_id": "S4", "text": "Customer was charged twice for order #3310.",
        })
        assert result.status_code == 200, result.text
        assert result.json()["approval"]["required_role"] == "support_agent"
        assert decide(client, "edit", role="support_agent", request_id="S4",
                      edited_args={"amount": 2200}).status_code == 403
        for amount, detail in [(2499, "new verified resolution"), (1000, "does not support this reduction")]:
            denied = decide(client, "edit", request_id="S4", edited_args={"amount": amount})
            assert denied.status_code == 422
            assert detail in denied.json()["detail"]
            assert scenario.writes() == (0, 0, 0)
        approved = decide(client, role=role, request_id="S4")
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "completed"
        with closing(sqlite3.connect(scenario.settings.mock_backend_db)) as db:
            assert db.execute("SELECT amount FROM refunds WHERE order_id='3310'").fetchone() == (1799,)
        assert scenario.writes() == (0, 1, 0)


def test_expiry_escalates_once(scenario: Scenario) -> None:
    with scenario.client() as client:
        submit(client)
        scenario.now += timedelta(hours=24)
        assert decide(client).status_code == 410
        status = client.get("/requests/S1").json()
        assert status["approval"]["status"] == "expired"
        assert status["status"] == "escalated"
        assert scenario.writes() == (0, 0, 1)
        events = trace(client)
        assert any(e["payload"].get("outcome") == "expired" for e in events)
    with scenario.client() as client:
        assert decide(client, "edit", edited_args={"amount": 100}).status_code == 410
        assert client.get("/approvals").json() == []
        assert trace(client) == events
        assert scenario.writes() == (0, 0, 1)


def test_unverified_draft_cannot_create_approval(scenario: Scenario) -> None:
    scenario.deps = replace(scenario.deps, llm=FakeLLM([INTENT, DRAFT, DRAFT]), judge=FakeLLM([FAIL, FAIL]))
    with scenario.client() as client:
        submission = submit(client, pending=False)
        assert submission["approval"] is None
        assert decide(client).status_code == 404
        assert scenario.writes() == (0, 0, 1)


def test_forged_boolean_or_ticket_scope_cannot_authorize_customer_writes(scenario: Scenario) -> None:
    executor = ToolExecutor()
    ticket = WriteAuthorization.bind("create_escalation_ticket", {"idempotency_key": "ticket-test"}, human=False)
    async def exercise() -> None:
        for name in ("issue_refund", "send_customer_email"):
            for authorization in (None, ticket):
                result = await executor.run(
                    TOOL_SPECS[name], scenario.tools[name], {"idempotency_key": "forged-approval"},
                    approved=True, authorization=authorization,
                )
                assert result.error.code == ToolErrorCode.INVALID_INPUT
        refund = {"order_id": "4821", "amount": 100, "reason_code": "damaged", "idempotency_key": "bound-key"}
        approval = WriteAuthorization.bind("issue_refund", refund, human=True)
        result = await executor.run(
            TOOL_SPECS["issue_refund"], scenario.tools["issue_refund"], {**refund, "amount": 1000},
            approved=True, authorization=approval,
        )
        assert result.error.code == ToolErrorCode.INVALID_INPUT

    asyncio.run(exercise())
    assert scenario.writes() == (0, 0, 0)


def test_write_retry_and_partial_failure(scenario: Scenario) -> None:
    keys = []
    refund = scenario.tools["issue_refund"]

    async def lose_first_response(**args: Any) -> dict[str, Any]:
        keys.append(args["idempotency_key"])
        result = await refund(**args)
        if len(keys) == 1:
            raise ToolFailure(ToolErrorCode.TIMEOUT, "Lost response")
        return result

    async def fail_email(**args: Any) -> dict[str, Any]:
        raise ToolFailure(ToolErrorCode.CONFLICT, "Email unavailable")

    scenario.tools.update(issue_refund=lose_first_response, send_customer_email=fail_email)
    with scenario.client() as client:
        submit(client)
        assert decide(client).json()["status"] == "escalated"
        assert len(keys) == 2 and keys[0] == keys[1]
        assert scenario.writes() == (1, 0, 1)
        events = trace(client)
        assert any(e["type"] == "tool_failed" and e["payload"]["code"] == "conflict" for e in events)
        assert sum(e["actor"] == "tool:issue_refund" and e["type"] == "action_executed" for e in events) == 1


def test_restart_after_backend_commit(scenario: Scenario, monkeypatch: pytest.MonkeyPatch) -> None:
    append = AuditStore.append

    def fail_before_receipt(store: AuditStore, events: list) -> None:
        if any(event.type == "action_executed" for event in events):
            raise AuditUnavailable("Simulated receipt audit outage")
        append(store, events)

    with scenario.client(raise_server_exceptions=False) as client:
        submit(client)
        with monkeypatch.context() as patch:
            patch.setattr(AuditStore, "append", fail_before_receipt)
            assert decide(client).status_code == 503
        assert scenario.writes() == (1, 0, 0)
    with scenario.client() as client:
        assert decide(client).json()["status"] == "completed"
        assert scenario.writes() == (1, 1, 0)
        assert sum(e["type"] == "action_executed" for e in trace(client)) == 2


def test_unknown_invalid_and_cross_request_ids(scenario: Scenario) -> None:
    with scenario.client() as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/requests/unknown").status_code == 404
        assert client.get("/requests/bad.id/trace").status_code == 422
        assert client.get("/approvals?status=bogus").status_code == 422
        assert decide(client, request_id="unknown").status_code == 404
        submit(client)
        request = {"approval_id": "appr_other", "decision": "approve", "approver": "reviewer"}
        assert client.post("/approvals/appr_S1/decision", json=request).status_code == 422
        request["approval_id"] = "appr_S1"
        assert client.post("/approvals/appr_S1/decision", json=request).status_code == 403
        assert client.post("/resolve", json={"request_id": "S1", "text": "Different request"}).status_code == 409
        assert scenario.writes() == (0, 0, 0)


def test_refund_failure_stops_dependent_email(scenario: Scenario) -> None:
    async def reject_refund(**args: Any) -> dict[str, Any]:
        raise ToolFailure(ToolErrorCode.INVALID_INPUT, "Refund rejected")

    scenario.tools["issue_refund"] = reject_refund
    with scenario.client() as client:
        submit(client)
        assert decide(client).json()["status"] == "escalated"
        assert scenario.writes() == (0, 0, 1)
        assert not any(e["actor"] == "tool:send_customer_email" for e in trace(client))


def test_default_lifespan_warms_and_closes_shared_worker(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch,
) -> None:
    initialized = []
    cleanup = []
    worker = main.PolicyWorker

    class RecordingWorker(worker):
        def close(self) -> tuple[float, bool]:
            cleanup.append(True)
            return super().close()

    def build(settings: Settings) -> Callable[[str, int], SearchPolicyOut]:
        initialized.append(settings)
        return lambda query, top_k: SearchPolicyOut(hits=[HIT])

    monkeypatch.setattr(gemini, "GeminiLLM", lambda *args, **kwargs: FakeLLM([]))
    monkeypatch.setattr(groq_client, "GroqLLM", lambda *args, **kwargs: FakeLLM([]))
    monkeypatch.setattr(main, "import_module", lambda name: None)
    monkeypatch.setattr(main, "build_policy_search", build)
    monkeypatch.setattr(main, "PolicyWorker", RecordingWorker)
    settings = Settings.model_validate({
        **scenario.settings.model_dump(),
        "gemini_api_key": "test-key", "gemini_model": "test-gemini",
        "groq_api_key": "test-key", "groq_model": "test-groq",
    })
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/health").status_code == 200
        assert initialized == [settings]
        assert not cleanup
    assert cleanup == [True]


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_nonfinite_edit(scenario: Scenario, literal: str) -> None:
    with scenario.client() as client:
        submit(client)
        payload = (
            '{"approval_id":"appr_S1","approver":"reviewer","decision":"edit",'
            '"edited_args":{"amount":' + literal + '}}'
        )
        result = client.post("/approvals/appr_S1/decision", content=payload,
                             headers={"X-Role": "manager", "Content-Type": "application/json"})
        assert result.status_code == 422
        assert scenario.writes() == (0, 0, 0)


def test_manager_cannot_increase_original_entitlement(scenario: Scenario) -> None:
    with scenario.client() as client:
        submit(client)
        with closing(sqlite3.connect(scenario.settings.mock_backend_db)) as db, db:
            db.execute("UPDATE orders SET total_amount=3000 WHERE order_id='4821'")
            db.execute("UPDATE payments SET amount=3000 WHERE order_id='4821'")
        result = decide(client, "edit", edited_args={"amount": 2600})
        assert result.status_code == 422
        assert "new verified resolution" in result.json()["detail"]
        assert scenario.writes() == (0, 0, 0)


def test_reduced_balance_blocks_an_otherwise_valid_edit(scenario: Scenario) -> None:
    with scenario.client() as client:
        submit(client)
        with closing(sqlite3.connect(scenario.settings.mock_backend_db)) as db, db:
            db.execute(
                "INSERT INTO refunds VALUES (?, ?, ?, ?, ?, ?)",
                ("earlier", "4821", "C001", 200, NOW.isoformat(), "earlier-refund"),
            )
        result = decide(client, "edit", edited_args={"customer_message": "Your refund qualifies."})
        assert result.status_code == 422
        assert client.get("/requests/S1").json()["status"] == "pending_approval"
        assert scenario.writes() == (1, 0, 0)


def test_unavailable_edit_verifier(scenario: Scenario) -> None:
    scenario.deps = replace(scenario.deps, judge=FakeLLM([PASS, LLMUnavailable()]))
    with scenario.client() as client:
        submit(client)
        result = decide(client, "edit", edited_args={"customer_message": "Your refund qualifies."})
        assert result.status_code == 503
        assert client.get("/requests/S1").json()["status"] == "pending_approval"
        assert scenario.writes() == (0, 0, 0)


def test_lock_wait_times_out_without_effects_then_retries(scenario: Scenario, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(storage, "LOCK_TIMEOUT_SECONDS", 0.12)
    lock_path = scenario.settings.checkpoint_db.with_name("checkpoints.db.lock.db")
    with scenario.client() as client:
        submit(client)
        with closing(sqlite3.connect(lock_path)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            started = monotonic()
            result = decide(client)
            elapsed = monotonic() - started
            assert 0.1 <= elapsed < 3
            assert result.status_code == 503
            assert result.headers["Retry-After"] == "1"
            assert storage.RequestStore(scenario.settings.checkpoint_db).decision("S1") is None
            assert scenario.writes() == (0, 0, 0)
        assert decide(client).status_code == 200
        assert scenario.writes() == (1, 1, 0)


def test_lock_acquired_after_temporary_contention(scenario: Scenario) -> None:
    lock_path = scenario.settings.checkpoint_db.with_name("checkpoints.db.lock.db")
    with scenario.client() as client, ThreadPoolExecutor(max_workers=1) as pool:
        submit(client)
        with closing(sqlite3.connect(lock_path)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            future = pool.submit(decide, client)
            sleep(0.15)
            assert not future.done()
            assert scenario.writes() == (0, 0, 0)
        assert future.result(timeout=10).status_code == 200
        assert scenario.writes() == (1, 1, 0)


def test_terminated_process_does_not_keep_sqlite_lock(scenario: Scenario, tmp_path: Path) -> None:
    lock_path = scenario.settings.checkpoint_db.with_name("checkpoints.db.lock.db")
    marker = tmp_path / "child-ready"
    script = (
        "import sqlite3, sys, time; from pathlib import Path; "
        "db = sqlite3.connect(sys.argv[1]); db.execute('BEGIN IMMEDIATE'); "
        "Path(sys.argv[2]).touch(); time.sleep(120)"
    )
    with scenario.client() as client:
        submit(client)
        with subprocess.Popen([sys.executable, "-c", script, str(lock_path), str(marker)]) as child:
            try:
                deadline = monotonic() + 30
                while not marker.exists():
                    assert child.poll() is None and monotonic() < deadline
                    sleep(0.05)
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=10)
        assert decide(client).status_code == 200
        assert scenario.writes() == (1, 1, 0)


def test_audit_failure_before_dispatch_blocks_writes(scenario: Scenario, monkeypatch: pytest.MonkeyPatch) -> None:
    append = AuditStore.append

    def fail_preparation(store: AuditStore, events: list) -> None:
        if any(event.payload.get("outcome") == "prepared" for event in events):
            raise AuditUnavailable("Simulated preparation outage")
        append(store, events)

    with scenario.client() as client:
        submit(client)
        with monkeypatch.context() as patch:
            patch.setattr(AuditStore, "append", fail_preparation)
            result = decide(client)
            assert result.status_code == 503
            assert result.json()["detail"] == "Simulated preparation outage"
            assert scenario.writes() == (0, 0, 0)
        assert decide(client).status_code == 200
        assert scenario.writes() == (1, 1, 0)


@pytest.mark.parametrize("elapsed", [0, 25])
def test_accepted_decision_recovers_before_resume(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch, elapsed: int,
) -> None:
    append = AuditStore.append

    def fail_snapshot(store: AuditStore, events: list) -> None:
        if storage.RequestStore(scenario.settings.checkpoint_db).decision("S1") is not None:
            raise AuditUnavailable("Simulated checkpoint audit outage before graph resume")
        append(store, events)

    with scenario.client() as client:
        submit(client)
        with monkeypatch.context() as patch:
            patch.setattr(AuditStore, "append", fail_snapshot)
            result = decide(client)
            assert result.status_code == 503
            assert "checkpoint audit outage" in result.json()["detail"]
        assert storage.RequestStore(scenario.settings.checkpoint_db).decision("S1") is not None
        assert scenario.writes() == (0, 0, 0)
    scenario.now += timedelta(hours=elapsed)
    with scenario.client() as client:
        assert decide(client).json()["status"] == "completed"
        assert scenario.writes() == (1, 1, 0)


def test_all_refund_responses_lost_requires_reconciliation(scenario: Scenario) -> None:
    refund = scenario.tools["issue_refund"]
    keys = []

    async def lose_response(**args: Any) -> dict[str, Any]:
        keys.append(args["idempotency_key"])
        await refund(**args)
        raise ToolFailure(ToolErrorCode.TIMEOUT, "Response lost")

    scenario.tools["issue_refund"] = lose_response
    with scenario.client() as client:
        submit(client)
        result = decide(client).json()
        assert result["status"] == "escalated"
        assert "may already have succeeded" in result["resolution"]["reasoning"]
        assert len(keys) == 2 and keys[0] == keys[1]
        events = trace(client)
        attempts = [event for event in events if event["payload"].get("outcome") == "prepared"
                    and event["actor"] == "tool:issue_refund"]
        assert len({event["event_id"] for event in attempts}) == 2
        assert len({event["payload"]["attempt_id"] for event in attempts}) == 2
        assert any(event["actor"] == "tool:issue_refund" and event["payload"].get("outcome") == "unknown"
                   for event in events)
        assert not any(event["actor"] == "tool:send_customer_email" for event in events)
    with scenario.client() as client:
        assert decide(client).json() == result
        assert trace(client) == events
    assert len(keys) == 2
    assert scenario.writes() == (1, 0, 1)
    with closing(sqlite3.connect(scenario.settings.mock_backend_db)) as db:
        summary = db.execute("SELECT summary FROM tickets").fetchone()[0]
        assert "Reconcile issue_refund" in summary


def test_audit_omits_sensitive_free_text(scenario: Scenario) -> None:
    private = "sk-test-secret-example personal contact private@example.invalid"
    judge = FakeLLM([FAIL.model_copy(update={"unsupported_claims": [private]}), PASS])
    scenario.deps = replace(scenario.deps, llm=FakeLLM([INTENT, DRAFT, DRAFT]), judge=judge)
    with scenario.client() as client:
        submit(client)
        assert decide(client, "reject", comment=private).status_code == 200
        events = trace(client)
        assert any(event["payload"].get("unsupported_claim_count") == 1 for event in events)
        assert any(event["payload"].get("comment_provided") is True for event in events)
        with closing(sqlite3.connect(scenario.settings.audit_db)) as db:
            raw = " ".join(row[0] for row in db.execute("SELECT event FROM audit_events"))
            assert "sk-test-secret-example" not in raw
            assert "private@example.invalid" not in raw


def test_recovery_preserves_an_already_logged_refund_receipt(
    scenario: Scenario, monkeypatch: pytest.MonkeyPatch,
) -> None:
    refund = scenario.tools["issue_refund"]
    refund_dispatches = []
    append = AuditStore.append

    async def count_refund(**args: Any) -> dict[str, Any]:
        refund_dispatches.append(args["idempotency_key"])
        return await refund(**args)

    def fail_email_preparation(store: AuditStore, events: list) -> None:
        if any(event.actor == "tool:send_customer_email" and event.payload.get("outcome") == "prepared"
               for event in events):
            raise AuditUnavailable("Simulated email preparation outage")
        append(store, events)

    scenario.tools["issue_refund"] = count_refund
    with scenario.client() as client:
        submit(client)
        with monkeypatch.context() as patch:
            patch.setattr(AuditStore, "append", fail_email_preparation)
            assert decide(client).status_code == 503
        assert scenario.writes() == (1, 0, 0)
        before = AuditStore(scenario.settings.audit_db).read("S1")
        receipt = next(event for event in before if event.type == "action_executed")
    with scenario.client() as client:
        assert decide(client).json()["status"] == "completed"
        after = AuditStore(scenario.settings.audit_db).read("S1")
        assert [event for event in after if event.event_id == receipt.event_id] == [receipt]
    assert len(refund_dispatches) == 1
    assert scenario.writes() == (1, 1, 0)

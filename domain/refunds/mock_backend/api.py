"""Authenticated HTTP interface to the synthetic enterprise systems."""

from asyncio import sleep
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from hmac import compare_digest
from pathlib import Path
from sqlite3 import Connection
from threading import Lock
from typing import Annotated, Callable, Iterator, Literal, NoReturn, TypeVar
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.params import Depends as Dependency
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, TypeAdapter

from core.config import Settings
from core.contracts import Contract, ToolError, ToolErrorCode
from core.tools.authorization import fingerprint
from domain.refunds.contracts import (
    EmailReceipt,
    EscalationReason,
    GetPaymentsOut,
    GetRefundHistoryOut,
    Order,
    ReasonCode,
    RefundReceipt,
    Shipment,
    TicketReceipt,
    Urgency,
)
from domain.refunds.mock_backend import repository

IdempotencyKey = Annotated[str, Header(min_length=1)]
Target = Literal["orders", "shipments", "payments", "refund_history", "refunds", "emails", "tickets"]
FaultMode = Literal["timeout", "unavailable", "error500", "off"]


class _Fault(BaseModel):
    target: Target
    mode: FaultMode
    count: int | None = Field(default=None, gt=0)


class _RefundBody(Contract):
    order_id: str
    amount: Decimal = Field(gt=0, decimal_places=2)
    reason_code: ReasonCode


class _EmailBody(Contract):
    customer_id: str
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=4000)


class _TicketBody(Contract):
    request_id: str
    summary: str = Field(min_length=1, max_length=1000)
    reasons: list[EscalationReason] = Field(min_length=1)
    priority: Urgency = Urgency.NORMAL


def _error(status: int, code: ToolErrorCode, message: str) -> NoReturn:
    raise HTTPException(status, ToolError(code=code, message=message).model_dump(mode="json"))


def _not_found(resource: str) -> NoReturn:
    _error(404, ToolErrorCode.NOT_FOUND, f"{resource} not found")


def _exists(conn: Connection, query: str, entity_id: str, resource: str) -> None:
    if conn.execute(query, (entity_id,)).fetchone() is None:
        _not_found(resource)


Receipt = TypeVar("Receipt", bound=Contract)


def _idempotent(
    conn: Connection, action: str, body: Contract, key: str,
    receipt_type: type[Receipt], write: Callable[[], Receipt],
) -> Receipt:
    """Bind a key globally to one action, payload, and original receipt in the write transaction."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS write_idempotency (
            key TEXT PRIMARY KEY, action TEXT NOT NULL,
            fingerprint TEXT NOT NULL, receipt TEXT NOT NULL
        )
    """)
    arguments = body.model_dump(mode="json")
    if isinstance(body, _RefundBody):
        numerator, denominator = body.amount.as_integer_ratio()
        arguments["amount"] = [numerator, denominator]
    digest = fingerprint(arguments)
    row = conn.execute(
        "SELECT action, fingerprint, receipt FROM write_idempotency WHERE key=?", (key,),
    ).fetchone()
    if row is not None:
        if row["action"] != action or row["fingerprint"] != digest:
            _error(409, ToolErrorCode.CONFLICT, "Idempotency key is bound to a different write")
        return receipt_type.model_validate_json(row["receipt"])

    legacy = conn.execute("""
        SELECT 1 FROM refunds WHERE idempotency_key=?
        UNION ALL SELECT 1 FROM emails WHERE idempotency_key=?
        UNION ALL SELECT 1 FROM tickets WHERE idempotency_key=?
    """, (key, key, key)).fetchone()
    if legacy is not None:
        _error(409, ToolErrorCode.CONFLICT, "Legacy idempotency key cannot be verified")
    receipt = write()
    conn.execute("INSERT INTO write_idempotency VALUES (?, ?, ?, ?)",
                 (key, action, digest, receipt.model_dump_json()))
    return receipt


def _issue_refund(conn: Connection, body: _RefundBody, key: str) -> RefundReceipt:
    order = repository.get_order(conn, body.order_id)
    if order is None:
        _not_found("Order")
    payments = [
        payment for payment in repository.get_payments(conn, body.order_id).payments
        if payment.status in ("succeeded", "refunded")
    ]
    paid = sum(Decimal(str(payment.amount)) for payment in payments)
    refunded = sum(
        Decimal(str(row["amount"])) for row in conn.execute(
            "SELECT amount FROM refunds WHERE order_id=?", (body.order_id,),
        )
    )
    if body.amount > paid - refunded:
        _error(400, ToolErrorCode.INVALID_INPUT, "Amount exceeds the remaining refundable balance")

    receipt = RefundReceipt(
        refund_id=str(uuid4()), order_id=body.order_id, amount=float(body.amount),
        status="succeeded", idempotency_key=key, issued_at=datetime.now(timezone.utc),
    )
    conn.execute(
        "INSERT INTO refunds (refund_id, order_id, customer_id, amount, issued_at, "
        "idempotency_key) VALUES (?, ?, ?, ?, ?, ?)",
        (receipt.refund_id, order.order_id, order.customer_id, receipt.amount,
         receipt.issued_at.isoformat(), key),
    )
    # Allocate refunds against captured payments in chronological order.
    covered = Decimal(0)
    for payment in payments:
        if covered >= refunded + body.amount:
            break
        covered += Decimal(str(payment.amount))
        if payment.status == "succeeded" and payment.amount > 0:
            conn.execute(
                "UPDATE payments SET status='refunded' WHERE payment_id=?", (payment.payment_id,),
            )
    return receipt


def create_app(db_path: str | Path, settings: Settings) -> FastAPI:
    """Create the mock API with independent, in-memory fault state."""
    faults: dict[Target, _Fault] = {}
    fault_lock = Lock()

    def set_fault(fault: _Fault) -> None:
        with fault_lock:
            if fault.mode == "off":
                faults.pop(fault.target, None)
            else:
                faults[fault.target] = fault

    for fault in TypeAdapter(list[_Fault]).validate_json(settings.mock_backend_faults):
        set_fault(fault)

    async def authenticate(x_api_key: Annotated[str | None, Header()] = None) -> None:
        configured = settings.mock_backend_api_key
        expected = configured.get_secret_value() if configured is not None else ""
        if not expected or not compare_digest((x_api_key or "").encode(), expected.encode()):
            raise HTTPException(401, {"code": "unauthorized"})

    app = FastAPI(openapi_url=None, dependencies=[Depends(authenticate)])

    @app.exception_handler(HTTPException)
    async def render_error(_request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(exc.detail, status_code=exc.status_code, headers=exc.headers)

    def inject(target: Target) -> Dependency:
        async def apply_fault() -> None:
            with fault_lock:
                fault = faults.get(target)
                if fault is not None and fault.count is not None:
                    fault.count -= 1
                    if fault.count == 0:
                        del faults[target]
            if fault is None:
                return
            if fault.mode == "timeout":
                await sleep(settings.mock_backend_client_timeout + 0.1)
                _error(504, ToolErrorCode.TIMEOUT, "Simulated timeout")
            if fault.mode == "unavailable":
                _error(503, ToolErrorCode.UNAVAILABLE, "Simulated unavailability")
            _error(500, ToolErrorCode.INTERNAL, "Simulated internal error")

        return Depends(apply_fault)

    @contextmanager
    def transaction() -> Iterator[Connection]:
        with closing(repository.connect(str(db_path))) as conn, conn:
            # Serialize balance checks and idempotency lookups with their writes.
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    @app.get("/orders/{id}", dependencies=[inject("orders")])
    def order(id: str) -> Order:
        with closing(repository.connect(str(db_path))) as conn:
            result = repository.get_order(conn, id)
            if result is None:
                _not_found("Order")
            return result

    @app.get("/shipments/{order_id}", dependencies=[inject("shipments")])
    def shipment(order_id: str) -> Shipment:
        with closing(repository.connect(str(db_path))) as conn:
            result = repository.get_shipment(conn, order_id)
            if result is None:
                _not_found("Shipment")
            return result

    @app.get("/payments", dependencies=[inject("payments")])
    def payments(order_id: str) -> GetPaymentsOut:
        with closing(repository.connect(str(db_path))) as conn:
            _exists(conn, "SELECT 1 FROM orders WHERE order_id=?", order_id, "Order")
            return repository.get_payments(conn, order_id)

    @app.get("/customers/{id}/refunds", dependencies=[inject("refund_history")])
    def refund_history(id: str) -> GetRefundHistoryOut:
        with closing(repository.connect(str(db_path))) as conn:
            _exists(conn, "SELECT 1 FROM customers WHERE customer_id=?", id, "Customer")
            return repository.get_refund_history(conn, id)

    @app.post("/refunds", dependencies=[inject("refunds")])
    def refund(body: _RefundBody, idempotency_key: IdempotencyKey) -> RefundReceipt:
        with transaction() as conn:
            return _idempotent(conn, "issue_refund", body, idempotency_key, RefundReceipt,
                               lambda: _issue_refund(conn, body, idempotency_key))

    @app.post("/emails", dependencies=[inject("emails")])
    def email(body: _EmailBody, idempotency_key: IdempotencyKey) -> EmailReceipt:
        def write(conn: Connection) -> EmailReceipt:
            _exists(conn, "SELECT 1 FROM customers WHERE customer_id=?", body.customer_id, "Customer")
            receipt = EmailReceipt(message_id=str(uuid4()), status="queued")
            conn.execute(
                "INSERT INTO emails (message_id, customer_id, subject, body, status, "
                "idempotency_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (receipt.message_id, body.customer_id, body.subject, body.body, receipt.status,
                 idempotency_key, datetime.now(timezone.utc).isoformat()),
            )
            return receipt

        with transaction() as conn:
            return _idempotent(conn, "send_customer_email", body, idempotency_key, EmailReceipt,
                               lambda: write(conn))

    @app.post("/tickets", dependencies=[inject("tickets")])
    def ticket(body: _TicketBody, idempotency_key: IdempotencyKey) -> TicketReceipt:
        def write(conn: Connection) -> TicketReceipt:
            receipt = TicketReceipt(ticket_id=str(uuid4()), status="open")
            conn.execute(
                "INSERT INTO tickets (ticket_id, request_id, summary, reasons, priority, "
                "idempotency_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (receipt.ticket_id, body.request_id, body.summary,
                 TypeAdapter(list[EscalationReason]).dump_json(body.reasons).decode(), body.priority,
                 idempotency_key, datetime.now(timezone.utc).isoformat()),
            )
            return receipt

        with transaction() as conn:
            return _idempotent(conn, "create_escalation_ticket", body, idempotency_key, TicketReceipt,
                               lambda: write(conn))

    @app.post("/admin/faults", status_code=204)
    def configure_fault(fault: _Fault) -> None:
        set_fault(fault)

    @app.delete("/admin/faults", status_code=204)
    def clear_faults() -> None:
        with fault_lock:
            faults.clear()

    return app

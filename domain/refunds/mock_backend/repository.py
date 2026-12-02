"""Read side of the mock backend: turns rows into the domain contracts.

The FastAPI mock service (next step) is a thin wrapper over these functions,
and tests use them directly.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Optional

from domain.refunds.contracts import (
    DeliveryEvent,
    GetPaymentsOut,
    GetRefundHistoryOut,
    Order,
    OrderItem,
    Payment,
    RefundRecord,
    Shipment,
    ShipmentStatus,
)


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _dt(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


def get_order(conn: sqlite3.Connection, order_id: str) -> Optional[Order]:
    row = conn.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
    if row is None:
        return None
    items = conn.execute(
        "SELECT sku,name,category,quantity,unit_price FROM order_items "
        "WHERE order_id=? ORDER BY id", (order_id,)).fetchall()
    return Order(
        order_id=row["order_id"], customer_id=row["customer_id"],
        placed_at=_dt(row["placed_at"]), total_amount=row["total_amount"],
        currency=row["currency"], status=row["status"],
        items=[OrderItem(**dict(i)) for i in items],
    )


def get_shipment(conn: sqlite3.Connection, order_id: str) -> Optional[Shipment]:
    row = conn.execute("SELECT * FROM shipments WHERE order_id=?", (order_id,)).fetchone()
    if row is None:
        return None
    events = conn.execute(
        "SELECT ts,status,note FROM delivery_events WHERE order_id=? ORDER BY ts, id",
        (order_id,)).fetchall()
    return Shipment(
        order_id=order_id, status=ShipmentStatus(row["status"]),
        delivered_at=_dt(row["delivered_at"]), promised_by=_dt(row["promised_by"]),
        events=[DeliveryEvent(ts=_dt(e["ts"]), status=ShipmentStatus(e["status"]), note=e["note"])
                for e in events],
    )


def get_payments(conn: sqlite3.Connection, order_id: str) -> GetPaymentsOut:
    rows = conn.execute("SELECT * FROM payments WHERE order_id=? ORDER BY paid_at, payment_id",
                        (order_id,)).fetchall()
    return GetPaymentsOut(payments=[
        Payment(payment_id=r["payment_id"], order_id=r["order_id"], amount=r["amount"],
                status=r["status"], method=r["method"], paid_at=_dt(r["paid_at"]))
        for r in rows])


def get_refund_history(conn: sqlite3.Connection, customer_id: str) -> GetRefundHistoryOut:
    rows = conn.execute("SELECT * FROM refunds WHERE customer_id=? ORDER BY issued_at",
                        (customer_id,)).fetchall()
    return GetRefundHistoryOut(customer_id=customer_id, refunds=[
        RefundRecord(refund_id=r["refund_id"], order_id=r["order_id"], amount=r["amount"],
                     issued_at=_dt(r["issued_at"])) for r in rows])

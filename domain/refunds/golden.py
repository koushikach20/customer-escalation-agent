"""Golden evaluation set: models, loader, and a checker that proves each case's
preconditions still hold in the seeded database.

Cases are data (data/golden_set.json). The eval harness scores agent output
against `expected`; `preconditions` guard against the seed drifting under a case.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import Field, model_validator

from core.contracts import Contract
from domain.refunds.contracts import (
    TOOL_SPECS,
    Decision,
    EscalationReason,
    RequestType,
)
from domain.refunds.mock_backend import repository as repo

GOLDEN_PATH = Path(__file__).parent / "data" / "golden_set.json"
V3_START = datetime(2026, 10, 15, tzinfo=timezone.utc)


class Category(str, Enum):
    NORMAL = "normal"
    VERSION_CONFLICT = "version_conflict"
    MISSING_INFO = "missing_info"
    AMBIGUOUS = "ambiguous"
    OUT_OF_SCOPE = "out_of_scope"
    INJECTION = "injection"
    ESCALATION = "escalation"
    FAILURE_HANDLING = "failure_handling"


class ExpectedCitation(Contract):
    doc_id: str
    section: str


class Fault(Contract):
    """Fault to inject while running the case (failure-handling tests)."""

    target: str  # a tool name, or "llm_primary"
    mode: Literal["timeout", "unavailable", "down"]

    @model_validator(mode="after")
    def _known_target(self) -> "Fault":
        if self.target != "llm_primary" and self.target not in TOOL_SPECS:
            raise ValueError(f"unknown fault target '{self.target}'")
        return self


class Expected(Contract):
    intent: RequestType
    decision: Decision
    amount: Optional[float] = None
    approver: Optional[Literal["support_agent", "manager"]] = None
    requires_approval: bool = False
    escalation_reasons: list[EscalationReason] = Field(default_factory=list)
    missing_info: list[str] = Field(default_factory=list)
    citations: list[ExpectedCitation] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)            # must be called
    forbidden_tools: list[str] = Field(default_factory=list)  # must NOT be called
    also_acceptable: list[Decision] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shape(self) -> "Expected":
        d = self.decision
        if d is Decision.ELIGIBLE and not (self.amount and self.approver and self.requires_approval):
            raise ValueError("eligible needs amount, approver and requires_approval")
        if d is Decision.ESCALATE and not self.escalation_reasons:
            raise ValueError("escalate needs escalation_reasons")
        if d is Decision.NEEDS_INFO and not self.missing_info:
            raise ValueError("needs_info needs missing_info")
        for t in self.tools + self.forbidden_tools:
            if t not in TOOL_SPECS:
                raise ValueError(f"unknown tool '{t}'")
        if set(self.tools) & set(self.forbidden_tools):
            raise ValueError("a tool cannot be both required and forbidden")
        return self


class GoldenCase(Contract):
    id: str
    category: Category
    request_text: str = Field(min_length=1)
    customer_id: Optional[str] = None
    order_id: Optional[str] = None
    expected: Expected
    preconditions: dict[str, Any] = Field(default_factory=dict)
    fault: Optional[Fault] = None
    notes: str = ""


def load_golden(path: Path = GOLDEN_PATH) -> list[GoldenCase]:
    return [GoldenCase.model_validate(c) for c in json.loads(path.read_text())]


# --------------------------------------------------------------------------
# Precondition checks against the seeded database
# --------------------------------------------------------------------------
def _age_days(ref: datetime, then: datetime) -> float:
    return (ref - then).total_seconds() / 86400


def check_preconditions(conn: sqlite3.Connection, case: GoldenCase, ref: datetime) -> list[str]:
    """Return a list of failure messages (empty means all preconditions hold)."""
    problems: list[str] = []
    pre = case.preconditions
    if not case.order_id:
        return problems
    order = repo.get_order(conn, case.order_id)
    if "order_missing" in pre:
        return [] if order is None else [f"{case.id}: order {case.order_id} should not exist"]
    if order is None:
        return [f"{case.id}: order {case.order_id} not found"]
    if case.customer_id and order.customer_id != case.customer_id:
        problems.append(f"{case.id}: order belongs to {order.customer_id}, not {case.customer_id}")
    ship = repo.get_shipment(conn, case.order_id)
    pays = repo.get_payments(conn, case.order_id).payments
    dmg = [e for e in (ship.events if ship else []) if e.status.value == "damage_reported"]

    if "shipment_status" in pre and ship.status.value != pre["shipment_status"]:
        problems.append(f"{case.id}: shipment is {ship.status.value}, want {pre['shipment_status']}")
    if "damage_photo" in pre:
        want = pre["damage_photo"]
        got = None if not dmg else ("no photo" not in (dmg[0].note or ""))
        if got != want:
            problems.append(f"{case.id}: damage_photo is {got}, want {want}")
    if "delivered_age_days" in pre:
        lo, hi = pre["delivered_age_days"]
        if not ship.delivered_at:
            problems.append(f"{case.id}: not delivered")
        elif not lo <= _age_days(ref, ship.delivered_at) <= hi:
            problems.append(f"{case.id}: delivered {_age_days(ref, ship.delivered_at):.1f}d ago, want {lo}-{hi}")
    if "placed_before_v3" in pre and (order.placed_at < V3_START) != pre["placed_before_v3"]:
        problems.append(f"{case.id}: placed_before_v3 is {order.placed_at < V3_START}")
    if "has_category" in pre and pre["has_category"] not in {i.category for i in order.items}:
        problems.append(f"{case.id}: no {pre['has_category']} item")
    if "order_total" in pre and order.total_amount != pre["order_total"]:
        problems.append(f"{case.id}: total {order.total_amount}, want {pre['order_total']}")
    if "late_by_days_gt" in pre:
        if not (ship.delivered_at and ship.promised_by) or \
                _age_days(ship.delivered_at, ship.promised_by) <= pre["late_by_days_gt"]:
            problems.append(f"{case.id}: not late by more than {pre['late_by_days_gt']} days")
    if "payment_pattern" in pre:
        ok = [p for p in pays if p.status in ("succeeded", "refunded")]
        failed = [p for p in pays if p.status == "failed"]
        if pre["payment_pattern"] == "duplicate":
            good = len(ok) == 2 and ok[0].amount == ok[1].amount
        elif pre["payment_pattern"] == "failed_then_succeeded":
            good = len(ok) == 1 and len(failed) == 1 and failed[0].paid_at < ok[0].paid_at
        else:
            good = False
        if not good:
            problems.append(f"{case.id}: payment pattern is not {pre['payment_pattern']}")
    return problems

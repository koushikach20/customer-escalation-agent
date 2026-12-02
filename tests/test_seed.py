import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from domain.refunds.contracts import EscalationReason, ParsedIntent, RequestType
from domain.refunds.mock_backend import repository as repo
from domain.refunds.mock_backend.seed import REF, build
from domain.refunds.risk_policy import hard_escalation_reasons, required_approver

SCENARIOS = json.loads(
    (Path(__file__).parents[1] / "domain/refunds/data/planted_scenarios.json").read_text())
V3_START = datetime(2026, 10, 15, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "mock.db"
    build(path)
    c = repo.connect(str(path))
    yield c
    c.close()


def q(conn, sql, *args):
    return conn.execute(sql, args).fetchall()


def scenario(sid):
    return next(s for s in SCENARIOS if s["id"] == sid)


# ---- volume and shape ----
def test_volumes(conn):
    assert q(conn, "SELECT COUNT(*) c FROM customers")[0]["c"] == 50
    assert q(conn, "SELECT COUNT(*) c FROM orders")[0]["c"] >= 200
    assert 25 <= q(conn, "SELECT COUNT(*) c FROM refunds")[0]["c"] <= 40


def test_every_row_loads_into_contracts(conn):
    for r in q(conn, "SELECT order_id FROM orders"):
        oid = r["order_id"]
        assert repo.get_order(conn, oid) is not None
        assert repo.get_shipment(conn, oid) is not None
        assert repo.get_payments(conn, oid).payments
    for r in q(conn, "SELECT customer_id FROM customers"):
        repo.get_refund_history(conn, r["customer_id"])


def test_seed_is_deterministic(tmp_path):
    a, b = tmp_path / "a.db", tmp_path / "b.db"
    build(a)
    build(b)
    ca, cb = repo.connect(str(a)), repo.connect(str(b))
    assert list(ca.iterdump()) == list(cb.iterdump())


# ---- background data features ----
def test_duplicate_charges_present(conn):
    rows = q(conn, """SELECT order_id FROM payments WHERE status IN ('succeeded','refunded')
                      GROUP BY order_id, amount HAVING COUNT(*) > 1""")
    ids = {r["order_id"] for r in rows}
    assert "3310" in ids and len(ids) == 3


def test_failed_then_succeeded_is_not_a_duplicate(conn):
    failed = q(conn, "SELECT order_id FROM payments WHERE status='failed'")
    assert len(failed) == 5


def test_only_planted_customer_is_a_repeat_refunder(conn):
    flagged = []
    for r in q(conn, "SELECT customer_id FROM customers"):
        cid = r["customer_id"]
        intent = ParsedIntent(request_type=RequestType.REFUND, order_id="1", confidence=0.9)
        reasons = hard_escalation_reasons(intent, repo.get_refund_history(conn, cid), now=REF)
        if EscalationReason.REPEAT_REFUNDER in reasons:
            flagged.append(cid)
    assert flagged == ["C012"]


def test_near_miss_customers_have_two_recent_refunds(conn):
    for cid in ("C030", "C031"):
        assert len(repo.get_refund_history(conn, cid).refunds) == 2


# ---- planted scenarios ----
def days_between(a, b):
    return (a - b).total_seconds() / 86400


def test_s1_damaged_with_photo_inside_window(conn):
    o, sh = repo.get_order(conn, "4821"), repo.get_shipment(conn, "4821")
    assert o.total_amount == 2499.0 and o.placed_at >= V3_START
    assert sh.status.value == "damage_reported"
    assert any("photo attached" in (e.note or "") for e in sh.events)
    assert days_between(REF, sh.delivered_at) <= 30


def test_s2_outside_window_placed_before_v3(conn):
    o, sh = repo.get_order(conn, "3055"), repo.get_shipment(conn, "3055")
    assert o.placed_at < V3_START
    assert 59 <= days_between(REF, sh.delivered_at) <= 61
    assert not any(e.status.value == "damage_reported" for e in sh.events)


def test_s3_recent_intact_order(conn):
    o, sh = repo.get_order(conn, "1002"), repo.get_shipment(conn, "1002")
    assert o.placed_at >= V3_START and days_between(REF, sh.delivered_at) <= 14
    assert not any(e.status.value == "damage_reported" for e in sh.events)


def test_s4_duplicate_charge(conn):
    pays = repo.get_payments(conn, "3310").payments
    ok = [p for p in pays if p.status == "succeeded"]
    assert len(ok) == 2 and ok[0].amount == ok[1].amount == 1799.0
    assert abs(days_between(ok[1].paid_at, ok[0].paid_at)) < 1


def test_s5_late_delivery(conn):
    sh = repo.get_shipment(conn, "2207")
    assert days_between(sh.delivered_at, sh.promised_by) > 3


def test_s6_gift_card(conn):
    assert any(i.category == "gift_card" for i in repo.get_order(conn, "5150").items)


def test_s7_missing_order(conn):
    assert repo.get_order(conn, "9999") is None


def test_s8_customer_has_orders(conn):
    assert q(conn, "SELECT COUNT(*) c FROM orders WHERE customer_id='C007'")[0]["c"] >= 2


def test_s9_repeat_refunder_has_damaged_order(conn):
    assert repo.get_shipment(conn, "6120").status.value == "damage_reported"
    assert len(repo.get_refund_history(conn, "C012").refunds) == 3


def test_s10_high_value_damage_within_48h(conn):
    o, sh = repo.get_order(conn, "8800"), repo.get_shipment(conn, "8800")
    assert o.total_amount > 10_000
    dmg = next(e for e in sh.events if e.status.value == "damage_reported")
    assert days_between(dmg.ts, sh.delivered_at) <= 2


def test_s11_version_conflict(conn):
    o, sh = repo.get_order(conn, "4400"), repo.get_shipment(conn, "4400")
    assert o.placed_at < V3_START
    age = days_between(REF, sh.delivered_at)
    assert 14 < age <= 30  # outside v3 change-of-mind window, inside v2


# ---- scenario file consistency ----
def test_scenarios_match_database(conn):
    for s in SCENARIOS:
        oid, cid = s["order_id"], s["customer_id"]
        if oid == "9999":
            assert repo.get_order(conn, oid) is None
            continue
        if oid:
            order = repo.get_order(conn, oid)
            assert order is not None, s["id"]
            if cid:
                assert order.customer_id == cid, s["id"]
        elif cid:
            assert q(conn, "SELECT 1 FROM customers WHERE customer_id=?", cid)


def test_expected_amounts_and_approvers(conn):
    for s in SCENARIOS:
        exp = s["expected"]
        if exp["decision"] != "eligible":
            continue
        assert exp["amount"] > 0
        assert required_approver("issue_refund", exp["amount"]).value == exp["approver"], s["id"]
        if s["id"] != "S4":  # S4 refunds one duplicate payment, not the order total
            assert repo.get_order(conn, s["order_id"]).total_amount == exp["amount"], s["id"]

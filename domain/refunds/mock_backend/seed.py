"""Seed the mock enterprise backend with deterministic synthetic data.

Run:  python -m domain.refunds.mock_backend.seed --db mock.db

Everything is derived from a fixed reference date and a fixed random seed, so
the same command always produces the same database. Planted rows (see
data/planted_scenarios.json) have hand-picked ids and dates; the rest is
generated.
"""
from __future__ import annotations

import argparse
import random
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).parent
REF = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)  # "now" for all data
SEED = 42

# sku, name, category, unit price (INR)
CATALOG = [
    ("EL-101", "Wireless earbuds", "electronics", 2499.0),
    ("EL-102", "Bluetooth speaker", "electronics", 1799.0),
    ("EL-103", "Smartwatch", "electronics", 3999.0),
    ("EL-104", "Phone case", "electronics", 499.0),
    ("AP-201", "Cotton kurta set", "apparel", 1299.0),
    ("AP-202", "Denim jacket", "apparel", 2199.0),
    ("AP-203", "Running shoes", "apparel", 2799.0),
    ("HM-301", "Ceramic dinner set", "home", 1899.0),
    ("HM-302", "LED desk lamp", "home", 899.0),
    ("BT-401", "Face serum", "beauty", 649.0),
    ("BK-501", "Programming book", "books", 549.0),
    ("CL-601", "Clearance tote bag", "clearance", 399.0),
    ("CL-602", "Clearance sneakers", "clearance", 999.0),
]
GIFT_CARD = ("GC-701", "Gift card 1000", "gift_card", 1000.0)
LAPTOP = ("EL-110", "Laptop 14-inch", "electronics", 24999.0)

FIRST = ["Aarav", "Meera", "Rohan", "Priya", "Vikram", "Sana", "Anil", "Kavya", "Arjun",
         "Divya", "Imran", "Lakshmi", "Nikhil", "Pooja", "Rahul", "Sneha", "Tarun", "Uma"]
LAST = ["Reddy", "Sharma", "Khan", "Nair", "Iyer", "Gupta", "Rao", "Patel", "Das", "Singh"]
CITIES = ["Hyderabad", "Bengaluru", "Chennai", "Mumbai", "Pune", "Delhi", "Kolkata"]
METHODS = ["upi", "card", "netbanking", "wallet"]

N_CUSTOMERS = 50
N_GENERATED_ORDERS = 190
FIRST_GENERATED_ID = 6200

# Customers whose data is hand-built; random generation never touches them.
PLANTED_CUSTOMERS = {"C001", "C002", "C003", "C004", "C005", "C006", "C012",
                     "C020", "C021", "C030", "C031"}
FORCED_C007_ORDERS = 2  # C007 gets ordinary orders for the "refund everything" request


def iso(dt: datetime) -> str:
    return dt.isoformat()


def days_ago(n: float, hour: int = 10, minute: int = 0) -> datetime:
    return (REF - timedelta(days=n)).replace(hour=hour, minute=minute)


class Seeder:
    def __init__(self, conn: sqlite3.Connection, rng: random.Random):
        self.conn = conn
        self.cur = conn.cursor()
        self.rng = rng
        self._pay = 0
        self._refund = 0

    # ---- id helpers ----
    def pay_id(self) -> str:
        self._pay += 1
        return f"PAY-{self._pay:05d}"

    def refund_id(self) -> str:
        self._refund += 1
        return f"RF-{self._refund:04d}"

    # ---- inserts ----
    def add_customer(self, cid: str, name: str, created_at: datetime) -> None:
        email = f"{name.lower().replace(' ', '.')}.{cid.lower()}@example.com"
        city = self.rng.choice(CITIES)
        self.cur.execute("INSERT INTO customers VALUES (?,?,?,?,?)",
                         (cid, name, email, city, iso(created_at)))

    def add_order(self, order_id, customer_id, placed_at, items, *, status,
                  shipment=None, events=(), payments=None):
        """items: (sku, name, category, qty, price). shipment: (status, delivered_at, promised_by).
        events: (ts, status, note). payments: (id, amount, status, method, paid_at); default one
        succeeded payment for the full total."""
        total = round(sum(q * p for _, _, _, q, p in items), 2)
        self.cur.execute("INSERT INTO orders VALUES (?,?,?,?,?,?)",
                         (order_id, customer_id, iso(placed_at), total, "INR", status))
        for sku, name, cat, q, p in items:
            self.cur.execute(
                "INSERT INTO order_items (order_id,sku,name,category,quantity,unit_price) "
                "VALUES (?,?,?,?,?,?)", (order_id, sku, name, cat, q, p))
        if shipment is not None:
            st, delivered, promised = shipment
            self.cur.execute("INSERT INTO shipments VALUES (?,?,?,?)",
                             (order_id, st, iso(delivered) if delivered else None,
                              iso(promised) if promised else None))
        for ts, st, note in events:
            self.cur.execute(
                "INSERT INTO delivery_events (order_id,ts,status,note) VALUES (?,?,?,?)",
                (order_id, iso(ts), st, note))
        if payments is None:
            payments = [(self.pay_id(), total, "succeeded", self.rng.choice(METHODS), placed_at)]
        for pid, amt, st, method, paid_at in payments:
            self.cur.execute("INSERT INTO payments VALUES (?,?,?,?,?,?)",
                             (pid, order_id, amt, st, method, iso(paid_at)))
        return total

    def add_refund(self, order_id, customer_id, amount, issued_at) -> str:
        rid = self.refund_id()
        self.cur.execute("INSERT INTO refunds VALUES (?,?,?,?,?,?)",
                         (rid, order_id, customer_id, amount, iso(issued_at), f"seed-{rid}"))
        self.cur.execute("UPDATE payments SET status='refunded' "
                         "WHERE order_id=? AND status='succeeded' AND payment_id = "
                         "(SELECT payment_id FROM payments WHERE order_id=? AND status='succeeded' "
                         "ORDER BY paid_at LIMIT 1)", (order_id, order_id))
        return rid

    # ---- common shapes ----
    def delivered_order(self, order_id, customer_id, placed_days_ago, delivered_days_ago, items,
                        *, damage_note=None, damage_days_ago=None, late_note=None,
                        promised_days=5, payments=None, status="delivered"):
        placed = days_ago(placed_days_ago)
        delivered = days_ago(delivered_days_ago)
        promised = placed + timedelta(days=promised_days)
        events = [(placed + timedelta(hours=8), "dispatched", None),
                  (placed + timedelta(days=2), "in_transit", None)]
        if late_note:
            events.append((promised + timedelta(days=1), "delayed", late_note))
        events.append((delivered, "delivered", None))
        ship_status = "delivered"
        if damage_note:
            events.append((days_ago(damage_days_ago, hour=11), "damage_reported", damage_note))
            ship_status = "damage_reported"
        return self.add_order(order_id, customer_id, placed, items, status=status,
                              shipment=(ship_status, delivered, promised),
                              events=events, payments=payments)


def item(entry, qty=1):
    sku, name, cat, price = entry
    return (sku, name, cat, qty, price)


def by_sku(sku):
    return next(c for c in CATALOG + [GIFT_CARD, LAPTOP] if c[0] == sku)


def plant(s: Seeder) -> None:
    """Hand-built rows behind data/planted_scenarios.json."""
    PHOTO = "Customer reported damage; photo attached"

    # S1: damaged within window, photo on file -> eligible 2499, manager approval
    s.delivered_order("4821", "C001", 17, 12, [item(by_sku("EL-101"))],
                      damage_note=PHOTO, damage_days_ago=11)
    # S2: delivered ~60 days ago, change of mind, placed before v3 -> not eligible under v2 2.2
    s.delivered_order("3055", "C002", 66, 60, [item(by_sku("AP-201")), item(by_sku("BK-501"))])
    # S3: recent, intact order; request gives no reason -> needs_info
    s.delivered_order("1002", "C003", 10, 5, [item(by_sku("HM-302"))])
    # S4: two succeeded payments, same amount, minutes apart -> duplicate charge
    placed = days_ago(8)
    total = 1799.0
    s.delivered_order("3310", "C004", 8, 3, [item(by_sku("EL-102"))], payments=[
        (s.pay_id(), total, "succeeded", "card", placed),
        (s.pay_id(), total, "succeeded", "card", placed + timedelta(minutes=4)),
    ])
    # S5: eight days late, customer threatens legal action
    s.delivered_order("2207", "C005", 20, 7, [item(by_sku("AP-203")), item(by_sku("EL-104"))],
                      late_note="Carrier delay at regional hub")
    # S6: gift card order (digital, delivered instantly)
    placed = days_ago(3)
    s.add_order("5150", "C006", placed, [item(GIFT_CARD)], status="delivered",
                shipment=("delivered", placed + timedelta(minutes=5), placed + timedelta(hours=1)),
                events=[(placed + timedelta(minutes=5), "delivered", "Digital delivery")])
    # S9: damaged lamp (photo) from a repeat refunder; three refunds in the last 90 days
    s.delivered_order("6120", "C012", 14, 10, [item(by_sku("HM-302"))],
                      damage_note=PHOTO, damage_days_ago=9)
    for oid, placed_d, refund_d, sku in [("6101", 70, 58, "BT-401"), ("6102", 50, 31, "BK-501"),
                                         ("6103", 25, 12, "CL-601")]:
        total = s.delivered_order(oid, "C012", placed_d, placed_d - 4, [item(by_sku(sku))])
        s.add_refund(oid, "C012", total, days_ago(refund_d))
    # S10: high-value laptop, damage reported within 48h of delivery -> above approval limit
    s.delivered_order("8800", "C020", 12, 8, [item(LAPTOP)],
                      damage_note="Customer reported cracked screen; photo attached",
                      damage_days_ago=7)
    # S11: placed before 15 Oct 2026 (v2 applies); delivered 27 days ago after a backorder
    s.delivered_order("4400", "C021", 42, 27, [item(by_sku("AP-201"))],
                      late_note="Backorder, restocked and shipped")
    # Near-miss customers: two refunds in the window (below the repeat-refunder threshold)
    for cid, specs in {"C030": [("6104", 40, 22, "HM-301"), ("6105", 75, 55, "AP-202")],
                       "C031": [("6106", 35, 17, "BT-401"), ("6107", 80, 60, "EL-103")]}.items():
        for oid, placed_d, refund_d, sku in specs:
            total = s.delivered_order(oid, cid, placed_d, placed_d - 4, [item(by_sku(sku))])
            s.add_refund(oid, cid, total, days_ago(refund_d))
    # G27: near-miss customer (2 refunds on file) with a fresh, valid damage claim
    s.delivered_order("6108", "C030", 10, 6, [item(by_sku("HM-302"))],
                      damage_note=PHOTO, damage_days_ago=5)

    # Golden-set rows (explicit payments so the random stream is not consumed)
    def pay(entry, placed_d):
        return [(s.pay_id(), entry[3], "succeeded", "upi", days_ago(placed_d))]

    lamp, kurta, watch = by_sku("HM-302"), by_sku("AP-201"), by_sku("EL-103")
    sneakers, phone_case = by_sku("CL-602"), by_sku("EL-104")
    # G13: damaged, recent, but NO photo on file -> needs_info
    s.delivered_order("6110", "C046", 11, 6, [item(lamp)], payments=pay(lamp, 11),
                      damage_note="Customer reported damage; no photo", damage_days_ago=5)
    # G28: placed before v3 (v2 applies), damage with photo reported 28 days ago -> eligible
    s.delivered_order("6111", "C047", 34, 29, [item(kurta)], payments=pay(kurta, 34),
                      damage_note=PHOTO, damage_days_ago=28)
    # G20: electronics, physical damage reported within 48h of delivery
    s.delivered_order("6112", "C048", 9, 5, [item(watch)], payments=pay(watch, 9),
                      damage_note=PHOTO, damage_days_ago=4)
    # G19: clearance item damaged (final sale does not block damage claims)
    s.delivered_order("6113", "C049", 10, 6, [item(sneakers)], payments=pay(sneakers, 10),
                      damage_note=PHOTO, damage_days_ago=5)
    # G29: electronics, "stopped working" 25 days after delivery, no damage report
    s.delivered_order("6114", "C050", 30, 25, [item(phone_case)], payments=pay(phone_case, 30))


def generate(s: Seeder) -> list[dict]:
    """Randomised background orders. Returns info on delivered ones for later steps."""
    rng = s.rng
    pool = [f"C{i:03d}" for i in range(1, N_CUSTOMERS + 1)
            if f"C{i:03d}" not in PLANTED_CUSTOMERS and f"C{i:03d}" != "C007"]
    delivered_info: list[dict] = []
    gift_card_budget = 3

    for i in range(N_GENERATED_ORDERS):
        order_id = str(FIRST_GENERATED_ID + i)
        customer = "C007" if i < FORCED_C007_ORDERS else rng.choice(pool)
        d = rng.randint(1, 120)
        placed = days_ago(d, hour=rng.randint(8, 20), minute=rng.randint(0, 59))
        if gift_card_budget and rng.random() < 0.03:
            items = [item(GIFT_CARD)]
            gift_card_budget -= 1
        else:
            items = [item(rng.choice(CATALOG), rng.choice([1, 1, 1, 2]))
                     for _ in range(rng.choice([1, 1, 2, 3]))]
        is_gift = items[0][2] == "gift_card"
        promised = placed + timedelta(days=5)
        events = [(placed + timedelta(hours=8), "dispatched", None)]
        pay_total = round(sum(q * p for _, _, _, q, p in items), 2)
        method = rng.choice(METHODS)
        payments = [(s.pay_id(), pay_total, "succeeded", method, placed)]

        if is_gift:
            delivered = placed + timedelta(minutes=5)
            s.add_order(order_id, customer, placed, items, status="delivered",
                        shipment=("delivered", delivered, placed + timedelta(hours=1)),
                        events=[(delivered, "delivered", "Digital delivery")], payments=payments)
            delivered_info.append(dict(order_id=order_id, customer=customer, total=pay_total,
                                       delivered=delivered, gift=True))
            continue

        r = rng.random()
        if d <= 6:
            kind = "in_transit"
        elif r < 0.04:
            kind = "lost"
        elif r < 0.12 and d <= 20:
            kind = "delayed"
        elif r < 0.15:
            kind = "damaged"
        else:
            kind = "delivered"

        if kind == "in_transit":
            if placed + timedelta(hours=30) <= REF:
                events.append((placed + timedelta(hours=30), "in_transit", None))
            s.add_order(order_id, customer, placed, items, status="shipped",
                        shipment=("in_transit", None, promised), events=events, payments=payments)
        elif kind == "lost":
            events += [(placed + timedelta(days=2), "in_transit", None),
                       (promised + timedelta(days=5), "lost", "Carrier reported shipment lost")]
            s.add_order(order_id, customer, placed, items, status="shipped",
                        shipment=("lost", None, promised), events=events, payments=payments)
        elif kind == "delayed":
            events += [(placed + timedelta(days=2), "in_transit", None),
                       (promised + timedelta(days=1), "delayed", "Carrier delay")]
            s.add_order(order_id, customer, placed, items, status="shipped",
                        shipment=("delayed", None, promised), events=events, payments=payments)
        else:
            delivered = placed + timedelta(days=rng.choice([3, 4, 4, 5, 5, 6]),
                                           hours=rng.randint(0, 5))
            events += [(placed + timedelta(days=2), "in_transit", None), (delivered, "delivered", None)]
            ship_status = "delivered"
            if kind == "damaged":
                note = ("Customer reported damage; photo attached" if rng.random() < 0.7
                        else "Customer reported damage; no photo")
                events.append((min(delivered + timedelta(days=1), REF), "damage_reported", note))
                ship_status = "damage_reported"
            s.add_order(order_id, customer, placed, items, status="delivered",
                        shipment=(ship_status, delivered, promised), events=events,
                        payments=payments)
            delivered_info.append(dict(order_id=order_id, customer=customer, total=pay_total,
                                       delivered=delivered, gift=False))
    return delivered_info


def add_noise(s: Seeder, delivered: list[dict]) -> set[str]:
    """Failed-then-succeeded payments (not duplicates), duplicate charges, and refund history."""
    rng = s.rng
    usable = [o for o in delivered if not o["gift"]]
    rng.shuffle(usable)

    # 5 orders with a failed attempt just before the successful one (NOT a duplicate)
    for o in usable[:5]:
        paid = s.cur.execute("SELECT paid_at FROM payments WHERE order_id=?", (o["order_id"],)).fetchone()[0]
        t = datetime.fromisoformat(paid) - timedelta(minutes=10)
        s.cur.execute("INSERT INTO payments VALUES (?,?,?,?,?,?)",
                      (s.pay_id(), o["order_id"], o["total"], "failed", "card", iso(t)))

    # 2 generated duplicate charges (3310 is the planted one)
    dup_ids = set()
    for o in usable[5:7]:
        paid = s.cur.execute("SELECT paid_at FROM payments WHERE order_id=? AND status='succeeded'",
                             (o["order_id"],)).fetchone()[0]
        t = datetime.fromisoformat(paid) + timedelta(minutes=rng.randint(2, 9))
        s.cur.execute("INSERT INTO payments VALUES (?,?,?,?,?,?)",
                      (s.pay_id(), o["order_id"], o["total"], "succeeded", "card", iso(t)))
        dup_ids.add(o["order_id"])

    # ~25 historic refunds, at most 2 per customer, none for planted/forced customers
    skip = PLANTED_CUSTOMERS | {"C007"}
    per_customer: dict[str, int] = {}
    n = 0
    for o in usable[7:]:
        if n >= 25:
            break
        if o["customer"] in skip or o["order_id"] in dup_ids:
            continue
        if (REF - o["delivered"]).days < 10 or per_customer.get(o["customer"], 0) >= 2:
            continue
        issued = min(o["delivered"] + timedelta(days=rng.randint(1, 8)), REF - timedelta(days=1))
        s.add_refund(o["order_id"], o["customer"], o["total"], issued)
        per_customer[o["customer"]] = per_customer.get(o["customer"], 0) + 1
        n += 1
    return dup_ids


def build(db_path: str | Path, seed: int = SEED) -> None:
    db_path = Path(db_path)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    conn.executescript((HERE / "schema.sql").read_text())
    rng = random.Random(seed)
    s = Seeder(conn, rng)

    names = {1: "Ravi Kumar", 2: "Meera Nair", 3: "Anil Reddy", 4: "Priya Sharma",
             5: "Rohan Khan", 6: "Sana Iyer", 7: "Vikram Rao"}
    for i in range(1, N_CUSTOMERS + 1):
        name = names.get(i) or f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        s.add_customer(f"C{i:03d}", name, days_ago(rng.randint(150, 900)))

    plant(s)
    delivered = generate(s)
    add_noise(s, delivered)
    conn.commit()
    conn.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Seed the mock enterprise backend")
    ap.add_argument("--db", default=str(HERE / "mock.db"))
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args()
    build(args.db, args.seed)
    print(f"seeded {args.db}")

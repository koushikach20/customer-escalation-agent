PRAGMA foreign_keys = ON;

CREATE TABLE customers (
    customer_id TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    email       TEXT NOT NULL,
    city        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE orders (
    order_id     TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL REFERENCES customers(customer_id),
    placed_at    TEXT NOT NULL,
    total_amount REAL NOT NULL CHECK (total_amount >= 0),
    currency     TEXT NOT NULL DEFAULT 'INR',
    status       TEXT NOT NULL CHECK (status IN ('placed','shipped','delivered','cancelled','returned'))
);

CREATE TABLE order_items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id   TEXT NOT NULL REFERENCES orders(order_id),
    sku        TEXT NOT NULL,
    name       TEXT NOT NULL,
    category   TEXT NOT NULL,
    quantity   INTEGER NOT NULL CHECK (quantity >= 1),
    unit_price REAL NOT NULL CHECK (unit_price >= 0)
);

CREATE TABLE shipments (
    order_id     TEXT PRIMARY KEY REFERENCES orders(order_id),
    status       TEXT NOT NULL CHECK (status IN
                 ('dispatched','in_transit','delivered','delayed','lost','damage_reported')),
    delivered_at TEXT,
    promised_by  TEXT
);

CREATE TABLE delivery_events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    ts       TEXT NOT NULL,
    status   TEXT NOT NULL,
    note     TEXT
);

CREATE TABLE payments (
    payment_id TEXT PRIMARY KEY,
    order_id   TEXT NOT NULL REFERENCES orders(order_id),
    amount     REAL NOT NULL CHECK (amount >= 0),
    status     TEXT NOT NULL CHECK (status IN ('succeeded','failed','refunded')),
    method     TEXT NOT NULL,
    paid_at    TEXT NOT NULL
);

CREATE TABLE refunds (
    refund_id       TEXT PRIMARY KEY,
    order_id        TEXT NOT NULL REFERENCES orders(order_id),
    customer_id     TEXT NOT NULL REFERENCES customers(customer_id),
    amount          REAL NOT NULL CHECK (amount > 0),
    issued_at       TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE
);

-- written by the mock write endpoints during runs
CREATE TABLE emails (
    message_id      TEXT PRIMARY KEY,
    customer_id     TEXT NOT NULL REFERENCES customers(customer_id),
    subject         TEXT NOT NULL,
    body            TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('queued','sent','failed')),
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at      TEXT NOT NULL
);

CREATE TABLE tickets (
    ticket_id       TEXT PRIMARY KEY,
    request_id      TEXT NOT NULL,
    summary         TEXT NOT NULL,
    reasons         TEXT NOT NULL,
    priority        TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at      TEXT NOT NULL
);

CREATE INDEX idx_orders_customer   ON orders(customer_id);
CREATE INDEX idx_items_order       ON order_items(order_id);
CREATE INDEX idx_events_order      ON delivery_events(order_id);
CREATE INDEX idx_payments_order    ON payments(order_id);
CREATE INDEX idx_refunds_customer  ON refunds(customer_id);

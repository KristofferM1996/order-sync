-- Amounts are whole øre, so sums are always exact. Times are UTC in ISO format.

-- The latest version of every order in the shop.
-- uncertain: it was sent, but there was no answer. The next run looks for it in the ERP first.
-- closed: a person decided that it will not be sent.
CREATE TABLE orders (
    order_no         TEXT PRIMARY KEY,
    status           TEXT NOT NULL CHECK (status IN ('ready', 'uncertain', 'sent', 'review', 'closed')),
    reason           TEXT NOT NULL DEFAULT '',
    customer_no      TEXT NOT NULL,
    ordered_at       TEXT NOT NULL,
    order_date       TEXT NOT NULL,          -- the day in Norway
    updated_at       TEXT NOT NULL,
    total_ore        INTEGER,
    content_hash     TEXT NOT NULL,
    sent_hash        TEXT,                   -- content_hash of the version the ERP has
    accepted_content TEXT,                   -- what the ERP had when a person approved the difference
    erp_no           TEXT UNIQUE,
    sent_at          TEXT,
    CHECK (status <> 'sent' OR erp_no IS NOT NULL)
);

CREATE INDEX orders_by_status ON orders (status, ordered_at);

CREATE TABLE order_lines (
    order_no       TEXT NOT NULL REFERENCES orders (order_no) ON DELETE CASCADE,
    line_no        INTEGER NOT NULL,
    sku            TEXT NOT NULL,
    quantity       INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_ore INTEGER NOT NULL CHECK (unit_price_ore >= 0),
    PRIMARY KEY (order_no, line_no)
);

-- What has happened to each order. Rows are only added, never changed.
CREATE TABLE order_events (
    event_id INTEGER PRIMARY KEY,
    order_no TEXT NOT NULL REFERENCES orders (order_no) ON DELETE CASCADE,
    at       TEXT NOT NULL,
    event    TEXT NOT NULL,
    detail   TEXT NOT NULL DEFAULT ''
);

CREATE INDEX events_by_order ON order_events (order_no, event_id);

-- What the ERP says it has. Replaced every time the systems are compared.
CREATE TABLE erp_orders (
    order_no    TEXT PRIMARY KEY,
    erp_no      TEXT NOT NULL,
    customer_no TEXT NOT NULL,
    total_ore   INTEGER NOT NULL,
    content     TEXT NOT NULL
);

CREATE TABLE erp_lines (
    order_no       TEXT NOT NULL REFERENCES erp_orders (order_no) ON DELETE CASCADE,
    line_no        INTEGER NOT NULL,
    sku            TEXT NOT NULL,
    quantity       NUMERIC NOT NULL,
    unit_price_ore INTEGER NOT NULL,
    PRIMARY KEY (order_no, line_no)
);

CREATE TABLE IF NOT EXISTS sync_state (
    name  TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

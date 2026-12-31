-- Amounts are whole øre, so sums are always exact. Times are UTC in ISO format.
CREATE TABLE IF NOT EXISTS orders (
    order_no     TEXT PRIMARY KEY,
    status       TEXT NOT NULL CHECK (status IN ('ready', 'sent', 'review')),
    reason       TEXT NOT NULL DEFAULT '',
    customer_no  TEXT NOT NULL,
    ordered_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    total_ore    INTEGER,
    content_hash TEXT NOT NULL,
    erp_no       TEXT UNIQUE,
    sent_at      TEXT,
    CHECK (status <> 'sent' OR erp_no IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS order_lines (
    order_no       TEXT NOT NULL REFERENCES orders (order_no) ON DELETE CASCADE,
    line_no        INTEGER NOT NULL,
    sku            TEXT NOT NULL,
    quantity       INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_ore INTEGER NOT NULL CHECK (unit_price_ore >= 0),
    PRIMARY KEY (order_no, line_no)
);

CREATE INDEX IF NOT EXISTS orders_by_status ON orders (status, ordered_at);

-- What the ERP says it has. Replaced on every reconciliation.
CREATE TABLE IF NOT EXISTS erp_orders (
    order_no  TEXT PRIMARY KEY,
    erp_no    TEXT NOT NULL,
    total_ore INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_state (
    name  TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

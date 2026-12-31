"""All reading and writing of the local database."""

import sqlite3
from importlib.resources import files

from .orders import Line

SQL = files(__package__) / "sql"
REPORTS = ["status", "review", "differences", "daily_sales", "top_products"]


class Database:
    def __init__(self, path):
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.executescript((SQL / "schema.sql").read_text(encoding="utf-8"))

    def close(self):
        self.connection.close()

    def last_change(self):
        row = self.connection.execute("SELECT value FROM sync_state WHERE name = 'last_change'").fetchone()
        return row["value"] if row else "1970-01-01T00:00:00+00:00"

    def save_page(self, orders):
        """Saves a page and how far we have come in one transaction. After a crash, both or neither are there."""
        with self.connection:
            changed = sum(self._save(order) for order in orders)
            if orders:
                self.connection.execute(
                    "INSERT INTO sync_state VALUES ('last_change', ?) "
                    "ON CONFLICT (name) DO UPDATE SET value = MAX(value, excluded.value)",
                    (max(order.updated_at for order in orders),),
                )
        return changed

    def _save(self, order):
        known = self.connection.execute("SELECT * FROM orders WHERE order_no = ?", (order.order_no,)).fetchone()
        if known and known["content_hash"] == order.content_hash:
            return False
        status, reason = ("review", order.problem) if order.problem else ("ready", "")
        if known and known["erp_no"]:
            # The ERP already has the first version. A person must decide what to do with the change.
            status, reason = "review", "the order was changed in the shop after it was sent"
        self.connection.execute(
            "INSERT INTO orders"
            " (order_no, status, reason, customer_no, ordered_at, updated_at, total_ore, content_hash)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (order_no) DO UPDATE SET status = excluded.status,"
            " reason = excluded.reason, customer_no = excluded.customer_no, ordered_at = excluded.ordered_at,"
            " updated_at = excluded.updated_at, total_ore = excluded.total_ore, content_hash = excluded.content_hash",
            (order.order_no, status, reason, order.customer_no, order.ordered_at, order.updated_at, order.total_ore,
             order.content_hash),
        )
        self.connection.execute("DELETE FROM order_lines WHERE order_no = ?", (order.order_no,))
        self.connection.executemany(
            "INSERT INTO order_lines VALUES (?, ?, ?, ?, ?)",
            [(order.order_no, number, line.sku, line.quantity, line.unit_price_ore)
             for number, line in enumerate(order.lines, 1)],
        )
        return True

    def ready(self):
        return self.connection.execute(
            "SELECT * FROM orders WHERE status = 'ready' ORDER BY ordered_at, order_no"
        ).fetchall()

    def lines(self, order_no):
        rows = self.connection.execute(
            "SELECT sku, quantity, unit_price_ore FROM order_lines WHERE order_no = ? ORDER BY line_no", (order_no,)
        )
        return [Line(*row) for row in rows]

    def mark_sent(self, order_no, erp_no, sent_at):
        with self.connection:
            self.connection.execute(
                "UPDATE orders SET status = 'sent', erp_no = ?, sent_at = ? WHERE order_no = ?",
                (erp_no, sent_at, order_no),
            )

    def mark_review(self, order_no, reason):
        with self.connection:
            self.connection.execute(
                "UPDATE orders SET status = 'review', reason = ? WHERE order_no = ?", (reason, order_no)
            )

    def replace_erp_orders(self, rows):
        with self.connection:
            self.connection.execute("DELETE FROM erp_orders")
            self.connection.executemany("INSERT INTO erp_orders VALUES (?, ?, ?)", rows)

    def report(self, name):
        """Runs one of the SQL files in the sql folder. Returns (column names, rows)."""
        if name not in REPORTS:
            raise ValueError(f"unknown report: {name}")
        cursor = self.connection.execute((SQL / f"{name}.sql").read_text(encoding="utf-8"))
        return [column[0] for column in cursor.description], [tuple(row) for row in cursor]

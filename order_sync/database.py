"""All reading and writing of the local database."""

import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.resources import files

from .orders import ErpOrder, Line, order_date

SQL = files(__package__) / "sql"
REPORTS = ["status", "review", "differences", "changes", "daily_sales", "top_products"]
VERSION = 1


class AlreadyRunning(Exception):
    """Another run is using the same database."""


@contextmanager
def only_one_run(path):
    """Holds a lock in a small file next to the database. The system removes the lock if the program crashes."""
    lock = sqlite3.connect(f"{path}.lock", timeout=0, isolation_level=None)
    try:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            if "locked" not in str(error):
                raise
            raise AlreadyRunning(f"Another run is using {path}") from None
        yield
    finally:
        lock.close()


def read_sql(name):
    return (SQL / f"{name}.sql").read_text(encoding="utf-8")


class Database:
    def __init__(self, path):
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        try:
            self._prepare()
        except BaseException:
            self.connection.close()
            raise

    def _prepare(self):
        """Makes the tables, or upgrades a database from the first version. Both happen completely or not at all."""
        version = self.connection.execute("PRAGMA user_version").fetchone()[0]
        if version > VERSION:
            raise ValueError("the database was made by a newer version of the program")
        if version < VERSION:
            self.connection.create_function("order_date", 1, order_date, deterministic=True)
            old = self.connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'orders'").fetchone()
            before = ("ALTER TABLE order_lines RENAME TO old_lines; ALTER TABLE orders RENAME TO old_orders;"
                      "DROP INDEX orders_by_status; DROP TABLE erp_orders;") if old else ""
            try:
                self.connection.executescript(
                    f"BEGIN; {before} {read_sql('schema')} {read_sql('upgrade') if old else ''}"
                    f"PRAGMA user_version = {VERSION}; COMMIT;")
            except BaseException:
                self.connection.rollback()
                raise
        self.connection.execute("PRAGMA foreign_keys = ON")

    def close(self):
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _state(self, name):
        row = self.connection.execute("SELECT value FROM sync_state WHERE name = ?", (name,)).fetchone()
        return row["value"] if row else None

    def last_change(self):
        return self._state("last_change") or "1970-01-01T00:00:00+00:00"

    def belongs_to(self, erp):
        """Ties the database to one ERP. In another ERP, none of these orders would be there."""
        known = self._state("erp")
        if known and known != erp:
            raise ValueError(f"this database belongs to {known}, not {erp}. Choose another one with --db")
        with self.connection:
            self.connection.execute("INSERT OR IGNORE INTO sync_state VALUES ('erp', ?)", (erp,))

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
        known = self.order(order.order_no)
        if known and order.updated_at < known["updated_at"]:
            return False  # an old version that arrived late
        if known and known["content_hash"] == order.content_hash:
            self._update(order.order_no, updated_at=order.updated_at)
            return False
        status, reason = ("review", order.problem) if order.problem else ("ready", "")
        if known and known["erp_no"]:
            if order.content_hash == known["sent_hash"]:
                status, reason = "sent", ""  # changed back to what the ERP has
            else:
                # The ERP already has the first version. A person must decide what to do with the change.
                status = "review"
                reason = "; ".join(filter(None, ["the order was changed in the shop after it was sent", order.problem]))
        elif known and known["status"] == "uncertain":
            status, reason = "uncertain", order.problem  # first we must know if the old version arrived
        self.connection.execute(
            "INSERT INTO orders (order_no, status, customer_no, ordered_at, order_date, updated_at, content_hash)"
            " VALUES (?, 'review', '', '', '', '', '') ON CONFLICT DO NOTHING", (order.order_no,))
        self._update(
            order.order_no, status=status, reason=reason, customer_no=order.customer_no, ordered_at=order.ordered_at,
            order_date=order_date(order.ordered_at), updated_at=order.updated_at, total_ore=order.total_ore,
            content_hash=order.content_hash, accepted_content=None)
        self.connection.execute("DELETE FROM order_lines WHERE order_no = ?", (order.order_no,))
        self._add_lines("order_lines", order)
        self._event(order.order_no, "changed in the shop" if known else "received", reason)
        return True

    def _update(self, order_no, **values):
        """The names come from this file, never from outside."""
        self.connection.execute(f"UPDATE orders SET {', '.join(f'{name} = ?' for name in values)} WHERE order_no = ?",
                                (*values.values(), order_no))

    def _add_lines(self, table, order):
        self.connection.executemany(
            f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?)",
            [(order.order_no, number, line.sku, line.quantity, line.unit_price_ore)
             for number, line in enumerate(order.lines, 1)])

    def _event(self, order_no, event, detail=""):
        self.connection.execute("INSERT INTO order_events (order_no, at, event, detail) VALUES (?, ?, ?, ?)",
                                (order_no, _now(), event, detail))

    def order(self, order_no):
        return self.connection.execute("SELECT * FROM orders WHERE order_no = ?", (order_no,)).fetchone()

    def ready(self):
        """Orders to send, and orders that may have arrived already."""
        return self.connection.execute(
            "SELECT * FROM orders WHERE status IN ('ready', 'uncertain') ORDER BY ordered_at, order_no"
        ).fetchall()

    def lines(self, order_no):
        rows = self.connection.execute(
            "SELECT sku, quantity, unit_price_ore FROM order_lines WHERE order_no = ? ORDER BY line_no", (order_no,)
        )
        return [Line(*row) for row in rows]

    def mark_uncertain(self, order_no):
        with self.connection:
            self._update(order_no, status="uncertain")
            self._event(order_no, "sending")

    def mark_ready(self, order_no):
        with self.connection:
            self._update(order_no, status="ready")
            self._event(order_no, "not sent", "the system did not take it")

    def mark_sent(self, order_no, erp_no):
        order = self.order(order_no)
        with self.connection:
            self._update(order_no, status="sent", reason="", erp_no=erp_no, sent_at=_now(),
                         sent_hash=order["content_hash"])
            self._save_erp_order(ErpOrder(order_no, erp_no, order["customer_no"], order["total_ore"],
                                          tuple(self.lines(order_no))))
            self._event(order_no, "sent", erp_no)

    def mark_refused(self, order_no, reason):
        with self.connection:
            self._update(order_no, status="review", reason=f"refused by the ERP: {reason}")
            self._event(order_no, "refused", reason)

    def mark_review(self, order_no, reason, existing=None):
        with self.connection:
            self._update(order_no, status="review", reason=reason)
            if existing:
                self._update(order_no, erp_no=existing.erp_no, sent_at=_now(), sent_hash=None)
                self._save_erp_order(existing)
            self._event(order_no, "needs a person", reason)

    def approve(self, order_no):
        """A person has looked at the order. Returns what that means for it."""
        order = self._for_a_person(order_no)
        with self.connection:
            if not order["erp_no"]:
                self._update(order_no, status="closed", reason="")
                result = "closed, and will not be sent"
            else:
                row = self.connection.execute("SELECT content FROM erp_orders WHERE order_no = ? AND erp_no = ?",
                                              (order_no, order["erp_no"])).fetchone()
                if not row:
                    raise ValueError(f"order {order_no} was not in the ERP when the systems were last compared")
                self._update(order_no, status="sent", reason="", accepted_content=row["content"])
                result = "approved as it is in the ERP"
            self._event(order_no, "approved", result)
        return result

    def retry(self, order_no):
        """A person has fixed what made the ERP refuse the order, for example a missing product."""
        order = self._for_a_person(order_no)
        if not order["reason"].startswith("refused by the ERP"):
            raise ValueError(f"order {order_no} was not refused by the ERP, so it must be corrected in the shop")
        with self.connection:
            self._update(order_no, status="ready", reason="")
            self._event(order_no, "will be tried again")
        return "sent again in the next run"

    def _for_a_person(self, order_no):
        order = self.order(order_no)
        if not order:
            raise ValueError(f"there is no order {order_no}")
        different = [row[0] for row in self.report("differences")[1]]
        if order["status"] != "review" and not (order["status"] == "sent" and order_no in different):
            raise ValueError(f"order {order_no} does not need a person. Its status is {order['status']}")
        return order

    def history(self, order_no):
        if not self.order(order_no):
            raise ValueError(f"there is no order {order_no}")
        return self._rows("history", (order_no,))

    def replace_erp_orders(self, orders):
        with self.connection:
            self.connection.execute("DELETE FROM erp_orders")
            for order in orders:
                self._save_erp_order(order)

    def _save_erp_order(self, order):
        self.connection.execute("DELETE FROM erp_orders WHERE order_no = ?", (order.order_no,))
        self.connection.execute("INSERT INTO erp_orders VALUES (?, ?, ?, ?, ?)",
                                (order.order_no, order.erp_no, order.customer_no, order.total_ore, order.content))
        self._add_lines("erp_lines", order)

    def report(self, name):
        """Runs one of the SQL files in the sql folder. Returns (column names, rows)."""
        if name not in REPORTS:
            raise ValueError(f"unknown report: {name}")
        return self._rows(name)

    def _rows(self, name, values=()):
        cursor = self.connection.execute(read_sql(name), values)
        return [column[0] for column in cursor.description], [tuple(row) for row in cursor]


def _now():
    return datetime.now(UTC).isoformat(timespec="seconds")

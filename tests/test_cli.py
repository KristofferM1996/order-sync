"""The commands, and the code they end with: 0 is fine, 1 is something left to do, 2 is stopped."""

import sqlite3
import sys

import pytest

from demo.systems import ERP_KEY, SHOP_KEY, Running, create_erp, create_shop
from order_sync import http
from order_sync.__main__ import main
from order_sync.database import Database, only_one_run

# The tables as they were in the first version, with one order that was sent
FIRST_VERSION = """
CREATE TABLE orders (order_no TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('ready', 'sent', 'review')), reason TEXT NOT NULL DEFAULT '',
    customer_no TEXT NOT NULL, ordered_at TEXT NOT NULL, updated_at TEXT NOT NULL, total_ore INTEGER,
    content_hash TEXT NOT NULL, erp_no TEXT UNIQUE, sent_at TEXT, CHECK (status <> 'sent' OR erp_no IS NOT NULL));
CREATE TABLE order_lines (order_no TEXT NOT NULL REFERENCES orders (order_no) ON DELETE CASCADE,
    line_no INTEGER NOT NULL, sku TEXT NOT NULL, quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_ore INTEGER NOT NULL CHECK (unit_price_ore >= 0), PRIMARY KEY (order_no, line_no));
CREATE INDEX orders_by_status ON orders (status, ordered_at);
CREATE TABLE erp_orders (order_no TEXT PRIMARY KEY, erp_no TEXT NOT NULL, total_ore INTEGER NOT NULL);
CREATE TABLE sync_state (name TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO orders VALUES ('W1', 'sent', '', 'C1', '2026-11-04T23:19:00+00:00', '2026-11-04T23:24:00+00:00', 100,
    'abc', 'SO-1', '2026-11-05T08:00:00+00:00');
INSERT INTO order_lines VALUES ('W1', 1, 'A', 1, 100);
INSERT INTO erp_orders VALUES ('W1', 'SO-1', 100);
INSERT INTO sync_state VALUES ('last_change', '2026-11-04T23:24:00+00:00');
"""


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("SHOP_API_KEY", SHOP_KEY)
    monkeypatch.setenv("ERP_API_KEY", ERP_KEY)
    monkeypatch.setattr(http.time, "sleep", lambda _: None)
    shop, erp, path = create_shop(), create_erp(), tmp_path / "new folder" / "orders.db"
    with Running(shop) as shop_url, Running(erp) as erp_url:
        def command(*words):
            addresses = ("--shop-url", shop_url, "--erp-url", erp_url) if words == ("sync",) else ()
            return main(["--db", str(path), *words, *addresses])

        command.shop, command.erp, command.path = shop, erp, path
        yield command


def test_from_the_first_run_until_everything_is_in_order(world, capsys):
    assert world("sync") == 1, "two orders need a person"
    assert "Sent: 22. Refused: 1. Waiting: 0. For a person: 2. Differences from the ERP: 0." in capsys.readouterr().out
    assert world("approve", "W10010") == world("approve", "W10018") == 0
    assert world("sync") == 0
    assert world("history", "W10018") == world("report", "status") == 0
    out = capsys.readouterr().out
    assert "closed, and will not be sent" in out and "refused" in out


def test_retry(world):
    world("sync")
    world.erp.state.products.add("BRETT-GLASS")
    assert world("retry", "W10018") == 0
    assert world("retry", "W10018") == 2, "it is already waiting"
    world("sync")
    assert len(world.erp.state.saved) == 23


def test_a_system_that_is_down(world, capsys):
    world.erp.state.failures.extend(["before"] * 12)
    assert world("sync") == 2
    output = capsys.readouterr()
    assert "Waiting: 23." in output.out and "Differences from the ERP: not checked." in output.out
    assert "Run it again later" in output.out


def test_a_wrong_key_is_not_called_a_temporary_problem(world, monkeypatch, capsys):
    monkeypatch.setenv("ERP_API_KEY", "wrong")
    assert world("sync") == 2
    output = capsys.readouterr()
    assert "Check the address, the key and the permissions" in output.err and "later" not in output.err


def test_missing_keys_and_databases_are_named(world, monkeypatch, capsys):
    with pytest.raises(SystemExit):
        world("report", "status")
    assert "there is no database at" in capsys.readouterr().err
    assert not world.path.parent.exists(), "a wrong path does not make an empty database"
    monkeypatch.delenv("SHOP_API_KEY")
    with pytest.raises(SystemExit):
        world("sync")
    assert "set SHOP_API_KEY first" in capsys.readouterr().err


def test_only_one_run_at_a_time(world, capsys):
    world("sync")
    with only_one_run(world.path):
        assert world("sync") == 2
        assert world("report", "status") == 0, "reading is fine"
    assert "Another run is using" in capsys.readouterr().err
    assert world("sync") == 1


def test_a_database_belongs_to_one_erp(world, capsys):
    world("sync")
    with Running(create_erp()) as other:
        assert main(["--db", str(world.path), "sync", "--shop-url", "http://127.0.0.1:1", "--erp-url", other]) == 2
    assert "belongs to" in capsys.readouterr().err


def test_a_file_that_is_not_a_database(world, capsys):
    world.path.parent.mkdir()
    world.path.write_text("hello " * 1000, encoding="utf-8")
    assert world("report", "status") == 2
    assert "not a database" in capsys.readouterr().err


def test_demo(capsys, monkeypatch):
    monkeypatch.setattr(http.time, "sleep", lambda _: None)
    assert main(["demo"]) == 0
    assert capsys.readouterr().out.count("Differences from the ERP: 0.") == 2


def test_a_database_from_the_first_version_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript(FIRST_VERSION)
    connection.close()
    for _ in range(2):  # the second time, there is nothing to do
        with Database(path) as database:
            order = database.order("W1")
            assert (order["status"], order["erp_no"], order["order_date"]) == ("sent", "SO-1", "2026-11-05")
            assert order["sent_hash"] == "abc"
            assert [line.sku for line in database.lines("W1")] == ["A"]
            assert database.last_change() == "2026-11-04T23:24:00+00:00"
            assert [row[1] for row in database.history("W1")[1]] == ["sent"]
            assert database.connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_a_failed_upgrade_changes_nothing(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript(FIRST_VERSION + "UPDATE orders SET ordered_at = 'never';")
    with pytest.raises(sqlite3.OperationalError):
        Database(path)
    assert connection.execute("SELECT status FROM orders").fetchall() == [("sent",)]
    assert connection.execute("PRAGMA user_version").fetchone() == (0,)
    connection.close()


def test_missing_packages_for_the_demo_are_explained(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "demo.systems", None)
    assert main(["demo"]) == 2
    assert "pip install" in capsys.readouterr().err

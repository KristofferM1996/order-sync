"""Runs the whole flow over real HTTP against the made-up shop and ERP."""

import json

import pytest
import requests

from demo.systems import DATA, ERP_KEY, SHOP_KEY, Running, create_erp, create_shop
from order_sync.database import REPORTS, Database
from order_sync.http import SystemUnavailable
from order_sync.sync import compare, fetch, send
from order_sync.systems import Erp, Shop


class World:
    def __init__(self, shop_url, erp_url, shop_app, erp_app, path):
        self.waits = []
        self.shop_app, self.erp_app = shop_app, erp_app
        self.shop = Shop(shop_url, SHOP_KEY, sleep=self.waits.append)
        self.erp = Erp(erp_url, ERP_KEY, sleep=self.waits.append)
        self.path = path
        self.database = Database(path)

    def run(self):
        return fetch(self.shop, self.database), dict(send(self.erp, self.database)), compare(self.erp, self.database)

    def status(self, number):
        row = self.database.connection.execute("SELECT * FROM orders WHERE order_no = ?", (number,)).fetchone()
        return row["status"], row["reason"]

    def change(self, number, **values):
        order = next(order for order in self.shop_app.state.orders if order["order_no"] == number)
        order.update(values, updated_at="2026-12-01T12:00:00+00:00")


@pytest.fixture
def world(tmp_path):
    shop_app, erp_app = create_shop(), create_erp()
    with Running(shop_app) as shop_url, Running(erp_app) as erp_url:
        world = World(shop_url, erp_url, shop_app, erp_app, tmp_path / "orders.db")
        yield world
        world.database.close()


def test_all_pages_are_fetched_and_a_second_run_sends_nothing(world):
    assert world.run() == (24, {"sent": 22, "refused": 1}, [])
    assert world.status("W10010")[1].startswith("the lines add up to")
    assert world.status("W10018") == ("review", "refused by the ERP: unknown product BRETT-GLASS")
    assert world.run() == (0, {}, [])
    assert len(world.erp_app.state.saved) == 22


def test_a_lost_answer_does_not_give_two_orders_in_the_erp(world):
    world.erp_app.state.failures.append("after")
    assert world.run()[1:] == ({"sent": 22, "refused": 1}, [])
    assert len(world.erp_app.state.saved) == 22


def test_waits_as_long_as_the_shop_asks(world):
    world.shop_app.state.failures.extend([429, 503])
    assert world.run()[0] == 24
    assert world.waits == [1, 1]


def test_shop_down_keeps_finished_pages(world):
    pages = world.shop.pages(world.database.last_change())
    world.shop.pages = lambda since: iter([next(pages)])
    fetch(world.shop, world.database)
    del world.shop.pages
    world.shop_app.state.failures.extend([503] * 4)
    with pytest.raises(SystemUnavailable):
        fetch(world.shop, world.database)
    assert fetch(world.shop, world.database) == 14


def test_erp_down_stops_after_three_orders_and_continues_next_time(world):
    world.erp_app.state.failures.extend(["before"] * 12)
    fetch(world.shop, world.database)
    assert dict(send(world.erp, world.database)) == {"waiting": 23}
    assert not world.erp_app.state.failures, "exactly three orders with four attempts each"
    assert world.run()[1:] == ({"sent": 22, "refused": 1}, [])


def test_a_corrected_order_is_sent(world):
    world.run()
    lines = json.loads((DATA / "orders.json").read_text(encoding="utf-8"))[17]["lines"]
    lines[0]["sku"] = "BRETT-VINYL"
    world.change("W10018", lines=lines)
    assert world.run() == (1, {"sent": 1}, [])


def test_an_order_changed_after_it_was_sent_goes_to_a_person(world):
    world.run()
    world.change("W10001", customer_no="C999")
    assert world.run()[:2] == (1, {})
    assert world.status("W10001") == ("review", "the order was changed in the shop after it was sent")
    world.change("W10001", customer_no="C998")
    assert world.run()[1] == {}, "still not sent again"


def test_differences_are_found(world):
    world.run()
    saved = world.erp_app.state.saved
    saved["W10001"]["total"] = "1.00"
    del saved["W10002"]
    saved["X1"] = {"body": b"", "erp_no": "SO-9999", "total": "5.00"}
    assert [(row[0], row[3]) for row in compare(world.erp, world.database)] == [
        ("W10001", "different total"), ("W10002", "sent, but missing in the ERP"), ("X1", "only in the ERP")]


def test_a_wrong_key_stops_at_once(world):
    world.shop.session.headers["Authorization"] = "Bearer wrong"
    with pytest.raises(requests.HTTPError):
        fetch(world.shop, world.database)
    assert world.waits == []


def test_a_page_is_saved_completely_or_not_at_all(world):
    world.shop_app.state.orders[5]["ordered_at"] = "not a time"
    with pytest.raises(ValueError):
        fetch(world.shop, world.database)
    assert world.database.report("status")[1] == []
    assert world.database.last_change().startswith("1970")


def test_reports(world):
    world.run()
    for name in REPORTS:
        columns, rows = world.database.report(name)
        assert columns and all(len(row) == len(columns) for row in rows)
    status = {row[0]: row[2] for row in world.database.report("status")[1]}
    assert world.database.report("daily_sales")[1][-1][3] == status["sent"]
    with pytest.raises(ValueError):
        world.database.report("../schema")

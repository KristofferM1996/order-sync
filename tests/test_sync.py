"""Runs the whole flow over real HTTP against the made-up shop and ERP."""

import json
import xml.etree.ElementTree as ET

import pytest
import requests

from demo.systems import DATA, ERP_KEY, SHOP_KEY, Running, create_erp, create_shop
from order_sync.database import REPORTS, Database
from order_sync.http import SystemUnavailable
from order_sync.orders import read_order
from order_sync.sync import compare, fetch, run, send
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

    def change(self, number, at="2026-12-01T12:00:00+00:00", **values):
        order = next(order for order in self.shop_app.state.orders if order["order_no"] == number)
        order.update(values, updated_at=at)

    def events(self, number):
        return [row[1] for row in self.database.history(number)[1]]


@pytest.fixture
def world(tmp_path):
    shop_app, erp_app = create_shop(), create_erp()
    with Running(shop_app) as shop_url, Running(erp_app) as erp_url:
        world = World(shop_url, erp_url, shop_app, erp_app, tmp_path / "orders.db")
        yield world
        for part in (world.database, world.shop, world.erp):
            part.close()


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
    assert dict(send(world.erp, world.database)) == {"waiting": 23, "stopped": 1}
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
    assert world.run() == (1, {}, [("W10001", 249.0, 249.0, "different customer")])
    assert world.status("W10001") == ("review", "the order was changed in the shop after it was sent")
    world.change("W10001", customer_no="C998")
    assert world.run()[1] == {}, "still not sent again"


def test_differences_are_found(world):
    world.run()
    saved = world.erp_app.state.saved
    saved["W10001"]["total"] = "1.00"
    del saved["W10002"]
    saved["X1"] = {"body": saved["W10003"]["body"].replace(b"W10003", b"X1"), "erp_no": "SO-9999", "total": "5.00"}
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


def test_different_lines_are_found_even_if_the_total_is_the_same(world):
    world.run()
    saved = world.erp_app.state.saved["W10001"]
    saved["body"] = saved["body"].replace(b"SETT-REISE", b"BRETT-TRE")
    assert [(row[0], row[3]) for row in compare(world.erp, world.database)] == [("W10001", "different lines")]


def test_a_changed_order_still_counts_in_the_sales_reports(world):
    world.run()
    before = [world.database.report(name) for name in ("daily_sales", "top_products")]
    world.change("W10001", total="1.00")
    world.run()
    assert world.status("W10001")[1] == (
        "the order was changed in the shop after it was sent; the lines add up to 249.00, but the total is 1.00")
    assert world.database.lines("W10001"), "the lines are kept, so a person can see them"
    assert [world.database.report(name) for name in ("daily_sales", "top_products")] == before


def test_an_order_that_is_changed_back_needs_no_person(world):
    world.run()
    world.change("W10001", customer_no="C999")
    world.run()
    world.change("W10001", customer_no="C204")
    assert world.run() == (1, {}, [])
    assert world.status("W10001") == ("sent", "")


def test_an_old_version_does_not_replace_a_newer_one(world):
    fetch(world.shop, world.database)
    world.change("W10001", customer_no="C999")
    fetch(world.shop, world.database)
    world.change("W10001", at="2026-11-30T12:00:00+00:00", customer_no="C1")
    old = next(order for order in world.shop_app.state.orders if order["order_no"] == "W10001")
    assert world.database.save_page([read_order(old)]) == 0
    assert world.database.order("W10001")["customer_no"] == "C999"


def test_an_order_that_may_have_arrived_is_looked_for_after_a_change(world):
    """The answer is lost, and the ERP stays down. Then the customer changes the order."""
    world.erp_app.state.failures.extend(["after", "before", "before", "before"] + ["before"] * 8)
    world.run()
    assert world.status("W10001") == ("uncertain", "")
    world.change("W10001", customer_no="C999")
    assert world.run()[2] == [("W10001", 249.0, 249.0, "different customer")]
    assert world.status("W10001") == ("review", "the ERP already has this order, but with a different customer")
    assert len(world.erp_app.state.saved) == 22


@pytest.mark.parametrize("arrived", [True, False])
def test_an_order_that_may_have_arrived_and_can_no_longer_be_sent(world, arrived):
    world.erp_app.state.failures.extend(["after" if arrived else "before"] + ["before"] * 11)
    world.run()
    world.change("W10001", total="1.00")
    world.run()
    status, reason = world.status("W10001")
    assert status == "review"
    assert ("already has" if arrived else "the lines add up") in reason
    assert bool(world.database.order("W10001")["erp_no"]) == arrived
    assert ("W10001" in world.erp_app.state.saved) == arrived


def test_an_order_is_marked_before_it_is_sent(world):
    """As if the PC lost power while the order was on its way."""
    fetch(world.shop, world.database)
    world.erp.send = lambda order, lines: (_ for _ in ()).throw(KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        send(world.erp, world.database)
    assert world.status("W10001")[0] == "uncertain"
    del world.erp.send
    assert world.run()[1:] == ({"sent": 22, "refused": 1}, [])


def test_a_person_can_approve_a_difference(world):
    world.run()
    world.change("W10001", customer_no="C999")
    world.run()
    assert "approved" in world.database.approve("W10001")
    assert world.run() == (0, {}, [])
    assert world.status("W10001") == ("sent", "")
    world.erp_app.state.saved["W10001"]["total"] = "1.00"
    assert len(compare(world.erp, world.database)) == 1, "a new difference is shown again"


def test_a_person_can_close_or_retry_an_order(world):
    world.run()
    assert "will not be sent" in world.database.approve("W10010")
    with pytest.raises(ValueError, match="does not need a person"):
        world.database.approve("W10001")
    with pytest.raises(ValueError, match="no order X"):
        world.database.approve("X")
    world.erp_app.state.products.add("BRETT-GLASS")
    world.database.retry("W10018")
    assert world.run() == (0, {"sent": 1}, [])
    assert world.database.report("review")[1] == []
    assert world.events("W10018") == ["received", "sending", "refused", "will be tried again", "sending", "sent"]


def test_an_invalid_order_cannot_be_tried_again(world):
    world.run()
    with pytest.raises(ValueError, match="corrected in the shop"):
        world.database.retry("W10010")


def test_orders_are_sent_even_if_the_shop_is_down(world):
    fetch(world.shop, world.database)
    world.shop_app.state.failures.extend([503] * 4)
    result = run(world.shop, world.erp, world.database)
    assert (result.changed, result.sent, result.differences, result.system_was_down) == (None, 22, 0, True)


def test_an_erp_that_is_down_is_not_asked_again(world):
    world.erp_app.state.failures.extend(["before"] * 12)
    world.erp.orders = lambda: pytest.fail("the ERP was asked again")
    result = run(world.shop, world.erp, world.database)
    assert (result.waiting, result.differences, result.system_was_down) == (23, None, True)


def test_the_shop_sorts_by_the_real_time(world):
    orders = world.shop_app.state.orders
    for order, time in zip(orders, ["2026-12-01T10:00:00+02:00", "2026-12-01T09:00:00+00:00"], strict=False):
        order["updated_at"] = time
    del orders[2:]
    orders[0]["order_no"] = "A|1"
    assert [order["order_no"] for page in create_pages(orders) for order in page] == ["A|1", "W10002"]
    assert fetch(world.shop, world.database) == 2
    assert world.database.last_change() == "2026-12-01T09:00:00+00:00"


def create_pages(orders):
    with Running(create_shop(orders, page_size=1)) as url, Shop(url, SHOP_KEY) as shop:
        return list(shop.pages("2026-12-01T07:30:00+00:00"))


def test_order_numbers_with_special_characters(world):
    world.change("W10001", order_no="A/1 'x' & 2")
    assert world.run()[1:] == ({"sent": 22, "refused": 1}, [])
    assert world.erp.find("A/1 'x' & 2").erp_no == world.database.order("A/1 'x' & 2")["erp_no"]
    assert world.erp.find("W10001") is None


def test_xml_uses_the_day_in_norway(world):
    world.change("W10001", ordered_at="2026-11-04T23:19:00+00:00")
    world.run()
    assert ET.fromstring(world.erp_app.state.saved["W10001"]["body"]).findtext("OrderDate") == "2026-11-05"
    assert world.database.order("W10001")["order_date"] == "2026-11-05"


def test_a_person_sees_both_versions_of_a_changed_order(world):
    world.run()
    lines = [{"sku": "SETT-REISE", "quantity": 2, "unit_price": "249.00"},
             {"sku": "NOTATBOK", "quantity": 1, "unit_price": "59.00"}]
    world.change("W10001", customer_no="C999", lines=lines, total="557.00")
    world.run()
    assert world.database.report("changes")[1] == [
        ("W10001", "customer", "C999", "C204"), ("W10001", "number of NOTATBOK at 59.00", 1, 0),
        ("W10001", "number of SETT-REISE at 249.00", 2, 1), ("W10001", "total", "557.00", "249.00")]
    world.database.approve("W10001")
    assert world.database.report("changes")[1] == []

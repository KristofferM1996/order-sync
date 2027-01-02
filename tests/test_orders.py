import copy
import xml.etree.ElementTree as ET

import pytest

from order_sync.orders import order_date, read_order, to_ore, to_utc, to_xml

RAW = {"order_no": "W1", "customer_no": "C1", "ordered_at": "2026-11-02T09:00:00+01:00",
       "updated_at": "2026-11-02T08:05:00+00:00", "currency": "NOK", "total": "258.50",
       "lines": [{"sku": "A", "quantity": 2, "unit_price": "119.00"},
                 {"sku": "B", "quantity": 1, "unit_price": "20.50"}]}


def changed(**values):
    return {**copy.deepcopy(RAW), **values}


def test_valid_order():
    order = read_order(RAW)
    assert order.problem == ""
    assert order.total_ore == 25850
    assert order.ordered_at == "2026-11-02T08:00:00+00:00"


@pytest.mark.parametrize("values, problem", [
    ({"total": "258.00"}, "the lines add up to 258.50, but the total is 258.00"),
    ({"total": 258.5}, "is not text"),
    ({"total": "258.505"}, "not a valid amount"),
    ({"total": "NaN"}, "not a valid amount"),
    ({"total": "-1.00"}, "not a valid amount"),
    ({"currency": "SEK"}, "the currency is SEK"),
    ({"customer_no": ""}, "the customer number is missing"),
    ({"lines": []}, "the order has no lines"),
    ({"lines": [{"sku": "A", "quantity": 0, "unit_price": "1.00"}]}, "the quantity for A is 0"),
    ({"lines": [{"sku": "A", "quantity": True, "unit_price": "1.00"}]}, "the quantity for A is True"),
    ({"lines": [{"sku": " ", "quantity": 1, "unit_price": "1.00"}]}, "a line has no product number"),
    ({"lines": [None]}, "a line is None, not a product"),
    ({"lines": ["bad"]}, "a line is 'bad', not a product"),
    ({"lines": 123}, "the lines are not a list"),
    ({"lines": [{"sku": "A", "quantity": 10**20, "unit_price": "1.00"}]}, "the quantity for A is 1000"),
    ({"total": "1e30"}, "not a valid amount"),
    ({"total": "1e999999"}, "not a valid amount"),
    ({"total": None}, "is not text"),
])
def test_problems_are_kept_with_the_order(values, problem):
    assert problem in read_order(changed(**values)).problem


@pytest.mark.parametrize("values", [
    {"order_no": " "}, {"order_no": None}, {"order_no": True}, {"ordered_at": None}, {"updated_at": None},
    {"updated_at": "2026-11-02T08:05:00"}, {"updated_at": "soon"}])
def test_an_order_we_cannot_identify_stops_the_run(values):
    with pytest.raises(ValueError):
        read_order(changed(**values))


@pytest.mark.parametrize("raw", [None, "W1", {}, {"order_no": "W1"}])
def test_something_that_is_not_an_order_stops_the_run(raw):
    with pytest.raises(ValueError):
        read_order(raw)


def test_everything_that_can_be_read_is_kept():
    order = read_order(changed(total="many", lines=[RAW["lines"][0], None]))
    assert order.problem == "'many' is not an amount; a line is None, not a product"
    assert [line.sku for line in order.lines] == ["A"]


def test_only_the_content_decides_whether_an_order_is_changed():
    same = read_order(changed(updated_at="2026-12-01T00:00:00+00:00"))
    assert same.content_hash == read_order(RAW).content_hash
    assert read_order(changed(customer_no="C2")).content_hash != same.content_hash


def test_amounts_are_exact():
    assert to_ore("0.29") == 29  # int(0.29 * 100) is 28


def test_times_are_compared_in_utc():
    assert to_utc("2026-07-01T01:30:00+02:00") == "2026-06-30T23:30:00+00:00"


@pytest.mark.parametrize("time, day", [
    ("2026-11-04T23:19:00+00:00", "2026-11-05"), ("2026-11-04T22:59:00+00:00", "2026-11-04"),
    ("2026-06-30T22:00:00+00:00", "2026-07-01")])
def test_the_day_of_an_order_is_the_day_in_norway(time, day):
    assert order_date(time) == day


def test_xml():
    order = read_order(changed(customer_no="Berg & Dal"))
    root = ET.fromstring(to_xml(order.order_no, order.customer_no, order.ordered_at, order.total_ore, order.lines))
    assert root.findtext("Customer") == "Berg & Dal"
    assert [line.attrib["sku"] for line in root.iter("Line")] == ["A", "B"]
    assert root.findtext("Total") == "258.50"

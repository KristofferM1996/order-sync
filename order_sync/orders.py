"""Turns the shop's JSON into checked orders, and orders into the ERP's XML."""

import hashlib
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class Line:
    sku: str
    quantity: int
    unit_price_ore: int


@dataclass(frozen=True)
class Order:
    order_no: str
    customer_no: str
    ordered_at: str
    updated_at: str
    total_ore: int | None
    lines: tuple[Line, ...]
    content_hash: str
    problem: str = ""  # empty when the order can be sent


def to_ore(amount):
    """'199.50' -> 19950. Amounts must be text, because a JSON number may already have been rounded."""
    if not isinstance(amount, str):
        raise ValueError(f"the amount {amount!r} is not text")
    try:
        ore = Decimal(amount) * 100
    except InvalidOperation:
        raise ValueError(f"'{amount}' is not an amount") from None
    if not ore.is_finite() or ore != ore.to_integral_value() or ore < 0:
        raise ValueError(f"'{amount}' is not a valid amount")
    return int(ore)


def to_nok(ore):
    return f"{ore // 100}.{ore % 100:02}"


def to_utc(text):
    time = datetime.fromisoformat(text)
    if time.tzinfo is None:
        raise ValueError(f"'{text}' has no time zone")
    return time.astimezone(UTC).isoformat(timespec="seconds")


def read_line(raw):
    sku, quantity = str(raw.get("sku") or "").strip(), raw.get("quantity")
    if not sku:
        raise ValueError("a line has no product number")
    if type(quantity) is not int or quantity < 1:
        raise ValueError(f"the quantity for {sku} is {quantity!r}")
    return Line(sku, quantity, to_ore(raw.get("unit_price")))


def read_order(raw):
    """An order without a number or a time breaks the agreement with the shop, and raises an error.

    Every other problem belongs to that one order, and is kept so a person can see it.
    """
    order_no = str(raw["order_no"]).strip()
    if not order_no:
        raise ValueError("the shop sent an order without a number")
    times = to_utc(raw["ordered_at"]), to_utc(raw["updated_at"])
    content = {key: value for key, value in raw.items() if key != "updated_at"}
    content_hash = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    customer_no = str(raw.get("customer_no") or "").strip()
    total, lines, problem = None, (), ""
    try:
        total = to_ore(raw.get("total"))
        lines = tuple(read_line(line) for line in raw.get("lines") or [])
        if raw.get("currency") != "NOK":
            raise ValueError(f"the currency is {raw.get('currency')}")
        if not customer_no:
            raise ValueError("the customer number is missing")
        if not lines:
            raise ValueError("the order has no lines")
        added = sum(line.quantity * line.unit_price_ore for line in lines)
        if added != total:
            raise ValueError(f"the lines add up to {to_nok(added)}, but the total is {to_nok(total)}")
    except ValueError as error:
        problem = str(error)
    return Order(order_no, customer_no, *times, total, lines, content_hash, problem)


def to_xml(order_no, customer_no, ordered_at, total_ore, lines):
    root = ET.Element("SalesOrder", number=order_no)
    ET.SubElement(root, "Customer").text = customer_no
    ET.SubElement(root, "OrderDate").text = ordered_at[:10]
    for line in lines:
        element = ET.SubElement(root, "Line", sku=line.sku, quantity=str(line.quantity))
        element.text = to_nok(line.unit_price_ore)
    ET.SubElement(root, "Total", currency="NOK").text = to_nok(total_ore)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)

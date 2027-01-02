"""Turns the shop's JSON into checked orders, and orders into the ERP's XML."""

import hashlib
import json
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from zoneinfo import ZoneInfo

SHOP_TIME = ZoneInfo("Europe/Oslo")  # decides which day an order belongs to
# Far above any real order, and small enough for the database to add up.
MAX_ORE = 10**12
MAX_QUANTITY = 10**6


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


@dataclass(frozen=True)
class ErpOrder:
    """An order as the ERP has it."""

    order_no: str
    erp_no: str
    customer_no: str
    total_ore: int
    lines: tuple[Line, ...]

    @property
    def content(self):
        """The same text for the same content, whatever order the lines are in."""
        return json.dumps([self.customer_no, self.total_ore, sorted(count_lines(self.lines).items())])


@dataclass(frozen=True)
class Receipt:
    """What happened when an order was sent. existing is set if the ERP already had it."""

    erp_no: str | None = None
    reason: str = ""
    existing: ErpOrder | None = None


def to_ore(amount):
    """'199.50' -> 19950. Amounts must be text, because a JSON number may already have been rounded."""
    if not isinstance(amount, str):
        raise ValueError(f"the amount {amount!r} is not text")
    try:
        number = Decimal(amount)
    except InvalidOperation:
        raise ValueError(f"'{amount}' is not an amount") from None
    # The size is checked first, because 1e999999 * 100 is too large even for Decimal.
    if not number.is_finite() or not 0 <= number <= MAX_ORE // 100 or number * 100 % 1:
        raise ValueError(f"'{amount}' is not a valid amount")
    return int(number * 100)


def to_nok(ore):
    return f"{ore // 100}.{ore % 100:02}"


def round_to_ore(number):
    """For amounts calculated by the ERP, which come as JSON numbers."""
    return int((Decimal(str(number)) * 100).to_integral_value(ROUND_HALF_UP))


def to_utc(text):
    if not isinstance(text, str):
        raise ValueError(f"the time {text!r} is not text")
    time = datetime.fromisoformat(text)
    if time.tzinfo is None:
        raise ValueError(f"'{text}' has no time zone")
    return time.astimezone(UTC).isoformat(timespec="seconds")


def order_date(ordered_at):
    """The date in Norway. Just after midnight, the date in UTC is still the day before."""
    return datetime.fromisoformat(ordered_at).astimezone(SHOP_TIME).date().isoformat()


def read_text(value):
    """Text or a whole number. Anything else, such as null, counts as missing."""
    return str(value).strip() if isinstance(value, str | int) and not isinstance(value, bool) else ""


def read_line(raw):
    if not isinstance(raw, dict):
        raise ValueError(f"a line is {raw!r}, not a product")
    sku, quantity = read_text(raw.get("sku")), raw.get("quantity")
    if not sku:
        raise ValueError("a line has no product number")
    if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY:
        raise ValueError(f"the quantity for {sku} is {quantity!r}")
    return Line(sku, quantity, to_ore(raw.get("unit_price")))


def read_order(raw):
    """An order without a number or a time breaks the agreement with the shop, and raises a ValueError.

    Every other problem belongs to that one order, and is kept so a person can see it.
    """
    if not isinstance(raw, dict):
        raise ValueError(f"the shop sent {raw!r}, which is not an order")
    order_no = read_text(raw.get("order_no"))
    if not order_no:
        raise ValueError("the shop sent an order without a number")
    try:
        times = to_utc(raw.get("ordered_at")), to_utc(raw.get("updated_at"))
    except (ValueError, OverflowError) as error:
        raise ValueError(f"order {order_no} has no valid time: {error}") from None
    content = {key: value for key, value in raw.items() if key != "updated_at"}
    content_hash = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    customer_no = read_text(raw.get("customer_no"))
    total, lines, problems = None, [], []
    try:
        total = to_ore(raw.get("total"))
    except ValueError as error:
        problems.append(str(error))
    raw_lines = raw.get("lines") or []
    if not isinstance(raw_lines, list):
        problems.append("the lines are not a list")
        raw_lines = []
    for raw_line in raw_lines:
        try:
            lines.append(read_line(raw_line))
        except ValueError as error:
            problems.append(str(error))
    if raw.get("currency") != "NOK":
        problems.append(f"the currency is {raw.get('currency')}")
    if not customer_no:
        problems.append("the customer number is missing")
    if not lines and not problems:
        problems.append("the order has no lines")
    added = sum(line.quantity * line.unit_price_ore for line in lines)
    if not problems and added != total:
        problems.append(f"the lines add up to {to_nok(added)}, but the total is {to_nok(total)}")
    return Order(order_no, customer_no, *times, total, tuple(lines), content_hash, "; ".join(problems))


def count_lines(lines):
    """The same product at the same price can be on one line or two. That is not a difference."""
    counted = Counter()
    for line in lines:
        counted[line.sku, line.unit_price_ore] += line.quantity
    return counted


def differences(order, lines, existing):
    """Names what is not the same in our order and the one the ERP has."""
    same = {"customer": order["customer_no"] == existing.customer_no,
            "lines": count_lines(lines) == count_lines(existing.lines),
            "total": order["total_ore"] == existing.total_ore}
    return [name for name, equal in same.items() if not equal]


def to_xml(order_no, customer_no, date, total_ore, lines):
    root = ET.Element("SalesOrder", number=order_no)
    ET.SubElement(root, "Customer").text = customer_no
    ET.SubElement(root, "OrderDate").text = date
    for line in lines:
        element = ET.SubElement(root, "Line", sku=line.sku, quantity=str(line.quantity))
        element.text = to_nok(line.unit_price_ore)
    ET.SubElement(root, "Total", currency="NOK").text = to_nok(total_ore)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)

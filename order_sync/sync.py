"""The three steps: fetch from the shop, send to the ERP, and compare the two."""

import logging
from collections import Counter
from datetime import UTC, datetime

from .http import SystemUnavailable
from .orders import read_order, to_xml

MAX_FAILURES_IN_A_ROW = 3
log = logging.getLogger("order_sync")


def fetch(shop, database):
    """Saves new and changed orders. Starts at the last change we saw, so nothing in between is missed."""
    changed = 0
    for page in shop.pages(database.last_change()):
        changed += database.save_page([read_order(raw) for raw in page])
    return changed


def send(erp, database):
    result = Counter()
    failures = 0
    for order in database.ready():
        number = order["order_no"]
        if failures >= MAX_FAILURES_IN_A_ROW:
            result["waiting"] += 1
            continue
        xml = to_xml(number, order["customer_no"], order["ordered_at"], order["total_ore"], database.lines(number))
        try:
            erp_no, reason = erp.send(xml)
        except SystemUnavailable as error:
            # The order stays ready, and the next run tries again.
            log.error("Order %s was not sent: %s", number, error)
            failures += 1
            result["waiting"] += 1
            continue
        failures = 0
        if erp_no:
            database.mark_sent(number, erp_no, datetime.now(UTC).isoformat(timespec="seconds"))
            result["sent"] += 1
        else:
            log.warning("Order %s was refused: %s", number, reason)
            database.mark_review(number, f"refused by the ERP: {reason}")
            result["refused"] += 1
    return result


def compare(erp, database):
    """Asks the ERP what it has, and returns the orders where the two disagree."""
    database.replace_erp_orders(list(erp.orders()))
    return database.report("differences")[1]

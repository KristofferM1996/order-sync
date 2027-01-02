"""The three steps: fetch from the shop, send to the ERP, and compare the two."""

import logging
from collections import Counter
from dataclasses import dataclass

import requests

from .http import SystemUnavailable
from .orders import Receipt, differences, read_order

MAX_FAILURES_IN_A_ROW = 3
log = logging.getLogger("order_sync")


@dataclass
class Summary:
    changed: int | None  # None when the shop was down
    sent: int
    refused: int
    waiting: int
    differences: int | None  # None when the ERP was down
    review: int

    @property
    def system_was_down(self):
        return self.changed is None or self.differences is None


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
        number, lines = order["order_no"], database.lines(order["order_no"])
        if result["stopped"]:
            result["waiting"] += 1
            continue
        try:
            receipt = _send_one(erp, database, order, lines)
        except SystemUnavailable as error:
            # The order waits, and the next run tries again.
            log.error("Order %s was not sent: %s", number, error)
            failures += 1
            result["waiting"] += 1
            if failures >= MAX_FAILURES_IN_A_ROW or error.asked_to_wait:
                result["stopped"] = 1
            continue
        failures = 0
        if receipt.existing and (different := differences(order, lines, receipt.existing)):
            reason = f"the ERP already has this order, but with a different {', '.join(different)}"
            log.warning("Order %s: %s", number, reason)
            database.mark_review(number, reason, receipt.existing)
        elif receipt.erp_no:
            database.mark_sent(number, receipt.erp_no)
            result["sent"] += 1
        elif order["reason"]:
            database.mark_review(number, order["reason"])
        else:
            log.warning("Order %s was refused: %s", number, receipt.reason)
            database.mark_refused(number, receipt.reason)
            result["refused"] += 1
    return result


def _send_one(erp, database, order, lines):
    number = order["order_no"]
    if order["reason"]:
        # It may have arrived, and was then changed to something that cannot be sent. So only look for it.
        existing = erp.find(number)
        return Receipt(existing.erp_no, existing=existing) if existing else Receipt()
    # Saved before the order is sent. If the program stops now, the next run knows that it may have arrived.
    database.mark_uncertain(number)
    try:
        return erp.send(order, lines)
    except SystemUnavailable as error:
        if order["status"] == "ready" and not error.maybe_saved:
            database.mark_ready(number)
        raise
    except requests.HTTPError as error:
        # The ERP said no to the order itself, so nothing was saved.
        if order["status"] == "ready" and error.response.request.method == "POST":
            database.mark_ready(number)
        raise


def compare(erp, database):
    """Asks the ERP what it has, and returns the orders where the two disagree."""
    database.replace_erp_orders(list(erp.orders()))
    return database.report("differences")[1]


def run(shop, erp, database):
    """One whole run. If the shop is down, orders that were fetched earlier are still sent."""
    try:
        changed = fetch(shop, database)
    except SystemUnavailable as error:
        log.error("The shop did not answer: %s", error)
        changed = None
    result, different = send(erp, database), None
    if not result["stopped"]:  # an ERP that is down is not asked again
        try:
            different = len(compare(erp, database))
        except SystemUnavailable as error:
            log.error("The systems were not compared: %s", error)
    return Summary(changed, result["sent"], result["refused"], result["waiting"], different,
                   len(database.report("review")[1]))
